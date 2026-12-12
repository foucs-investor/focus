import os
from urllib.parse import quote, unquote
import streamlit as st
import pandas as pd
import numpy as np
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from bs4 import BeautifulSoup
from datetime import datetime, timedelta
import plotly.graph_objects as go
from plotly.subplots import make_subplots

try:
    from pykrx import stock
    HAS_PYKRX = True
except Exception:
    HAS_PYKRX = False

try:
    import yfinance as yf
    HAS_YFINANCE = True
except Exception:
    HAS_YFINANCE = False

MENU_NAME = "시장분석"
DEFAULT_KOFIA_API_KEY = "8e6163d2e4f4de6c5a77fd7cd7540b9a81b425621b2ba8808b97e9570242fb73"
DEFAULT_ECOS_API_KEY = "V2U5JDCVDL40A0G5DSC3"
DEFAULT_ECOS_NSI_STAT_CD = "523Y001"
DEFAULT_NAVER_CLIENT_ID = "b0IWGOne3WaxxRJD4tV_"
DEFAULT_NAVER_CLIENT_SECRET = "YOyQkfImmL"
ECOS_NSI_DATA_DICT = {DEFAULT_ECOS_NSI_STAT_CD: "뉴스심리지수"}
NAVER_DATALAB_SEARCH_URL = "https://openapi.naver.com/v1/datalab/search"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Referer": "https://finance.naver.com/",
}

KOFIA_BASE_URL = "https://apis.data.go.kr/1160100/service/GetKofiaStatisticsInfoService"
KOFIA_CREDIT_URL = f"{KOFIA_BASE_URL}/getGrantingOfCreditBalanceInfo"
KOFIA_CAPITAL_URL = f"{KOFIA_BASE_URL}/getSecuritiesMarketTotalCapitalInfo"


def _get_data_go_kr_key(override_key: str = "") -> str:
    """화면 입력 -> Secrets -> 환경변수 -> 기본 키 순으로 공공데이터포털 키 조회"""
    if override_key and override_key.strip():
        return override_key.strip()
    try:
        if "DATA_GO_KR_API_KEY" in st.secrets and str(st.secrets["DATA_GO_KR_API_KEY"]).strip():
            return str(st.secrets["DATA_GO_KR_API_KEY"]).strip()
    except Exception:
        pass
    env_key = os.getenv("DATA_GO_KR_API_KEY", "").strip()
    return env_key if env_key else DEFAULT_KOFIA_API_KEY


def _get_ecos_api_key(override_key: str = "") -> str:
    """화면 입력 -> Secrets -> 환경변수 -> 기본 키 순으로 한국은행 ECOS 인증키 조회"""
    if override_key and override_key.strip():
        return override_key.strip()
    try:
        if "BOK_ECOS_API_KEY" in st.secrets and str(st.secrets["BOK_ECOS_API_KEY"]).strip():
            return str(st.secrets["BOK_ECOS_API_KEY"]).strip()
    except Exception:
        pass
    env_key = os.getenv("BOK_ECOS_API_KEY", "").strip()
    return env_key if env_key else DEFAULT_ECOS_API_KEY


def _get_naver_datalab_credentials(override_id: str = "", override_secret: str = "") -> tuple[str, str]:
    """화면 입력 -> Secrets -> 환경변수 -> 기본값 순으로 네이버 데이터랩 API 인증정보 조회"""
    client_id = (override_id or "").strip()
    client_secret = (override_secret or "").strip()

    if not client_id:
        try:
            if "NAVER_CLIENT_ID" in st.secrets and str(st.secrets["NAVER_CLIENT_ID"]).strip():
                client_id = str(st.secrets["NAVER_CLIENT_ID"]).strip()
        except Exception:
            pass
    if not client_id:
        client_id = os.getenv("NAVER_CLIENT_ID", "").strip()
    if not client_id:
        client_id = DEFAULT_NAVER_CLIENT_ID

    if not client_secret:
        try:
            if "NAVER_CLIENT_SECRET" in st.secrets and str(st.secrets["NAVER_CLIENT_SECRET"]).strip():
                client_secret = str(st.secrets["NAVER_CLIENT_SECRET"]).strip()
        except Exception:
            pass
    if not client_secret:
        client_secret = os.getenv("NAVER_CLIENT_SECRET", "").strip()
    if not client_secret:
        client_secret = DEFAULT_NAVER_CLIENT_SECRET

    return client_id, client_secret


def _parse_num(val) -> float:
    """문자열/숫자 필드를 안전하게 float으로 변환"""
    if val is None or val == "":
        return np.nan
    s = str(val).replace("%", "").replace("원", "").replace(",", "").strip()
    if s in ("", "-", "N/A", "nan", "None", "null"):
        return np.nan
    try:
        return float(s)
    except ValueError:
        return np.nan


def _parse_api_date(val) -> datetime | None:
    """YYYYMMDD 또는 YYYY-MM-DD 형식 날짜 파싱"""
    if not val:
        return None
    s = str(val).strip().replace(".", "-").replace("/", "-")
    for fmt in ("%Y%m%d", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    return None


def _parse_naver_date(val: str) -> datetime | None:
    """YY.MM.DD 또는 YYYY.MM.DD 형식 날짜 파싱"""
    if not val:
        return None
    s = val.strip().replace("/", "-").replace(".", "-")
    parts = s.split("-")
    if len(parts) == 3 and len(parts[0]) == 2:
        s = f"20{s}"
    try:
        return datetime.strptime(s, "%Y-%m-%d")
    except ValueError:
        return None


def get_product(KEY, STAT_CD, PERIOD, START_DATE, END_DATE):
    """한국은행 ECOS API에서 XML row 가져오기 (재시도 포함)"""
    url = (
        f"http://ecos.bok.or.kr/api/StatisticSearch/"
        f"{KEY}/xml/kr/1/30000/{STAT_CD}/{PERIOD}/{START_DATE}/{END_DATE}/"
    )

    session = requests.Session()
    retry_strategy = Retry(
        total=3, backoff_factor=1, status_forcelist=[500, 502, 503, 504]
    )
    adapter = HTTPAdapter(max_retries=retry_strategy)
    session.mount("http://", adapter)

    try:
        response = session.get(url, timeout=10)
        response.raise_for_status()
        xml_content = response.content.decode("utf-8")
        xml_obj = BeautifulSoup(xml_content, "lxml-xml")
        return xml_obj.find_all("row")
    except Exception:
        return None


def fetch_nsi_data(period="3y", ecos_key=DEFAULT_ECOS_API_KEY, stat_cd=DEFAULT_ECOS_NSI_STAT_CD):
    """첨부 코드 구조 기반 뉴스심리지수(NSI) 데이터 가져오기"""
    end_date = datetime.now()
    if period == "3y":
        start_date = end_date - timedelta(days=3 * 365)
    else:
        try:
            years = int(str(period)[:-1])
            start_date = end_date - timedelta(days=years * 365)
        except Exception:
            return None

    start_str = start_date.strftime("%Y%m%d")
    end_str = min(end_date, datetime.now()).strftime("%Y%m%d")
    clean_key = (ecos_key or "").strip()
    clean_stat = (stat_cd or DEFAULT_ECOS_NSI_STAT_CD).strip() or DEFAULT_ECOS_NSI_STAT_CD

    if not clean_key:
        return None

    result_list = []
    for k in [clean_stat]:
        rows = get_product(clean_key, k, "D", start_str, end_str)
        if rows is None:
            return None
        for p in range(len(rows)):
            info_list = []
            for i in [
                "STAT_CODE", "STAT_NAME", "ITEM_CODE1", "ITEM_NAME1",
                "ITEM_CODE2", "ITEM_NAME2", "ITEM_CODE3", "ITEM_NAME3",
                "UNIT_NAME", "TIME", "DATA_VALUE",
            ]:
                try:
                    individual_info = rows[p].find(i).text
                except Exception:
                    individual_info = ""
                info_list.append(individual_info)
            result_list.append(info_list)

    if not result_list:
        return pd.DataFrame(columns=["Date", "NSI"])

    df = pd.DataFrame(
        result_list,
        columns=[
            "통계표코드", "통계명", "통계항목1코드", "통계항목명1",
            "통계항목2코드", "통계항목명2", "통계항목3코드", "통계항목명3",
            "단위", "시점", "값",
        ],
    ).drop_duplicates()

    df["시점"] = pd.to_datetime(df["시점"], errors="coerce")
    df["값"] = pd.to_numeric(df["값"], errors="coerce")
    df = df.dropna(subset=["시점", "값"])
    df["시점"] = df["시점"].dt.tz_localize(None)
    return df[["시점", "값"]].rename(columns={"시점": "Date", "값": "NSI"})


@st.cache_data(ttl=3600 * 6, show_spinner=False)
def _fetch_nsi_from_ecos(
    start_str: str,
    end_str: str,
    ecos_key: str,
    stat_cd: str = DEFAULT_ECOS_NSI_STAT_CD,
    refresh_nonce: int = 0,
) -> tuple[pd.DataFrame, str]:
    """fetch_nsi_data 로직을 활용해 시장분석용 NSI 시계열(Date 인덱스) 반환"""
    _ = refresh_nonce
    clean_key = (ecos_key or "").strip()
    clean_stat = (stat_cd or DEFAULT_ECOS_NSI_STAT_CD).strip() or DEFAULT_ECOS_NSI_STAT_CD
    if not clean_key:
        return pd.DataFrame(columns=["NSI"]), "ECOS 키 없음"

    s_dt = _parse_api_date(start_str)
    e_dt = _parse_api_date(end_str)
    if not s_dt or not e_dt:
        return pd.DataFrame(columns=["NSI"]), "날짜 형식 오류"

    days = max((e_dt - s_dt).days, 1)
    years = max(1, int(np.ceil(days / 365.0)))
    raw_nsi = fetch_nsi_data(period=f"{years}y", ecos_key=clean_key, stat_cd=clean_stat)

    if raw_nsi is None:
        return pd.DataFrame(columns=["NSI"]), f"{clean_stat} 조회 실패"
    if raw_nsi.empty:
        return pd.DataFrame(columns=["NSI"]), f"{clean_stat} 조회 결과 없음"

    nsi_df = (
        raw_nsi.loc[(raw_nsi["Date"] >= s_dt) & (raw_nsi["Date"] <= e_dt)]
        .drop_duplicates("Date")
        .set_index("Date")
        .sort_index()
    )
    if nsi_df.empty:
        return pd.DataFrame(columns=["NSI"]), f"{clean_stat} 기간 내 값 없음"
    return nsi_df, f"정상({clean_stat}, {len(nsi_df)}건)"


@st.cache_data(ttl=3600 * 6, show_spinner=False)
def _fetch_stock_search_trend_from_datalab(
    start_dt: datetime,
    end_dt: datetime,
    client_id: str,
    client_secret: str,
    keyword: str = "주식",
    refresh_nonce: int = 0,
) -> tuple[pd.DataFrame, str]:
    """
    네이버 데이터랩 통합검색어 트렌드 API(POST /v1/datalab/search)로
    주제어 '주식'의 일간 상대 검색량(ratio)을 조회합니다.
    """
    _ = refresh_nonce
    cid = (client_id or "").strip()
    csec = (client_secret or "").strip()
    kw = (keyword or "주식").strip() or "주식"

    if not cid or not csec:
        return pd.DataFrame(columns=["SEARCH_RATIO"]), "키 미입력"

    headers = {
        "X-Naver-Client-Id": cid,
        "X-Naver-Client-Secret": csec,
        "Content-Type": "application/json",
    }

    records = []
    cur_start = max(start_dt, datetime(2016, 1, 1))
    final_end = end_dt

    while cur_start <= final_end:
        cur_end = min(cur_start + timedelta(days=364), final_end)
        payload = {
            "startDate": cur_start.strftime("%Y-%m-%d"),
            "endDate": cur_end.strftime("%Y-%m-%d"),
            "timeUnit": "date",
            "keywordGroups": [
                {
                    "groupName": kw,
                    "keywords": [kw],
                }
            ],
        }
        try:
            res = requests.post(NAVER_DATALAB_SEARCH_URL, headers=headers, json=payload, timeout=10)
            if res.status_code != 200:
                if not records:
                    return pd.DataFrame(columns=["SEARCH_RATIO"]), f"HTTP {res.status_code}"
                break
            data = res.json()
            results = data.get("results", [])
            if results and isinstance(results, list):
                for pt in results[0].get("data", []):
                    dt = _parse_api_date(pt.get("period"))
                    ratio_val = _parse_num(pt.get("ratio"))
                    if dt and pd.notna(ratio_val):
                        records.append({"Date": dt, "SEARCH_RATIO": ratio_val})
        except Exception as exc:
            if not records:
                return pd.DataFrame(columns=["SEARCH_RATIO"]), f"오류({type(exc).__name__})"
            break

        cur_start = cur_end + timedelta(days=1)

    if not records:
        return pd.DataFrame(columns=["SEARCH_RATIO"]), "데이터 없음"

    df_search = (
        pd.DataFrame(records)
        .drop_duplicates("Date")
        .set_index("Date")
        .sort_index()
    )
    return df_search, f"정상('{kw}', {len(df_search)}건)"


def _build_kofia_url(endpoint_url: str, service_key: str, start_str: str, end_str: str, page_no: int = 1, num_rows: int = 1000) -> str:
    """공공데이터포털 인코딩/디코딩 인증키 이중 인코딩 방지 URL 생성"""
    safe_rows = min(max(int(num_rows), 1), 10000)
    encoded_key = service_key if "%" in service_key else quote(unquote(service_key), safe="")
    return (
        f"{endpoint_url}"
        f"?serviceKey={encoded_key}"
        f"&resultType=json"
        f"&numOfRows={safe_rows}"
        f"&pageNo={page_no}"
        f"&beginBasDt={start_str}"
        f"&endBasDt={end_str}"
    )


def _fetch_kofia_paged_items(endpoint_url: str, start_str: str, end_str: str, service_key: str) -> tuple[list[dict], str]:
    """활용가이드(numOfRows 최대 10,000건 제한)를 준수하여 전체 페이지 item 목록 수집"""
    if not service_key:
        return [], "인증키 없음"

    all_items: list[dict] = []
    page_no = 1
    num_rows = 1000
    max_pages = 20

    while page_no <= max_pages:
        url = _build_kofia_url(endpoint_url, service_key, start_str, end_str, page_no=page_no, num_rows=num_rows)
        try:
            res = requests.get(url, timeout=10)
            res.raise_for_status()
            payload = res.json()
        except Exception as exc:
            if not all_items:
                return [], f"요청 오류({type(exc).__name__})"
            break

        header = payload.get("response", {}).get("header", {})
        result_code = str(header.get("resultCode", ""))
        if result_code and result_code != "00":
            result_msg = header.get("resultMsg", "오류")
            if not all_items:
                return [], f"코드 {result_code}: {result_msg}"
            break

        body = payload.get("response", {}).get("body", {})
        items_wrap = body.get("items", {})
        items = items_wrap.get("item", []) if isinstance(items_wrap, dict) else []
        if isinstance(items, dict):
            items = [items]
        if not isinstance(items, list) or not items:
            break

        all_items.extend([it for it in items if isinstance(it, dict)])

        total_count_raw = body.get("totalCount")
        try:
            total_count = int(total_count_raw) if total_count_raw is not None else len(all_items)
        except (ValueError, TypeError):
            total_count = len(all_items)

        if len(all_items) >= total_count or len(items) < num_rows:
            break
        page_no += 1

    if not all_items:
        return [], "조회 건수 0"
    return all_items, "정상"


@st.cache_data(ttl=3600 * 6, show_spinner=False)
def _fetch_kofia_deposit_and_credit(start_str: str, end_str: str, service_key: str, refresh_nonce: int = 0) -> tuple[pd.DataFrame, str]:
    """
    활용가이드 명세 기반 수집:
    - 5) 증시자금추이(getSecuritiesMarketTotalCapitalInfo): invrDpsgAmt(투자자예탁금), brkTrdUcolMny(위탁매매미수금)
    - 4) 신용공여잔고추이(getGrantingOfCreditBalanceInfo): crdTrFingWhl(신용거래융자 전체)
    """
    _ = refresh_nonce
    status_parts = []
    frames = []

    cap_items, cap_status = _fetch_kofia_paged_items(KOFIA_CAPITAL_URL, start_str, end_str, service_key)
    cap_rows = []
    for item in cap_items:
        dt = _parse_api_date(item.get("basDt"))
        if not dt:
            continue
        deposit_raw = _parse_num(item.get("invrDpsgAmt"))
        rcvbl_raw = _parse_num(item.get("brkTrdUcolMny"))
        cap_rows.append({
            "Date": dt,
            "DEPOSIT_API": deposit_raw / 1e8 if pd.notna(deposit_raw) else np.nan,
            "RECEIVABLE_API": rcvbl_raw / 1e8 if pd.notna(rcvbl_raw) else np.nan,
        })
    if cap_rows:
        df_cap = pd.DataFrame(cap_rows).drop_duplicates("Date").set_index("Date").sort_index()
        frames.append(df_cap)
        status_parts.append("증시자금추이(예탁금)")
    else:
        status_parts.append(f"증시자금추이({cap_status})")

    crd_items, crd_status = _fetch_kofia_paged_items(KOFIA_CREDIT_URL, start_str, end_str, service_key)
    crd_rows = []
    for item in crd_items:
        dt = _parse_api_date(item.get("basDt"))
        if not dt:
            continue
        credit_raw = _parse_num(item.get("crdTrFingWhl"))
        credit_kospi_raw = _parse_num(item.get("crdTrFingScrs"))
        credit_kosdaq_raw = _parse_num(item.get("crdTrFingKosdaq"))
        crd_rows.append({
            "Date": dt,
            "CREDIT_API": credit_raw / 1e8 if pd.notna(credit_raw) else np.nan,
            "CREDIT_KOSPI_API": credit_kospi_raw / 1e8 if pd.notna(credit_kospi_raw) else np.nan,
            "CREDIT_KOSDAQ_API": credit_kosdaq_raw / 1e8 if pd.notna(credit_kosdaq_raw) else np.nan,
        })
    if crd_rows:
        df_crd = pd.DataFrame(crd_rows).drop_duplicates("Date").set_index("Date").sort_index()
        frames.append(df_crd)
        status_parts.append("신용공여잔고추이(신용융자)")
    else:
        status_parts.append(f"신용공여잔고추이({crd_status})")

    if not frames:
        return pd.DataFrame(), " / ".join(status_parts)

    merged = frames[0]
    for extra in frames[1:]:
        merged = merged.join(extra, how="outer")
    return merged.sort_index(), " / ".join(status_parts)


def _fetch_deposit_credit_from_naver(start_dt: datetime, years: int = 5) -> pd.DataFrame:
    """네이버 금융 sise_deposit.naver (table.type_1) 폴백 크롤러"""
    base_url = "https://finance.naver.com/sise/sise_deposit.naver"
    max_pages = max(years * 15, 25)
    all_rows = []

    for page in range(1, max_pages + 1):
        params = {"page": page} if page > 1 else None
        try:
            res = requests.get(base_url, params=params, headers=HEADERS, timeout=6)
            res.encoding = "euc-kr"
            soup = BeautifulSoup(res.text, "html.parser")

            page_rows = []
            page_oldest_dt = None

            for tr in soup.select("table.type_1 tr"):
                cols = [td.get_text(strip=True) for td in tr.select("td")]
                if len(cols) >= 6 and cols[0]:
                    dt = _parse_naver_date(cols[0])
                    if dt is None:
                        continue
                    page_rows.append(cols[:6])
                    page_oldest_dt = dt

            if not page_rows:
                break

            all_rows.extend(page_rows)

            if page_oldest_dt and page_oldest_dt < start_dt:
                break
        except Exception:
            break

    if not all_rows:
        return pd.DataFrame(columns=["DEPOSIT", "CREDIT", "CREDIT_RATIO"])

    raw_df = pd.DataFrame(
        all_rows,
        columns=["날짜", "고객예탁금", "전일대비_예탁금", "신용잔고", "전일대비_신용", "신용잔고율"],
    )
    raw_df["Date"] = raw_df["날짜"].apply(_parse_naver_date)
    raw_df = raw_df.dropna(subset=["Date"])
    raw_df["DEPOSIT"] = raw_df["고객예탁금"].apply(_parse_num)
    raw_df["CREDIT"] = raw_df["신용잔고"].apply(_parse_num)
    raw_df["CREDIT_RATIO"] = raw_df["신용잔고율"].apply(_parse_num)

    return (
        raw_df[["Date", "DEPOSIT", "CREDIT", "CREDIT_RATIO"]]
        .drop_duplicates("Date")
        .set_index("Date")
        .sort_index()
    )


def _fetch_index_from_pykrx(start_str: str, end_str: str) -> tuple[pd.DataFrame, pd.Series | None]:
    """pykrx로 KOSPI/KOSDAQ 및 KOSPI PBR 조회 (KRX 차단 시 빈 값 반환)"""
    if not HAS_PYKRX:
        return pd.DataFrame(), None

    df_out = pd.DataFrame()
    pbr_series = None

    try:
        kospi = stock.get_index_ohlcv(start_str, end_str, "1001")
        if kospi is not None and not kospi.empty and {"종가", "거래대금"}.issubset(kospi.columns):
            kospi_sub = kospi[["종가", "거래대금"]].copy()
            kospi_sub.columns = ["KOSPI", "KOSPI_TV"]
            kospi_sub.index = pd.to_datetime(kospi_sub.index)
            df_out = kospi_sub
    except Exception:
        pass

    try:
        kosdaq = stock.get_index_ohlcv(start_str, end_str, "2001")
        if kosdaq is not None and not kosdaq.empty and "종가" in kosdaq.columns:
            kosdaq_sub = kosdaq[["종가"]].copy()
            kosdaq_sub.columns = ["KOSDAQ"]
            kosdaq_sub.index = pd.to_datetime(kosdaq_sub.index)
            df_out = kosdaq_sub if df_out.empty else df_out.join(kosdaq_sub, how="outer")
    except Exception:
        pass

    try:
        fund = stock.get_index_fundamental(start_str, end_str, "1001")
        if fund is not None and not fund.empty and "PBR" in fund.columns:
            pbr_series = pd.to_numeric(fund["PBR"], errors="coerce")
            pbr_series.index = pd.to_datetime(pbr_series.index)
    except Exception:
        pbr_series = None

    return df_out, pbr_series


def _fetch_index_from_yfinance(start_dt: datetime, end_dt: datetime) -> pd.DataFrame:
    """pykrx 실패 시 yfinance(^KS11, ^KQ11) 폴백 조회"""
    if not HAS_YFINANCE:
        return pd.DataFrame()

    frames = []
    tickers = {"^KS11": ("KOSPI", "KOSPI_TV"), "^KQ11": ("KOSDAQ", None)}

    for symbol, (close_col, vol_col) in tickers.items():
        try:
            hist = yf.download(
                symbol,
                start=start_dt.strftime("%Y-%m-%d"),
                end=(end_dt + timedelta(days=1)).strftime("%Y-%m-%d"),
                progress=False,
                auto_adjust=False,
            )
            if hist is None or hist.empty:
                continue

            if isinstance(hist.columns, pd.MultiIndex):
                hist.columns = hist.columns.get_level_values(0)

            idx = pd.to_datetime(hist.index).tz_localize(None)
            sub = pd.DataFrame(index=idx)
            sub[close_col] = pd.to_numeric(hist["Close"], errors="coerce").values
            if vol_col and "Volume" in hist.columns:
                sub[vol_col] = (
                    pd.to_numeric(hist["Volume"], errors="coerce").values
                    * pd.to_numeric(hist["Close"], errors="coerce").values
                )
            frames.append(sub)
        except Exception:
            continue

    if not frames:
        return pd.DataFrame()

    merged = frames[0]
    for extra in frames[1:]:
        merged = merged.join(extra, how="outer")
    return merged.sort_index()


@st.cache_data(ttl=3600 * 6, show_spinner=False)
def fetch_market_bottom_data(
    years: int = 5,
    api_key: str = DEFAULT_KOFIA_API_KEY,
    ecos_key: str = DEFAULT_ECOS_API_KEY,
    ecos_stat_cd: str = DEFAULT_ECOS_NSI_STAT_CD,
    naver_client_id: str = DEFAULT_NAVER_CLIENT_ID,
    naver_client_secret: str = DEFAULT_NAVER_CLIENT_SECRET,
    search_keyword: str = "주식",
    refresh_nonce: int = 0,
) -> tuple[pd.DataFrame, str]:
    """시장 저점 지수 산출용 시계열 통합 수집"""
    _ = refresh_nonce
    end_dt = datetime.today()
    start_dt = end_dt - timedelta(days=365 * (years + 1))
    start_str = start_dt.strftime("%Y%m%d")
    end_str = end_dt.strftime("%Y%m%d")

    sources = []
    df, pbr_series = _fetch_index_from_pykrx(start_str, end_str)

    if not df.empty and "KOSPI" in df.columns and df["KOSPI"].notna().any():
        sources.append("KRX(pykrx)")
    else:
        yf_df = _fetch_index_from_yfinance(start_dt, end_dt)
        if not yf_df.empty:
            df = yf_df if df.empty else yf_df.combine_first(df)
            sources.append("Yahoo Finance")

    if df.empty:
        return pd.DataFrame(), "데이터 조회 실패"

    df.index = pd.to_datetime(df.index)
    df = df.sort_index()

    for col in ["KOSPI", "KOSDAQ", "KOSPI_TV"]:
        if col not in df.columns:
            df[col] = np.nan

    if pbr_series is not None and not pbr_series.dropna().empty:
        df = df.join(pbr_series.rename("PBR"), how="left")
        df["PBR"] = df["PBR"].ffill()
    else:
        kospi_base = df["KOSPI"].rolling(500, min_periods=60).mean()
        df["PBR"] = (df["KOSPI"] / kospi_base).replace([np.inf, -np.inf], np.nan)
        sources.append("PBR 근사치")

    df["RET"] = df["KOSPI"].pct_change()
    df["RVOL_20"] = df["RET"].rolling(20).std() * np.sqrt(252) * 100
    df["TV_MA20"] = df["KOSPI_TV"].rolling(20, min_periods=5).mean()

    df_kofia, kofia_status = _fetch_kofia_deposit_and_credit(start_str, end_str, api_key, refresh_nonce=refresh_nonce)
    if not df_kofia.empty:
        df = df.join(df_kofia, how="left")
        sources.append(f"금투협 API({kofia_status})")

    has_api_deposit = "DEPOSIT_API" in df.columns and df["DEPOSIT_API"].notna().any()
    has_api_credit = "CREDIT_API" in df.columns and df["CREDIT_API"].notna().any()

    if not (has_api_deposit and has_api_credit):
        df_naver = _fetch_deposit_credit_from_naver(start_dt, years=years)
        if not df_naver.empty:
            df = df.join(df_naver, how="left")
            sources.append("네이버 폴백/보완")

    if "DEPOSIT_API" in df.columns and "DEPOSIT" in df.columns:
        df["DEPOSIT"] = df["DEPOSIT_API"].combine_first(df["DEPOSIT"]).ffill()
    elif "DEPOSIT_API" in df.columns:
        df["DEPOSIT"] = df["DEPOSIT_API"].ffill()
    elif "DEPOSIT" in df.columns:
        df["DEPOSIT"] = df["DEPOSIT"].ffill()
    else:
        df["DEPOSIT"] = np.nan

    if "CREDIT_API" in df.columns and "CREDIT" in df.columns:
        df["CREDIT"] = df["CREDIT_API"].combine_first(df["CREDIT"]).ffill()
    elif "CREDIT_API" in df.columns:
        df["CREDIT"] = df["CREDIT_API"].ffill()
    elif "CREDIT" in df.columns:
        df["CREDIT"] = df["CREDIT"].ffill()
    else:
        df["CREDIT"] = np.nan

    df["RECEIVABLE"] = df["RECEIVABLE_API"].ffill() if "RECEIVABLE_API" in df.columns else np.nan
    df["CREDIT_RATIO"] = df["CREDIT_RATIO"].ffill() if "CREDIT_RATIO" in df.columns else np.nan

    # ⑤ 한은 ECOS 뉴스심리지수 병합 (한국은행_뉴스심리지수.py 로직 반영)
    df_nsi, nsi_status = _fetch_nsi_from_ecos(
        start_str,
        end_str,
        ecos_key,
        stat_cd=ecos_stat_cd,
        refresh_nonce=refresh_nonce,
    )
    if not df_nsi.empty:
        combined_idx = df.index.union(df_nsi.index).sort_values()
        df = df.reindex(combined_idx)
        df = df.join(df_nsi, how="left")
        df["NSI"] = df["NSI"].ffill()
        df = df.loc[df["KOSPI"].notna() | df["KOSDAQ"].notna()]
        sources.append(f"한은 ECOS NSI({nsi_status})")
    else:
        df["NSI"] = np.nan
        sources.append(f"한은 ECOS NSI({nsi_status})")

    # ⑥ 네이버 데이터랩 검색어 트렌드('주식') 병합
    df_search, search_status = _fetch_stock_search_trend_from_datalab(
        start_dt,
        end_dt,
        naver_client_id,
        naver_client_secret,
        keyword=search_keyword,
        refresh_nonce=refresh_nonce,
    )
    if not df_search.empty:
        df = df.join(df_search, how="left")
        df["SEARCH_RATIO"] = df["SEARCH_RATIO"].ffill()
        sources.append(f"네이버 데이터랩({search_status})")
    else:
        df["SEARCH_RATIO"] = np.nan
        sources.append(f"네이버 데이터랩({search_status})")

    return df, " / ".join(sources) if sources else "기본"


def calculate_bottom_index(df: pd.DataFrame, window: int = 500, weights: dict = None) -> pd.DataFrame:
    """각 지표를 과거 window 거래일 기준 백분위 순위(0~100점)로 변환 후 가중 평균"""
    if df.empty:
        return df

    if weights is None:
        weights = {
            "TV_MA20": 0.16,
            "DEPOSIT": 0.16,
            "CREDIT": 0.20,
            "RVOL_20": 0.13,
            "PBR": 0.17,
            "NSI": 0.08,
            "SEARCH_RATIO": 0.10,
        }

    res = df.copy()
    min_p = min(20, max(5, window // 10))

    def _low_is_bottom(s: pd.Series) -> pd.Series:
        s_num = pd.to_numeric(s, errors="coerce")
        if s_num.notna().sum() < min_p:
            return pd.Series(np.nan, index=s.index)
        return (1.0 - s_num.rolling(window, min_periods=min_p).rank(pct=True)) * 100.0

    def _high_is_bottom(s: pd.Series) -> pd.Series:
        s_num = pd.to_numeric(s, errors="coerce")
        if s_num.notna().sum() < min_p:
            return pd.Series(np.nan, index=s.index)
        return s_num.rolling(window, min_periods=min_p).rank(pct=True) * 100.0

    res["SCORE_TV"] = _low_is_bottom(res["TV_MA20"])
    res["SCORE_DEPOSIT"] = _low_is_bottom(res["DEPOSIT"])
    res["SCORE_CREDIT"] = _low_is_bottom(res["CREDIT"])
    res["SCORE_PBR"] = _low_is_bottom(res["PBR"])
    res["SCORE_VOL"] = _high_is_bottom(res["RVOL_20"])
    res["SCORE_NSI"] = _low_is_bottom(res["NSI"]) if "NSI" in res.columns else np.nan
    res["SCORE_SEARCH"] = _low_is_bottom(res["SEARCH_RATIO"]) if "SEARCH_RATIO" in res.columns else np.nan

    rolling_credit_min = res["CREDIT"].rolling(window, min_periods=20).min()
    res["CREDIT_FROM_MIN_PCT"] = ((res["CREDIT"] - rolling_credit_min) / rolling_credit_min) * 100.0

    score_cols = {
        "TV_MA20": "SCORE_TV",
        "DEPOSIT": "SCORE_DEPOSIT",
        "CREDIT": "SCORE_CREDIT",
        "RVOL_20": "SCORE_VOL",
        "PBR": "SCORE_PBR",
        "NSI": "SCORE_NSI",
        "SEARCH_RATIO": "SCORE_SEARCH",
    }

    weighted_sum = pd.Series(0.0, index=res.index)
    valid_weight_sum = pd.Series(0.0, index=res.index)

    for key, col in score_cols.items():
        if col not in res.columns:
            continue
        w = weights.get(key, 0.0)
        valid_mask = res[col].notna()
        weighted_sum += res[col].fillna(0.0) * w
        valid_weight_sum += valid_mask.astype(float) * w

    res["BOTTOM_INDEX"] = np.where(valid_weight_sum > 0, weighted_sum / valid_weight_sum, np.nan)
    return res


def _trigger_refresh():
    """캐시를 초기화하고 재조회 논스를 증가시켜 화면을 갱신"""
    st.cache_data.clear()
    st.session_state["market_refresh_nonce"] = st.session_state.get("market_refresh_nonce", 0) + 1
    st.rerun()


def render():
    """app.py에서 호출하는 메인 렌더링 함수"""
    if "market_refresh_nonce" not in st.session_state:
        st.session_state["market_refresh_nonce"] = 0

    head_left, head_right = st.columns([6, 1])
    with head_left:
        st.title(f"📊 {MENU_NAME} : 한국 증시 저점 신호 지수")
    with head_right:
        st.write("")
        if st.button("🔄 새로고침", key="top_refresh_btn", use_container_width=True):
            _trigger_refresh()

    st.caption(
        "고객예탁금, 신용융자 잔고, 거래대금, 변동성, PBR, 한은 뉴스심리지수(523Y001), "
        "네이버 데이터랩 '주식' 검색량을 결합해 시장의 저점 및 신용 과열 구간을 진단합니다."
    )

    default_kofia_key = _get_data_go_kr_key()
    default_ecos_key = _get_ecos_api_key()
    default_naver_id, default_naver_secret = _get_naver_datalab_credentials()

    with st.expander("⚙️ 분석 기간, 기준선 및 API 키 설정", expanded=False):
        col1, col2, col3, col4 = st.columns(4)
        with col1:
            target_market = st.selectbox("비교 기준 지수", ["KOSPI", "KOSDAQ"], index=0)
        with col2:
            lookback_years = st.slider("차트 조회 기간 (년)", min_value=1, max_value=5, value=2)
        with col3:
            norm_window = st.selectbox("백분위/바닥 산출 기준 (거래일)", [250, 500, 750], index=0)
        with col4:
            buy_threshold = st.slider("강력 매수(저점) 기준선", min_value=65, max_value=90, value=78)

        k1, k2, k3 = st.columns(3)
        with k1:
            api_key_input = st.text_input(
                "공공데이터포털 서비스 키 (금투협)",
                value=default_kofia_key,
                type="password",
            )
        with k2:
            ecos_key_input = st.text_input(
                "한국은행 ECOS 인증키",
                value=default_ecos_key,
                type="password",
            )
        with k3:
            ecos_stat_input = st.text_input(
                "ECOS 뉴스심리지수 통계표 코드",
                value=DEFAULT_ECOS_NSI_STAT_CD,
                help="뉴스심리지수 통계표 코드 523Y001을 사용합니다.",
            )

        n1, n2, n3 = st.columns(3)
        with n1:
            naver_id_input = st.text_input(
                "네이버 데이터랩 Client ID",
                value=default_naver_id,
                type="password",
            )
        with n2:
            naver_secret_input = st.text_input(
                "네이버 데이터랩 Client Secret",
                value=default_naver_secret,
                type="password",
            )
        with n3:
            search_kw_input = st.text_input(
                "데이터랩 검색어 주제어",
                value="주식",
                help="기본값 '주식'. 통합검색어 트렌드 상대 지수(0~100)를 조회합니다.",
            )

        if st.button("🔄 설정 적용 및 데이터 새로고침", key="panel_refresh_btn"):
            _trigger_refresh()

    active_api_key = _get_data_go_kr_key(api_key_input)
    active_ecos_key = _get_ecos_api_key(ecos_key_input)
    active_ecos_stat = (ecos_stat_input or DEFAULT_ECOS_NSI_STAT_CD).strip() or DEFAULT_ECOS_NSI_STAT_CD
    active_naver_id, active_naver_secret = _get_naver_datalab_credentials(naver_id_input, naver_secret_input)
    active_search_kw = (search_kw_input or "주식").strip() or "주식"
    refresh_nonce = st.session_state["market_refresh_nonce"]

    with st.spinner("시장 지수, 자금 동향, 뉴스심리지수 및 네이버 데이터랩 검색량을 불러오는 중입니다..."):
        raw_df, data_source = fetch_market_bottom_data(
            years=5,
            api_key=active_api_key,
            ecos_key=active_ecos_key,
            ecos_stat_cd=active_ecos_stat,
            naver_client_id=active_naver_id,
            naver_client_secret=active_naver_secret,
            search_keyword=active_search_kw,
            refresh_nonce=refresh_nonce,
        )
        full_df = calculate_bottom_index(raw_df, window=norm_window)

    st.caption(f"데이터 소스: {data_source}")

    if full_df.empty or target_market not in full_df.columns:
        st.warning("지수 시계열 데이터를 가져오지 못했습니다. 네트워크 상태를 확인해주세요.")
        return

    cutoff_date = datetime.today() - timedelta(days=365 * lookback_years)
    plot_df = full_df[full_df.index >= cutoff_date].dropna(subset=[target_market, "BOTTOM_INDEX"])

    if len(plot_df) < 2:
        st.warning("선택한 기간에 표시할 유효 데이터가 부족합니다.")
        return

    latest = plot_df.iloc[-1]
    prev = plot_df.iloc[-2]
    latest_date = plot_df.index[-1].strftime("%Y-%m-%d")

    credit_inc = latest.get("CREDIT_FROM_MIN_PCT", np.nan)
    if pd.notna(credit_inc) and credit_inc >= 15.0:
        st.warning(
            f"⚠️ **신용잔고 과열 경계:** 현재 신용융자 잔고가 기준 기간 최저점 대비 **+{credit_inc:.1f}%** 상승했습니다. "
            "(바닥 대비 +15% 이상 구간은 레버리지 부담에 따른 시장 조정 주의 구간입니다.)"
        )

    st.subheader(f"📌 현재 시장 저점 지수 진단 ({latest_date} 기준)")
    m1, m2, m3, m4, m5, m6, m7, m8 = st.columns(8)

    curr_score = float(latest["BOTTOM_INDEX"])
    diff_score = curr_score - float(prev["BOTTOM_INDEX"])

    if curr_score >= buy_threshold:
        status_label = "🟢 강력 매수 구간"
    elif curr_score >= 60:
        status_label = "🟡 관심/분할매수"
    elif curr_score <= 25:
        status_label = "🔴 과열/경계 구간"
    else:
        status_label = "⚪ 중립 구간"

    def _fmt_metric(val, fmt_str, suffix=""):
        return f"{fmt_str.format(val)}{suffix}" if pd.notna(val) else "N/A"

    deposit_tril = latest["DEPOSIT"] / 10000 if pd.notna(latest["DEPOSIT"]) else np.nan
    credit_tril = latest["CREDIT"] / 10000 if pd.notna(latest["CREDIT"]) else np.nan
    credit_delta_str = (
        f"{credit_tril:.1f}조 (바닥+{credit_inc:.1f}%)"
        if pd.notna(credit_tril) and pd.notna(credit_inc)
        else _fmt_metric(credit_tril, "{:.1f}", "조원")
    )

    m1.metric("통합 저점 지수", f"{curr_score:.1f} 점", f"{diff_score:+.1f}p ({status_label})")
    m2.metric("① 예탁금 점수", _fmt_metric(latest["SCORE_DEPOSIT"], "{:.0f}", "점"), _fmt_metric(deposit_tril, "{:.1f}", "조원"), delta_color="off")
    m3.metric("② 거래대금 점수", _fmt_metric(latest["SCORE_TV"], "{:.0f}", "점"), _fmt_metric(latest["TV_MA20"] / 1e12 if pd.notna(latest["TV_MA20"]) else np.nan, "{:.1f}", "조(20일)"), delta_color="off")
    m4.metric("③ 신용잔고 점수", _fmt_metric(latest["SCORE_CREDIT"], "{:.0f}", "점"), credit_delta_str, delta_color="off")
    m5.metric("④ 변동성 점수", _fmt_metric(latest["SCORE_VOL"], "{:.0f}", "점"), _fmt_metric(latest["RVOL_20"], "{:.1f}", "%"), delta_color="off")
    m6.metric("⑤ 뉴스심리 점수", _fmt_metric(latest["SCORE_NSI"], "{:.0f}", "점"), _fmt_metric(latest["NSI"], "{:.1f}", "pt"), delta_color="off")
    m7.metric(f"⑥ {active_search_kw}검색 점수", _fmt_metric(latest["SCORE_SEARCH"], "{:.0f}", "점"), _fmt_metric(latest["SEARCH_RATIO"], "{:.1f}", "지수"), delta_color="off")
    m8.metric("⑩ PBR 점수", _fmt_metric(latest["SCORE_PBR"], "{:.0f}", "점"), _fmt_metric(latest["PBR"], "{:.2f}", "배"), delta_color="off")

    fig = make_subplots(
        rows=2,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.06,
        row_heights=[0.58, 0.42],
        subplot_titles=(
            f"{target_market} 지수 추이 및 저점 신호 발생 시점",
            "한국 증시 저점 신호 지수 (0~100점, 높을수록 공포/바닥 근접)",
        ),
    )

    fig.add_trace(
        go.Scatter(x=plot_df.index, y=plot_df[target_market], name=target_market, line=dict(color="#38bdf8", width=2)),
        row=1, col=1,
    )

    fig.add_trace(
        go.Scatter(
            x=plot_df.index,
            y=plot_df["BOTTOM_INDEX"],
            name="저점 신호 지수",
            line=dict(color="#f59e0b", width=1.8),
            fill="tozeroy",
            fillcolor="rgba(245, 158, 11, 0.15)",
        ),
        row=2, col=1,
    )

    fig.add_hline(y=buy_threshold, line_dash="dash", line_color="#ef4444", annotation_text=f"저점 매수선 ({buy_threshold}점)", row=2, col=1)
    fig.add_hline(y=25, line_dash="dot", line_color="#22c55e", annotation_text="과열 경계선 (25점)", row=2, col=1)

    buy_signals = plot_df[plot_df["BOTTOM_INDEX"] >= buy_threshold]
    if not buy_signals.empty:
        fig.add_trace(
            go.Scatter(
                x=buy_signals.index,
                y=buy_signals[target_market],
                mode="markers",
                name=f"저점 신호 ({buy_threshold}점↑)",
                marker=dict(color="#ef4444", size=6, symbol="circle"),
            ),
            row=1, col=1,
        )

    fig.update_layout(
        height=680,
        template="plotly_dark",
        hovermode="x unified",
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
        margin=dict(l=20, r=20, t=50, b=20),
    )
    fig.update_yaxes(title_text="지수 (pt)", row=1, col=1)
    fig.update_yaxes(title_text="저점 점수 (0~100)", range=[0, 105], row=2, col=1)
    st.plotly_chart(fig, use_container_width=True)

    tab1, tab2, tab3 = st.tabs(["💰 신용잔고·예탁금 vs 지수", "📈 개별 신호 점수 추이", "📋 최근 일별 데이터 테이블"])

    with tab1:
        fig_money = make_subplots(specs=[[{"secondary_y": True}]])
        if plot_df["CREDIT"].notna().any():
            fig_money.add_trace(
                go.Scatter(x=plot_df.index, y=plot_df["CREDIT"] / 10000, name="신용융자 잔고 (조원)", line=dict(color="#60a5fa", width=2)),
                secondary_y=False,
            )
        if plot_df["DEPOSIT"].notna().any():
            fig_money.add_trace(
                go.Scatter(x=plot_df.index, y=plot_df["DEPOSIT"] / 10000, name="투자자예탁금 (조원)", line=dict(color="#34d399", width=1.8, dash="dot")),
                secondary_y=False,
            )
        fig_money.add_trace(
            go.Scatter(x=plot_df.index, y=plot_df[target_market], name=target_market, line=dict(color="#f87171", width=1.8)),
            secondary_y=True,
        )
        fig_money.update_layout(
            height=420,
            template="plotly_dark",
            hovermode="x unified",
            legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
            margin=dict(l=20, r=20, t=30, b=20),
        )
        fig_money.update_yaxes(title_text="자금 규모 (조원)", secondary_y=False)
        fig_money.update_yaxes(title_text=f"{target_market} 지수", secondary_y=True)
        st.plotly_chart(fig_money, use_container_width=True)

    with tab2:
        fig_sub = go.Figure()
        sub_items = [
            ("SCORE_DEPOSIT", "① 예탁금 감소 점수"),
            ("SCORE_TV", "② 거래대금 감소 점수"),
            ("SCORE_CREDIT", "③ 신용잔고 감소 점수"),
            ("SCORE_VOL", "④ 변동성 상승 점수"),
            ("SCORE_NSI", "⑤ 뉴스심리 비관 점수"),
            ("SCORE_SEARCH", f"⑥ '{active_search_kw}' 검색량 감소 점수"),
            ("SCORE_PBR", "⑩ PBR 점수"),
        ]
        for col, label in sub_items:
            if col in plot_df.columns and plot_df[col].notna().any():
                fig_sub.add_trace(go.Scatter(x=plot_df.index, y=plot_df[col], name=label, mode="lines"))

        fig_sub.update_layout(
            height=400,
            template="plotly_dark",
            hovermode="x unified",
            yaxis=dict(title="점수 (0~100)", range=[0, 105]),
            margin=dict(l=20, r=20, t=30, b=20),
        )
        st.plotly_chart(fig_sub, use_container_width=True)

    with tab3:
        display_cols = [
            c for c in ["KOSPI", "KOSDAQ", "BOTTOM_INDEX", "DEPOSIT", "CREDIT", "RECEIVABLE", "CREDIT_FROM_MIN_PCT", "NSI", "SEARCH_RATIO", "PBR", "RVOL_20"]
            if c in plot_df.columns and plot_df[c].notna().any()
        ]
        display_df = plot_df[display_cols].sort_index(ascending=False).head(30).copy()

        rename_map = {
            "KOSPI": "코스피",
            "KOSDAQ": "코스닥",
            "BOTTOM_INDEX": "저점지수(점)",
            "DEPOSIT": "투자자예탁금(억)",
            "CREDIT": "신용융자전체(억)",
            "RECEIVABLE": "위탁매매미수금(억)",
            "CREDIT_FROM_MIN_PCT": "신용바닥대비(%)",
            "NSI": "뉴스심리지수",
            "SEARCH_RATIO": f"{active_search_kw}검색지수",
            "PBR": "코스피PBR",
            "RVOL_20": "변동성(%)",
        }
        display_df = display_df.rename(columns=rename_map)

        fmt_dict = {
            "코스피": "{:,.2f}",
            "코스닥": "{:,.2f}",
            "저점지수(점)": "{:.1f}",
            "투자자예탁금(억)": "{:,.0f}",
            "신용융자전체(억)": "{:,.0f}",
            "위탁매매미수금(억)": "{:,.0f}",
            "신용바닥대비(%)": "{:+.1f}%",
            "뉴스심리지수": "{:.2f}",
            f"{active_search_kw}검색지수": "{:.2f}",
            "코스피PBR": "{:.2f}",
            "변동성(%)": "{:.1f}",
        }
        active_fmt = {k: v for k, v in fmt_dict.items() if k in display_df.columns}
        st.dataframe(display_df.style.format(active_fmt, na_rep="-"), use_container_width=True)


if __name__ == "__main__":
    st.set_page_config(page_title=MENU_NAME, layout="wide")
    render()
