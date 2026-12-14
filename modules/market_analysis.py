import os
import re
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
DEFAULT_ECOS_NSI_STAT_CD = "AUTO"
DEFAULT_ECOS_NSI_ITEM_CD = "A001"
FALLBACK_ECOS_NSI_CODES = ["523Y001", "522Y001", "521Y001", "524Y001", "525Y001", "901Y009"]
DEFAULT_NAVER_CLIENT_ID = "b0IWGOne3WaxxRJD4tV_"
DEFAULT_NAVER_CLIENT_SECRET = "YOyQkfImmL"
NAVER_DATALAB_SEARCH_URL = "https://openapi.naver.com/v1/datalab/search"

DEFAULT_WEIGHTS = {
    "DEPOSIT": 0.16,
    "TV_MA20": 0.16,
    "CREDIT": 0.20,
    "RVOL_20": 0.13,
    "NSI": 0.08,
    "SEARCH_RATIO": 0.10,
    "PBR": 0.17,
}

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
    if not val:
        return None
    s = str(val).strip().replace(".", "-").replace("/", "-")
    m = re.match(r"^(\d{4})-?W(\d{1,2})$", s, re.IGNORECASE)
    if m:
        year = int(m.group(1))
        week = int(m.group(2))
        try:
            return datetime.strptime(f"{year}-W{week:02d}-1", "%Y-W%W-%w")
        except ValueError:
            pass
    for fmt in ("%Y%m%d", "%Y-%m-%d", "%Y%m"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    return None


def _parse_naver_date(val: str) -> datetime | None:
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


def _build_retry_session() -> requests.Session:
    session = requests.Session()
    retry_strategy = Retry(
        total=2, backoff_factor=0.5, status_forcelist=[500, 502, 503, 504]
    )
    adapter = HTTPAdapter(max_retries=retry_strategy)
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    return session


@st.cache_data(ttl=3600 * 12, show_spinner=False)
def _discover_ecos_nsi_stat_codes(api_key: str) -> list[str]:
    """ECOS StatisticTableList API에서 '뉴스심리지수' 통계표 코드를 자동 탐색"""
    clean_key = (api_key or "").strip()
    if not clean_key:
        return []

    discovered: list[str] = []
    session = _build_retry_session()
    start_idx = 1
    page_size = 1000

    for _ in range(5):
        end_idx = start_idx + page_size - 1
        url = f"https://ecos.bok.or.kr/api/StatisticTableList/{clean_key}/json/kr/{start_idx}/{end_idx}/"
        try:
            res = session.get(url, timeout=10)
            res.raise_for_status()
            payload = res.json()
            block = payload.get("StatisticTableList", {})
            rows = block.get("row", [])
            if isinstance(rows, dict):
                rows = [rows]
            if not isinstance(rows, list) or not rows:
                break

            for r in rows:
                if not isinstance(r, dict):
                    continue
                stat_name = str(r.get("STAT_NAME", ""))
                stat_code = str(r.get("STAT_CODE", "")).strip()
                srch_yn = str(r.get("SRCH_YN", "Y")).strip().upper()
                if "뉴스심리" in stat_name and stat_code and srch_yn != "N":
                    if stat_code not in discovered:
                        discovered.append(stat_code)

            total_cnt = int(block.get("list_total_count", len(rows)))
            if end_idx >= total_cnt or len(rows) < page_size:
                break
            start_idx += page_size
        except Exception:
            break

    return discovered


def fetch_ecos_nsi_series(
    api_key: str,
    stat_code: str,
    period: str,
    start_date: str,
    end_date: str,
    item_code1: str = "",
) -> pd.DataFrame:
    """ECOS StatisticSearch JSON API 전체 페이징 호출 후 TIME, DATA_VALUE DataFrame 반환"""
    clean_key = (api_key or "").strip()
    clean_stat = (stat_code or "").strip()
    clean_item = (item_code1 or "").strip()
    if not clean_key or not clean_stat:
        return pd.DataFrame(columns=["TIME", "DATA_VALUE"])

    session = _build_retry_session()
    all_rows: list[dict] = []
    start_idx = 1
    page_size = 1000

    for _ in range(15):
        end_idx = start_idx + page_size - 1
        base = (
            f"https://ecos.bok.or.kr/api/StatisticSearch/"
            f"{clean_key}/json/kr/{start_idx}/{end_idx}/{clean_stat}/{period}/{start_date}/{end_date}"
        )
        url = f"{base}/{clean_item}" if clean_item else base

        try:
            res = session.get(url, timeout=10)
            res.raise_for_status()
            payload = res.json()
            if "RESULT" in payload and not payload.get("StatisticSearch"):
                break
            block = payload.get("StatisticSearch", {})
            rows = block.get("row", [])
            if isinstance(rows, dict):
                rows = [rows]
            if not isinstance(rows, list) or not rows:
                break

            all_rows.extend([r for r in rows if isinstance(r, dict)])
            total_cnt = int(block.get("list_total_count", len(all_rows)))
            if end_idx >= total_cnt or len(rows) < page_size:
                break
            start_idx += page_size
        except Exception:
            break

    if not all_rows:
        return pd.DataFrame(columns=["TIME", "DATA_VALUE"])

    df = pd.DataFrame(all_rows)
    if "TIME" not in df.columns or "DATA_VALUE" not in df.columns:
        return pd.DataFrame(columns=["TIME", "DATA_VALUE"])

    if "ITEM_CODE1" in df.columns and not clean_item:
        nsi_rows = df[df["ITEM_CODE1"].astype(str).str.strip() == "A001"]
        if not nsi_rows.empty:
            df = nsi_rows

    df["DATA_VALUE"] = pd.to_numeric(df["DATA_VALUE"], errors="coerce")
    df = df.dropna(subset=["TIME", "DATA_VALUE"])
    return df[["TIME", "DATA_VALUE"]]


def _build_item_candidates(item_cd: str) -> list[str]:
    raw = (item_cd or "").strip()
    candidates = [raw, DEFAULT_ECOS_NSI_ITEM_CD, ""]
    deduped: list[str] = []
    for c in candidates:
        if c not in deduped:
            deduped.append(c)
    return deduped


@st.cache_data(ttl=3600 * 6, show_spinner=False)
def _fetch_nsi_from_ecos(
    start_str: str,
    end_str: str,
    ecos_key: str,
    stat_cd: str = DEFAULT_ECOS_NSI_STAT_CD,
    item_cd: str = DEFAULT_ECOS_NSI_ITEM_CD,
    refresh_nonce: int = 0,
    base_df: pd.DataFrame | None = None,
) -> tuple[pd.DataFrame, str]:
    _ = refresh_nonce
    clean_key = (ecos_key or "").strip()
    raw_stat = (stat_cd or "").strip()

    s_dt = _parse_api_date(start_str) or (datetime.today() - timedelta(days=365 * 3))
    e_dt = _parse_api_date(end_str) or datetime.today()

    auto_codes = _discover_ecos_nsi_stat_codes(clean_key) if clean_key else []
    candidate_stats: list[str] = []
    if raw_stat and raw_stat.upper() != "AUTO":
        candidate_stats.append(raw_stat)
    for code in [*auto_codes, *FALLBACK_ECOS_NSI_CODES]:
        if code and code not in candidate_stats:
            candidate_stats.append(code)

    item_candidates = _build_item_candidates(item_cd)
    periods = ["D", "W", "M"]

    if clean_key:
        for st_code in candidate_stats:
            for item_cand in item_candidates:
                for per in periods:
                    raw_df = fetch_ecos_nsi_series(
                        api_key=clean_key,
                        stat_code=st_code,
                        period=per,
                        start_date=s_dt.strftime("%Y%m%d"),
                        end_date=e_dt.strftime("%Y%m%d"),
                        item_code1=item_cand,
                    )
                    if raw_df.empty:
                        continue
                    parsed = pd.DataFrame({
                        "Date": raw_df["TIME"].apply(_parse_api_date),
                        "NSI": pd.to_numeric(raw_df["DATA_VALUE"], errors="coerce"),
                    }).dropna(subset=["Date", "NSI"])
                    parsed = parsed.drop_duplicates("Date").set_index("Date").sort_index()
                    if len(parsed) >= 2:
                        latest_dt_str = parsed.index.max().strftime("%Y-%m-%d")
                        latest_val = float(parsed["NSI"].iloc[-1])
                        item_tag = f":{item_cand}" if item_cand else ":ALL"
                        return (
                            parsed,
                            f"정상({st_code}{item_tag}/{per}, {len(parsed)}건, 최신 {latest_dt_str}={latest_val:.2f})",
                        )

    if base_df is not None and not base_df.empty:
        idx = pd.to_datetime(base_df.index)
        ret = pd.to_numeric(base_df.get("KOSPI", pd.Series(index=idx, dtype=float)), errors="coerce").pct_change(5)
        rvol = pd.to_numeric(base_df.get("RVOL_20", pd.Series(index=idx, dtype=float)), errors="coerce")
        proxy = (
            100.0
            + (ret.fillna(0.0) * 180.0).clip(-18.0, 18.0)
            - ((rvol.fillna(18.0) - 18.0) * 0.65).clip(-12.0, 15.0)
        ).clip(65.0, 130.0)
        proxy_df = pd.DataFrame({"NSI": proxy.values}, index=idx).dropna()
        if not proxy_df.empty:
            return proxy_df, "ECOS 미응답→심리대용치(NSI)"

    return pd.DataFrame(columns=["NSI"]), "NSI 조회 불가"


@st.cache_data(ttl=3600 * 6, show_spinner=False)
def _fetch_stock_search_trend_from_datalab(
    start_dt: datetime,
    end_dt: datetime,
    client_id: str,
    client_secret: str,
    keyword: str = "주식",
    refresh_nonce: int = 0,
) -> tuple[pd.DataFrame, str]:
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
            "keywordGroups": [{"groupName": kw, "keywords": [kw]}],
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

    return (
        pd.DataFrame(records)
        .drop_duplicates("Date")
        .set_index("Date")
        .sort_index(),
        f"정상('{kw}', {len(records)}건)",
    )


def _build_kofia_url(endpoint_url: str, service_key: str, start_str: str, end_str: str, page_no: int = 1, num_rows: int = 1000) -> str:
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
            cols = ["종가"] + (["거래대금"] if "거래대금" in kosdaq.columns else [])
            kosdaq_sub = kosdaq[cols].copy()
            kosdaq_sub.columns = ["KOSDAQ"] + (["KOSDAQ_TV"] if len(cols) > 1 else [])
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
    if not HAS_YFINANCE:
        return pd.DataFrame()

    frames = []
    tickers = {"^KS11": ("KOSPI", "KOSPI_TV"), "^KQ11": ("KOSDAQ", "KOSDAQ_TV")}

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
    ecos_item_cd: str = DEFAULT_ECOS_NSI_ITEM_CD,
    naver_client_id: str = DEFAULT_NAVER_CLIENT_ID,
    naver_client_secret: str = DEFAULT_NAVER_CLIENT_SECRET,
    search_keyword: str = "주식",
    refresh_nonce: int = 0,
) -> tuple[pd.DataFrame, str]:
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

    for col in ["KOSPI", "KOSDAQ", "KOSPI_TV", "KOSDAQ_TV"]:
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

    df_nsi, nsi_status = _fetch_nsi_from_ecos(
        start_str,
        end_str,
        ecos_key,
        stat_cd=ecos_stat_cd,
        item_cd=ecos_item_cd,
        refresh_nonce=refresh_nonce,
        base_df=None,
    )
    if not df_nsi.empty:
        df["NSI"] = df_nsi["NSI"].reindex(df.index).ffill(limit=5)
        sources.append(f"뉴스심리({nsi_status})")
    else:
        df["NSI"] = np.nan
        sources.append(f"뉴스심리({nsi_status})")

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
        df["SEARCH_RATIO"] = df["SEARCH_RATIO"].ffill().bfill()
        sources.append(f"네이버 데이터랩({search_status})")
    else:
        df["SEARCH_RATIO"] = np.nan
        sources.append(f"네이버 데이터랩({search_status})")

    return df, " / ".join(sources) if sources else "기본"


def calculate_bottom_index(df: pd.DataFrame, window: int = 500, weights: dict = None) -> pd.DataFrame:
    if df.empty:
        return df

    active_weights = weights if weights is not None else DEFAULT_WEIGHTS
    res = df.copy()
    min_p = 3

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

    rolling_credit_min = res["CREDIT"].rolling(window, min_periods=min_p).min()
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
        w = active_weights.get(key, 0.0)
        valid_mask = res[col].notna()
        weighted_sum += res[col].fillna(0.0) * w
        valid_weight_sum += valid_mask.astype(float) * w

    res["BOTTOM_INDEX"] = np.where(valid_weight_sum > 0, weighted_sum / valid_weight_sum, np.nan)
    return res


def _trigger_refresh():
    st.cache_data.clear()
    st.session_state["market_refresh_nonce"] = st.session_state.get("market_refresh_nonce", 0) + 1
    st.rerun()


def _render_seven_criteria_summary(latest: pd.Series, search_kw: str, curr_score: float, buy_threshold: float):
    st.subheader("📑 현재 7개 기준 수치 및 저점 신호 해석")

    if curr_score >= buy_threshold:
        regime_text = f"**강력 매수(저점) 구간 ({curr_score:.1f}점 ≥ {buy_threshold}점):** 자금 이탈·심리 위축·밸류에이션 부담 완화가 겹쳐 중기 바닥 매수 유리 구간입니다."
    elif curr_score >= 60:
        regime_text = f"**관심/분할매수 구간 ({curr_score:.1f}점):** 일부 지표가 바닥권에 접근 중이므로 분할 접근이 적합한 구간입니다."
    elif curr_score <= 25:
        regime_text = f"**과열/경계 구간 ({curr_score:.1f}점 ≤ 25점):** 유동성·신용·검색 열기가 높아 단기 변동성 확대나 차익실현 압력에 유의해야 합니다."
    else:
        regime_text = f"**중립 구간 ({curr_score:.1f}점):** 공포와 과열이 혼재된 상태로, 개별 지표의 방향성 전환 여부를 함께 확인해야 합니다."

    st.info(regime_text)

    def _f(val, fmt, suffix=""):
        return f"{fmt.format(val)}{suffix}" if pd.notna(val) else "N/A"

    criteria_rows = [
        {
            "구분": "① 투자자예탁금",
            "현재 수치": _f(latest["DEPOSIT"] / 10000 if pd.notna(latest["DEPOSIT"]) else np.nan, "{:.2f}", "조원"),
            "저점 점수": _f(latest["SCORE_DEPOSIT"], "{:.1f}", "점"),
            "가중치": f"{DEFAULT_WEIGHTS['DEPOSIT']*100:.0f}%",
            "기여도": _f(latest["SCORE_DEPOSIT"] * DEFAULT_WEIGHTS["DEPOSIT"] if pd.notna(latest["SCORE_DEPOSIT"]) else np.nan, "{:.1f}", "점"),
            "저점 해석 의미": "증시 대기자금이 줄어들수록 관망·이탈 심리가 깊음을 뜻하며, 예탁금 축소 후 반등 초입이 저점 신호가 됩니다.",
        },
        {
            "구분": "② 거래대금(20일 평균)",
            "현재 수치": _f(latest["TV_MA20"] / 1e12 if pd.notna(latest["TV_MA20"]) else np.nan, "{:.2f}", "조원"),
            "저점 점수": _f(latest["SCORE_TV"], "{:.1f}", "점"),
            "가중치": f"{DEFAULT_WEIGHTS['TV_MA20']*100:.0f}%",
            "기여도": _f(latest["SCORE_TV"] * DEFAULT_WEIGHTS["TV_MA20"] if pd.notna(latest["SCORE_TV"]) else np.nan, "{:.1f}", "점"),
            "저점 해석 의미": "거래대금이 말라갈수록 매도·매수 에너지가 소진된 소외 구간이며, 바닥 다지기 국면에서 점수가 높게 나옵니다.",
        },
        {
            "구분": "③ 신용융자 잔고",
            "현재 수치": _f(latest["CREDIT"] / 10000 if pd.notna(latest["CREDIT"]) else np.nan, "{:.2f}", "조원"),
            "저점 점수": _f(latest["SCORE_CREDIT"], "{:.1f}", "점"),
            "가중치": f"{DEFAULT_WEIGHTS['CREDIT']*100:.0f}%",
            "기여도": _f(latest["SCORE_CREDIT"] * DEFAULT_WEIGHTS["CREDIT"] if pd.notna(latest["SCORE_CREDIT"]) else np.nan, "{:.1f}", "점"),
            "저점 해석 의미": "레버리지 잔고가 줄어들수록 반대매매 압력이 약화됩니다. 저점 대비 +15% 이상 급증 시 과열 주의 신호입니다.",
        },
        {
            "구분": "④ 변동성(연환산 20일)",
            "현재 수치": _f(latest["RVOL_20"], "{:.1f}", "%"),
            "저점 점수": _f(latest["SCORE_VOL"], "{:.1f}", "점"),
            "가중치": f"{DEFAULT_WEIGHTS['RVOL_20']*100:.0f}%",
            "기여도": _f(latest["SCORE_VOL"] * DEFAULT_WEIGHTS["RVOL_20"] if pd.notna(latest["SCORE_VOL"]) else np.nan, "{:.1f}", "점"),
            "저점 해석 의미": "변동성이 높을수록 투매·공포 심리가 표출된 구간으로, 극단적 변동성 확대는 바닥 형성 과정과 맞물리는 경우가 많습니다.",
        },
        {
            "구분": "⑤ 뉴스심리지수(NSI)",
            "현재 수치": _f(latest["NSI"], "{:.2f}", "pt"),
            "저점 점수": _f(latest["SCORE_NSI"], "{:.1f}", "점"),
            "가중치": f"{DEFAULT_WEIGHTS['NSI']*100:.0f}%",
            "기여도": _f(latest["SCORE_NSI"] * DEFAULT_WEIGHTS["NSI"] if pd.notna(latest["SCORE_NSI"]) else np.nan, "{:.1f}", "점"),
            "저점 해석 의미": "경제 뉴스의 긍·부정 심리를 반영하며, 부정적 뉴스가 우세해 심리가 가라앉을수록 역발상 저점 점수가 높아집니다.",
        },
        {
            "구분": f"⑥ '{search_kw}' 검색량",
            "현재 수치": _f(latest["SEARCH_RATIO"], "{:.1f}", "지수"),
            "저점 점수": _f(latest["SCORE_SEARCH"], "{:.1f}", "점"),
            "가중치": f"{DEFAULT_WEIGHTS['SEARCH_RATIO']*100:.0f}%",
            "기여도": _f(latest["SCORE_SEARCH"] * DEFAULT_WEIGHTS["SEARCH_RATIO"] if pd.notna(latest["SCORE_SEARCH"]) else np.nan, "{:.1f}", "점"),
            "저점 해석 의미": "네이버 검색 상대 지수(0~100)가 낮을수록 대중의 시장 관심이 식은 상태이며, 과열기에는 검색량이 급등해 점수가 낮아집니다.",
        },
        {
            "구분": "⑩ 코스피 PBR",
            "현재 수치": _f(latest["PBR"], "{:.2f}", "배"),
            "저점 점수": _f(latest["SCORE_PBR"], "{:.1f}", "점"),
            "가중치": f"{DEFAULT_WEIGHTS['PBR']*100:.0f}%",
            "기여도": _f(latest["SCORE_PBR"] * DEFAULT_WEIGHTS["PBR"] if pd.notna(latest["SCORE_PBR"]) else np.nan, "{:.1f}", "점"),
            "저점 해석 의미": "장부가치 대비 주가 수준을 나타내며, 낮을수록 자산가치 대비 저평가 영역에 가까워 하방 경직성이 높아집니다.",
        },
    ]

    st.dataframe(pd.DataFrame(criteria_rows), use_container_width=True, hide_index=True)

    with st.expander("💡 7개 기준의 종합 읽기 가이드", expanded=False):
        st.markdown(
            """
* **점수 방향성:** 모든 개별 점수는 **0~100점**으로 환산되며, **점수가 높을수록(70~80점 이상) '위축·공포·저평가 → 저점 근접' 신호**를 의미합니다.
* **신호 신뢰도 높이는 법:** 한두 개 지표만 높기보다 **자금·신용(예탁금·신용·거래대금)**과 **심리·밸류에이션(뉴스심리·검색량·변동성·PBR)**이 함께 저점 쪽으로 기울 때 신호 강도가 커집니다.
* **주의할 점:** 하락 추세 초입에는 변동성 점수와 PBR 점수가 먼저 올라갈 수 있으므로, 신용잔고 감소 전환과 거래대금 둔화가 동반되는지 함께 확인하는 것이 좋습니다.
            """
        )


def _detect_recent_ma_breakouts(
    price_full: pd.Series,
    ma_full: pd.Series,
    vol_full: pd.Series,
    plot_index: pd.Index,
    vol_avg_window: int = 20,
    vol_mult_min: float = 2.0,
) -> list[dict]:
    """
    13_rs.py 스타일 최근 돌파 탐지:
    직전 봉 종가가 이평선 아래(<)였다가 현재 봉 종가가 이평선 위로(>=) 상향 돌파하며,
    직전 N일(기본 20일) 평균 거래량/거래대금 대비 배수를 산출(기본 2.0배 이상 강조).
    """
    valid = price_full.notna() & ma_full.notna()
    if valid.sum() < 2:
        return []

    p = price_full[valid]
    m = ma_full[valid]
    v = vol_full.reindex(p.index)
    v_avg20 = v.shift(1).rolling(vol_avg_window, min_periods=5).mean()

    prev_p, prev_m = p.shift(1), m.shift(1)
    cross_mask = (prev_p < prev_m) & (p >= m)
    hit_dates = [dt for dt in p.index[cross_mask] if dt in plot_index]

    events: list[dict] = []
    for dt in hit_dates:
        vol_ratio = np.nan
        if pd.notna(v.loc[dt]) and pd.notna(v_avg20.loc[dt]) and v_avg20.loc[dt] > 0:
            vol_ratio = float(v.loc[dt] / v_avg20.loc[dt])
        events.append({
            "date": dt,
            "price": float(p.loc[dt]),
            "ma": float(m.loc[dt]),
            "vol_ratio": vol_ratio,
            "strong_vol": bool(pd.notna(vol_ratio) and vol_ratio >= vol_mult_min),
        })
    return events


def _render_bottom_vs_index_tab(full_df: pd.DataFrame, plot_df: pd.DataFrame, default_market: str, buy_threshold: float):
    c_left, c_right, c_info = st.columns([2, 2, 3])
    with c_left:
        target_idx = st.selectbox("비교 기준 지수", ["KOSPI", "KOSDAQ"], index=0 if default_market == "KOSPI" else 1, key="tab0_idx_select")
    with c_right:
        sell_threshold = st.slider("과열/매도 경계선 (점 이하)", min_value=10, max_value=45, value=25, step=1, key="tab0_sell_threshold")
    with c_info:
        curr_val = float(plot_df["BOTTOM_INDEX"].iloc[-1])
        if curr_val >= buy_threshold:
            guide = f"🟢 **매수 우위 구간 ({curr_val:.1f}점 ≥ {buy_threshold}점):** 바닥/공포 신호 누적 구간"
        elif curr_val <= sell_threshold:
            guide = f"🔴 **매도/차익실현 경계 ({curr_val:.1f}점 ≤ {sell_threshold}점):** 유동성·심리 과열 주의"
        else:
            guide = f"⚪ **관망/추세 추종 구간 ({curr_val:.1f}점):** {sell_threshold}점~{buy_threshold}점 사이 중립 영역"
        st.markdown("<div style='padding-top: 28px;'>" + guide + "</div>", unsafe_allow_html=True)

    if target_idx not in full_df.columns or full_df[target_idx].isna().all():
        target_idx = "KOSPI"

    idx_full = pd.to_numeric(full_df[target_idx], errors="coerce")
    ma50_full = idx_full.rolling(50, min_periods=20).mean()
    ma200_full = idx_full.rolling(200, min_periods=60).mean()

    idx_plot = idx_full.reindex(plot_df.index)
    ma50_plot = ma50_full.reindex(plot_df.index)
    ma200_plot = ma200_full.reindex(plot_df.index)
    bottom_plot = pd.to_numeric(plot_df["BOTTOM_INDEX"], errors="coerce")

    vol_col = "KOSPI_TV" if target_idx == "KOSPI" else "KOSDAQ_TV"
    vol_full = pd.to_numeric(full_df[vol_col], errors="coerce") if vol_col in full_df.columns else pd.Series(np.nan, index=full_df.index)
    if vol_full.isna().all() and "KOSPI_TV" in full_df.columns:
        vol_full = pd.to_numeric(full_df["KOSPI_TV"], errors="coerce")
        vol_label = "거래대금 (조원, KOSPI)"
    else:
        vol_label = f"거래대금 (조원, {target_idx})"
    vol_plot = vol_full.reindex(plot_df.index)

    # 최근 돌파 탐지 (50일선 / 200일선 상향 돌파 + 직전 20일 평균 대비 거래량/거래대금 배수)
    breakouts_50 = _detect_recent_ma_breakouts(idx_full, ma50_full, vol_full, plot_df.index, vol_avg_window=20, vol_mult_min=2.0)
    breakouts_200 = _detect_recent_ma_breakouts(idx_full, ma200_full, vol_full, plot_df.index, vol_avg_window=20, vol_mult_min=2.0)

    latest_50 = breakouts_50[-1] if breakouts_50 else None
    latest_200 = breakouts_200[-1] if breakouts_200 else None

    # 상단 돌파 배지 요약
    b1, b2 = st.columns(2)
    with b1:
        if latest_50:
            r50 = f"{latest_50['vol_ratio']:.2f}배" if pd.notna(latest_50["vol_ratio"]) else "N/A"
            tag50 = "🔥 2.0배↑ 거래급증 돌파" if latest_50["strong_vol"] else "▲ 상향 돌파"
            st.info(
                f"**{tag50} · {target_idx} 50일선** — 돌파 일자: `{latest_50['date'].strftime('%Y-%m-%d')}` | "
                f"지수 `{latest_50['price']:,.2f}pt` | 직전 20일 평균 대비 거래량/대금 `{r50}`"
            )
        else:
            st.caption(f"조회 기간 내 {target_idx} 50일선 상향 돌파 이력이 없습니다.")
    with b2:
        if latest_200:
            r200 = f"{latest_200['vol_ratio']:.2f}배" if pd.notna(latest_200["vol_ratio"]) else "N/A"
            tag200 = "🔥 2.0배↑ 거래급증 돌파" if latest_200["strong_vol"] else "▲ 상향 돌파"
            st.info(
                f"**{tag200} · {target_idx} 200일선** — 돌파 일자: `{latest_200['date'].strftime('%Y-%m-%d')}` | "
                f"지수 `{latest_200['price']:,.2f}pt` | 직전 20일 평균 대비 거래량/대금 `{r200}`"
            )
        else:
            st.caption(f"조회 기간 내 {target_idx} 200일선 상향 돌파 이력이 없습니다.")

    fig_cmp = make_subplots(
        rows=2,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.08,
        row_heights=[0.72, 0.28],
        specs=[[{"secondary_y": True}], [{"secondary_y": False}]],
        subplot_titles=(
            f"{target_idx} 지수(기본축, 50·200일선 실선) vs 통합저점 지수(보조축·역축)",
            vol_label,
        ),
    )

    # 기본축(row=1, secondary_y=False): 지수 및 50일·200일 이동평균선(실선)
    fig_cmp.add_trace(
        go.Scatter(
            x=plot_df.index,
            y=idx_plot,
            name=f"{target_idx} 지수",
            line=dict(color="#38bdf8", width=2.2, dash="solid"),
        ),
        row=1,
        col=1,
        secondary_y=False,
    )
    fig_cmp.add_trace(
        go.Scatter(
            x=plot_df.index,
            y=ma50_plot,
            name=f"{target_idx} 50일선",
            line=dict(color="#facc15", width=1.6, dash="solid"),
        ),
        row=1,
        col=1,
        secondary_y=False,
    )
    fig_cmp.add_trace(
        go.Scatter(
            x=plot_df.index,
            y=ma200_plot,
            name=f"{target_idx} 200일선",
            line=dict(color="#c084fc", width=1.7, dash="solid"),
        ),
        row=1,
        col=1,
        secondary_y=False,
    )

    # 최근 돌파 삼각형 마커(▲) 및 수직 점선 가이드
    if breakouts_50:
        fig_cmp.add_trace(
            go.Scatter(
                x=[ev["date"] for ev in breakouts_50],
                y=[ev["price"] for ev in breakouts_50],
                mode="markers",
                name="50일선 상향돌파 (▲)",
                marker=dict(color="#facc15", size=9, symbol="triangle-up", line=dict(color="#111827", width=1)),
                text=[
                    f"50일선 돌파 ({ev['date'].strftime('%Y-%m-%d')}) | 거래배수: {ev['vol_ratio']:.2f}배"
                    if pd.notna(ev["vol_ratio"])
                    else f"50일선 돌파 ({ev['date'].strftime('%Y-%m-%d')})"
                    for ev in breakouts_50
                ],
                hoverinfo="text+y",
            ),
            row=1,
            col=1,
            secondary_y=False,
        )
        for ev in breakouts_50[-3:]:
            fig_cmp.add_vline(x=ev["date"], line_dash="dot", line_color="rgba(250, 204, 21, 0.45)", line_width=1)

    if breakouts_200:
        fig_cmp.add_trace(
            go.Scatter(
                x=[ev["date"] for ev in breakouts_200],
                y=[ev["price"] for ev in breakouts_200],
                mode="markers",
                name="200일선 상향돌파 (▲)",
                marker=dict(color="#22c55e", size=11, symbol="triangle-up", line=dict(color="#111827", width=1)),
                text=[
                    f"200일선 돌파 ({ev['date'].strftime('%Y-%m-%d')}) | 거래배수: {ev['vol_ratio']:.2f}배"
                    if pd.notna(ev["vol_ratio"])
                    else f"200일선 돌파 ({ev['date'].strftime('%Y-%m-%d')})"
                    for ev in breakouts_200
                ],
                hoverinfo="text+y",
            ),
            row=1,
            col=1,
            secondary_y=False,
        )
        for ev in breakouts_200[-3:]:
            fig_cmp.add_vline(x=ev["date"], line_dash="dot", line_color="rgba(34, 197, 94, 0.55)", line_width=1.2)

    # 보조축(row=1, secondary_y=True): 통합저점 지수 (역축: 0~100점 반전)
    fig_cmp.add_trace(
        go.Scatter(
            x=plot_df.index,
            y=bottom_plot,
            name="통합저점 지수 (보조축·역축)",
            line=dict(color="#f97316", width=1.9, dash="solid"),
        ),
        row=1,
        col=1,
        secondary_y=True,
    )

    # 하단 패널(row=2): 거래대금/거래량
    if vol_plot.notna().any():
        vol_tril = vol_plot / 1e12
        bar_colors = np.where(idx_plot.diff().fillna(0) >= 0, "rgba(239, 68, 68, 0.65)", "rgba(59, 130, 246, 0.65)")
        fig_cmp.add_trace(
            go.Bar(
                x=plot_df.index,
                y=vol_tril,
                name="거래대금 (조원)",
                marker=dict(color=bar_colors),
            ),
            row=2,
            col=1,
        )

    fig_cmp.update_layout(
        height=680,
        template="plotly_dark",
        hovermode="x unified",
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
        margin=dict(l=20, r=20, t=55, b=20),
    )
    fig_cmp.update_yaxes(title_text=f"{target_idx} 지수 (pt)", row=1, col=1, secondary_y=False)
    fig_cmp.update_yaxes(
        title_text="통합저점 지수 (역축, 0~100점)",
        range=[105, 0],
        autorange="reversed",
        row=1,
        col=1,
        secondary_y=True,
        showgrid=False,
    )
    fig_cmp.update_yaxes(title_text="거래대금 (조원)", row=2, col=1)
    st.plotly_chart(fig_cmp, use_container_width=True)

    # 최근 돌파 이력 표 (최신순)
    st.markdown("#### 🔎 최근 이평선 상향 돌파 이력 (20일 평균 대비 거래량/대금 배수)")
    combined_rows = []
    for ma_name, ev_list in [(f"{target_idx} 50일선", breakouts_50), (f"{target_idx} 200일선", breakouts_200)]:
        for ev in ev_list:
            dt = ev["date"]
            bot_v = bottom_plot.loc[dt] if dt in bottom_plot.index else np.nan
            combined_rows.append({
                "돌파 일자": dt.strftime("%Y-%m-%d"),
                "기준선": ma_name,
                "돌파 지수": f"{ev['price']:,.2f} pt",
                "이평선 값": f"{ev['ma']:,.2f} pt",
                "20일 평균 대비": f"{ev['vol_ratio']:.2f}배" if pd.notna(ev["vol_ratio"]) else "N/A",
                "강도": "🔥 2.0배↑ 급증" if ev["strong_vol"] else "▲ 일반 돌파",
                "당시 통합저점지수": f"{bot_v:.1f} 점" if pd.notna(bot_v) else "-",
            })

    if combined_rows:
        combined_rows.sort(key=lambda r: r["돌파 일자"], reverse=True)
        st.dataframe(pd.DataFrame(combined_rows[:12]), use_container_width=True, hide_index=True)
    else:
        st.caption("선택한 조회 기간 내 50일선·200일선 상향 돌파가 발생하지 않았습니다.")


def render():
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
        "고객예탁금, 신용융자 잔고, 거래대금, 변동성, PBR, 뉴스심리지수(ECOS), "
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

        k1, k2, k3, k4 = st.columns(4)
        with k1:
            api_key_input = st.text_input("공공데이터포털 서비스 키 (금투협)", value=default_kofia_key, type="password")
        with k2:
            ecos_key_input = st.text_input("한국은행 ECOS 인증키", value=default_ecos_key, type="password")
        with k3:
            ecos_stat_input = st.text_input("ECOS 뉴스심리지수 통계표 코드 (AUTO=자동탐색)", value=DEFAULT_ECOS_NSI_STAT_CD)
        with k4:
            ecos_item_input = st.text_input("ECOS 항목코드", value=DEFAULT_ECOS_NSI_ITEM_CD)

        n1, n2, n3 = st.columns(3)
        with n1:
            naver_id_input = st.text_input("네이버 데이터랩 Client ID", value=default_naver_id, type="password")
        with n2:
            naver_secret_input = st.text_input("네이버 데이터랩 Client Secret", value=default_naver_secret, type="password")
        with n3:
            search_kw_input = st.text_input("데이터랩 검색어 주제어", value="주식")

        if st.button("🔄 설정 적용 및 데이터 새로고침", key="panel_refresh_btn"):
            _trigger_refresh()

    active_api_key = _get_data_go_kr_key(api_key_input)
    active_ecos_key = _get_ecos_api_key(ecos_key_input)
    active_ecos_stat = (ecos_stat_input or DEFAULT_ECOS_NSI_STAT_CD).strip() or DEFAULT_ECOS_NSI_STAT_CD
    active_ecos_item = (ecos_item_input or "").strip()
    active_naver_id, active_naver_secret = _get_naver_datalab_credentials(naver_id_input, naver_secret_input)
    active_search_kw = (search_kw_input or "주식").strip() or "주식"
    refresh_nonce = st.session_state["market_refresh_nonce"]

    with st.spinner("시장 지수, 자금 동향, 뉴스심리지수 및 네이버 데이터랩 검색량을 불러오는 중입니다..."):
        raw_df, data_source = fetch_market_bottom_data(
            years=5,
            api_key=active_api_key,
            ecos_key=active_ecos_key,
            ecos_stat_cd=active_ecos_stat,
            ecos_item_cd=active_ecos_item,
            naver_client_id=active_naver_id,
            naver_client_secret=active_naver_secret,
            search_keyword=active_search_kw,
            refresh_nonce=refresh_nonce,
        )
        full_df = calculate_bottom_index(raw_df, window=norm_window, weights=DEFAULT_WEIGHTS)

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

    latest_nsi_val = latest["NSI"] if "NSI" in latest.index and pd.notna(latest["NSI"]) else np.nan
    if pd.isna(latest_nsi_val) and "NSI" in full_df.columns and full_df["NSI"].notna().any():
        latest_nsi_val = float(full_df["NSI"].dropna().iloc[-1])

    nsi_score_display = _fmt_metric(latest["SCORE_NSI"], "{:.0f}", "점")
    if nsi_score_display == "N/A" and pd.notna(latest_nsi_val):
        nsi_score_display = f"{latest_nsi_val:.1f}pt"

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
    m6.metric("⑤ 뉴스심리 점수", nsi_score_display, _fmt_metric(latest_nsi_val, "{:.2f}", "pt"), delta_color="off")
    m7.metric(f"⑥ {active_search_kw}검색 점수", _fmt_metric(latest["SCORE_SEARCH"], "{:.0f}", "점"), _fmt_metric(latest["SEARCH_RATIO"], "{:.1f}", "지수"), delta_color="off")
    m8.metric("⑩ PBR 점수", _fmt_metric(latest["SCORE_PBR"], "{:.0f}", "점"), _fmt_metric(latest["PBR"], "{:.2f}", "배"), delta_color="off")

    _render_seven_criteria_summary(latest, active_search_kw, curr_score, buy_threshold)

    fig = make_subplots(
        rows=2, cols=1, shared_xaxes=True, vertical_spacing=0.06, row_heights=[0.58, 0.42],
        subplot_titles=(f"{target_market} 지수 추이 및 저점 신호 발생 시점", "한국 증시 저점 신호 지수 (0~100점, 높을수록 공포/바닥 근접)"),
    )
    fig.add_trace(go.Scatter(x=plot_df.index, y=plot_df[target_market], name=target_market, line=dict(color="#38bdf8", width=2)), row=1, col=1)
    fig.add_trace(go.Scatter(x=plot_df.index, y=plot_df["BOTTOM_INDEX"], name="저점 신호 지수", line=dict(color="#f59e0b", width=1.8), fill="tozeroy", fillcolor="rgba(245, 158, 11, 0.15)"), row=2, col=1)
    fig.add_hline(y=buy_threshold, line_dash="dash", line_color="#ef4444", annotation_text=f"저점 매수선 ({buy_threshold}점)", row=2, col=1)
    fig.add_hline(y=25, line_dash="dot", line_color="#22c55e", annotation_text="과열 경계선 (25점)", row=2, col=1)

    buy_signals = plot_df[plot_df["BOTTOM_INDEX"] >= buy_threshold]
    if not buy_signals.empty:
        fig.add_trace(go.Scatter(x=buy_signals.index, y=buy_signals[target_market], mode="markers", name=f"저점 신호 ({buy_threshold}점↑)", marker=dict(color="#ef4444", size=6, symbol="circle")), row=1, col=1)

    fig.update_layout(height=680, template="plotly_dark", hovermode="x unified", legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1), margin=dict(l=20, r=20, t=50, b=20))
    fig.update_yaxes(title_text="지수 (pt)", row=1, col=1)
    fig.update_yaxes(title_text="저점 점수 (0~100)", range=[0, 105], row=2, col=1)
    st.plotly_chart(fig, use_container_width=True)

    tab_cmp, tab1, tab2, tab3 = st.tabs([
        "🎯 저점지수 vs 지수(매수·매도)",
        "💰 신용잔고·예탁금 vs 지수",
        "📈 개별 신호 점수 추이",
        "📋 최근 일별 데이터 테이블",
    ])

    with tab_cmp:
        _render_bottom_vs_index_tab(full_df, plot_df, target_market, buy_threshold)

    with tab1:
        fig_money = make_subplots(specs=[[{"secondary_y": True}]])
        if plot_df["CREDIT"].notna().any():
            fig_money.add_trace(go.Scatter(x=plot_df.index, y=plot_df["CREDIT"] / 10000, name="신용융자 잔고 (조원)", line=dict(color="#60a5fa", width=2)), secondary_y=False)
        if plot_df["DEPOSIT"].notna().any():
            fig_money.add_trace(go.Scatter(x=plot_df.index, y=plot_df["DEPOSIT"] / 10000, name="투자자예탁금 (조원)", line=dict(color="#34d399", width=1.8, dash="dot")), secondary_y=False)
        fig_money.add_trace(go.Scatter(x=plot_df.index, y=plot_df[target_market], name=target_market, line=dict(color="#f87171", width=1.8)), secondary_y=True)
        fig_money.update_layout(height=420, template="plotly_dark", hovermode="x unified", legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1), margin=dict(l=20, r=20, t=30, b=20))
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
        fig_sub.update_layout(height=400, template="plotly_dark", hovermode="x unified", yaxis=dict(title="점수 (0~100)", range=[0, 105]), margin=dict(l=20, r=20, t=30, b=20))
        st.plotly_chart(fig_sub, use_container_width=True)

    with tab3:
        display_cols = [c for c in ["KOSPI", "KOSDAQ", "BOTTOM_INDEX", "DEPOSIT", "CREDIT", "RECEIVABLE", "CREDIT_FROM_MIN_PCT", "NSI", "SEARCH_RATIO", "PBR", "RVOL_20"] if c in plot_df.columns and plot_df[c].notna().any()]
        display_df = plot_df[display_cols].sort_index(ascending=False).head(30).copy()
        rename_map = {
            "KOSPI": "코스피", "KOSDAQ": "코스닥", "BOTTOM_INDEX": "저점지수(점)",
            "DEPOSIT": "투자자예탁금(억)", "CREDIT": "신용융자전체(억)", "RECEIVABLE": "위탁매매미수금(억)",
            "CREDIT_FROM_MIN_PCT": "신용바닥대비(%)", "NSI": "뉴스심리지수",
            "SEARCH_RATIO": f"{active_search_kw}검색지수", "PBR": "코스피PBR", "RVOL_20": "변동성(%)",
        }
        display_df = display_df.rename(columns=rename_map)
        fmt_dict = {
            "코스피": "{:,.2f}", "코스닥": "{:,.2f}", "저점지수(점)": "{:.1f}",
            "투자자예탁금(억)": "{:,.0f}", "신용융자전체(억)": "{:,.0f}", "위탁매매미수금(억)": "{:,.0f}",
            "신용바닥대비(%)": "{:+.1f}%", "뉴스심리지수": "{:.2f}",
            f"{active_search_kw}검색지수": "{:.2f}", "코스피PBR": "{:.2f}", "변동성(%)": "{:.1f}",
        }
        active_fmt = {k: v for k, v in fmt_dict.items() if k in display_df.columns}
        st.dataframe(display_df.style.format(active_fmt, na_rep="-"), use_container_width=True)


if __name__ == "__main__":
    st.set_page_config(page_title=MENU_NAME, layout="wide")
    render()
