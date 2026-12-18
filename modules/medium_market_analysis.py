# modules/medium_market_analysis.py
from datetime import datetime, timedelta
import os
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import requests
import streamlit as st
import yfinance as yf

MENU_NAME = "시장분석(중장기)"
KST = ZoneInfo("Asia/Seoul")

# ECOS Open API 기본 주소 (상세주소: https://ecos.bok.or.kr/api/)
ECOS_BASE_URL = "https://ecos.bok.or.kr/api"
ECOS_SERVICE_SEARCH = "StatisticSearch"
ECOS_SERVICE_ITEM_LIST = "StatisticItemList"
ECOS_PAGE_SIZE = 100

# M2(광의통화) 상품별 구성내역 - 1.1.3.1. M2 상품별 구성내역 (신지표)
ECOS_M2_CANDIDATES = [
    ("161Y006", "M", "BBHA00", None, "M2 상품별 구성내역(평잔, 원계열)"),
    ("161Y005", "M", None, None, "M2 상품별 구성내역(평잔, 계절조정계열)"),
    ("161Y008", "M", None, None, "M2 상품별 구성내역(말잔, 원계열)"),
    ("161Y007", "M", None, None, "M2 상품별 구성내역(말잔, 계절조정계열)"),
]

# GDP: 2.1.2.1.3. 경제활동별 GDP 및 GNI(원계열, 명목, 분기 및 연간)
ECOS_GDP_STAT_CODE = "200Y105"

M2_SERIES_PRESETS = {
    "자동 (161Y006 / BBHA00 우선)": None,
    "161Y006 / BBHA00 (평잔, 원계열)": ECOS_M2_CANDIDATES[0],
    "161Y005 (평잔, 계절조정계열)": ECOS_M2_CANDIDATES[1],
    "161Y008 (말잔, 원계열)": ECOS_M2_CANDIDATES[2],
    "161Y007 (말잔, 계절조정계열)": ECOS_M2_CANDIDATES[3],
}

EXCLUDED_SUBITEM_KEYWORDS = (
    "현금통화",
    "요구불예금",
    "수시입출식",
    "MMF",
    "정기예적금",
    "양도성예금증서",
    "매출어음",
    "CMA",
    "금전신탁",
    "발행어음",
    "증권저축",
    "외화예수금",
    "금융채",
    "환매조건부채권매도",
    "[참고]",
)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
}


def _get_ecos_api_key() -> tuple[str, str]:
    """Secrets(`st.secrets["ECOS_API_KEY"]`) 또는 환경변수에서 한국은행 API 키 조회"""
    try:
        if "ECOS_API_KEY" in st.secrets:
            raw = st.secrets["ECOS_API_KEY"]
            if raw is not None and str(raw).strip():
                return str(raw).strip(), "Secrets (`ECOS_API_KEY`)"
    except Exception:
        pass

    env_key = os.environ.get("ECOS_API_KEY", "").strip()
    if env_key:
        return env_key, "환경변수 (`ECOS_API_KEY`)"

    return "", "미등록"


def _build_ecos_search_url(
    api_key: str,
    start_row: int,
    end_row: int,
    stat_code: str,
    cycle: str,
    start_period: str,
    end_period: str,
    item_path: str | None = None,
) -> str:
    url = (
        f"{ECOS_BASE_URL}/{ECOS_SERVICE_SEARCH}/{api_key}/json/kr/"
        f"{start_row}/{end_row}/{stat_code}/{cycle}/{start_period}/{end_period}"
    )
    if item_path:
        url += f"/{item_path.strip('/')}"
    return url


def _parse_ecos_rows_to_series(rows: list[dict], name: str = "M2_조원") -> pd.Series:
    """ECOS 월별 rows -> 월말 DatetimeIndex Series (단위: 조원)"""
    if not rows:
        return pd.Series(dtype=float)

    df = pd.DataFrame(rows)
    if "TIME" not in df.columns or "DATA_VALUE" not in df.columns:
        return pd.Series(dtype=float)

    t_series = df["TIME"].astype(str).str.strip()
    valid_mask = t_series.str.len() == 6
    df = df.loc[valid_mask].copy()
    if df.empty:
        return pd.Series(dtype=float)

    t_series = t_series.loc[valid_mask]
    dates = pd.to_datetime(
        t_series.str[:4] + "-" + t_series.str[4:6] + "-01",
        format="%Y-%m-%d",
        errors="coerce",
    ) + pd.offsets.MonthEnd(0)

    vals = (
        pd.to_numeric(
            df["DATA_VALUE"].astype(str).str.replace(",", "", regex=False).str.strip(),
            errors="coerce",
        )
        / 1000.0  # 십억원 -> 조원
    )

    s = pd.Series(vals.values, index=pd.DatetimeIndex(dates), name=name).dropna()
    s = s[~s.index.duplicated(keep="last")].sort_index()
    return s


def _parse_ecos_gdp_rows_to_series(rows: list[dict], cycle: str) -> pd.Series:
    """
    ECOS GDP rows -> 월말 기준 연율화(TTM) Series (단위: 조원)
    - 분기(Q): 최근 4개 분기 합산 (TTM 명목 GDP)
    - 연간(A): 해당 연도 연간 명목 GDP를 연말 기준으로 배치
    """
    if not rows:
        return pd.Series(dtype=float)

    df = pd.DataFrame(rows)
    if "TIME" not in df.columns or "DATA_VALUE" not in df.columns:
        return pd.Series(dtype=float)

    t_series = df["TIME"].astype(str).str.strip()
    vals = (
        pd.to_numeric(
            df["DATA_VALUE"].astype(str).str.replace(",", "", regex=False).str.strip(),
            errors="coerce",
        )
        / 1000.0  # 십억원 -> 조원
    )

    dates = []
    clean_vals = []
    for t_str, v in zip(t_series, vals):
        if pd.isna(v):
            continue
        if cycle == "Q" and len(t_str) == 6 and "Q" in t_str.upper():
            yr = t_str[:4]
            q_num = t_str[-1]
            q_end_month = {"1": "03", "2": "06", "3": "09", "4": "12"}.get(q_num)
            if not q_end_month:
                continue
            dt = pd.to_datetime(f"{yr}-{q_end_month}-01") + pd.offsets.MonthEnd(0)
            dates.append(dt)
            clean_vals.append(float(v))
        elif cycle == "A" and len(t_str) == 4 and t_str.isdigit():
            dt = pd.to_datetime(f"{t_str}-12-31")
            dates.append(dt)
            clean_vals.append(float(v))

    if not dates:
        return pd.Series(dtype=float)

    s = pd.Series(clean_vals, index=pd.DatetimeIndex(dates), name="GDP_조원")
    s = s[~s.index.duplicated(keep="last")].sort_index()
    if cycle == "Q":
        s = s.rolling(window=4, min_periods=4).sum().dropna()
    return s


# ==============================================================================
# 1. ECOS 공통 조회 & M2 / GDP 월별 시계열 수집 (단위: 조원)
# ==============================================================================
@st.cache_data(ttl=86400, show_spinner=False)
def _fetch_ecos_item_list(api_key: str, stat_code: str) -> tuple[list[dict], str]:
    url = f"{ECOS_BASE_URL}/{ECOS_SERVICE_ITEM_LIST}/{api_key}/json/kr/1/200/{stat_code}"
    try:
        resp = requests.get(url, headers=HEADERS, timeout=20)
        resp.raise_for_status()
        data = resp.json()
        if "RESULT" in data:
            result = data["RESULT"]
            return [], f"{result.get('CODE')}: {result.get('MESSAGE')}"
        rows = data.get("StatisticItemList", {}).get("row", []) or []
        return rows, f"항목목록 {len(rows)}개 확인"
    except Exception as exc:
        return [], f"항목목록 조회 오류: {exc}"


def _fetch_ecos_paged_rows(
    api_key: str,
    stat_code: str,
    cycle: str,
    start_period: str,
    end_period: str,
    item_path: str | None = None,
) -> tuple[list[dict], str]:
    first_url = _build_ecos_search_url(
        api_key, 1, ECOS_PAGE_SIZE, stat_code, cycle, start_period, end_period, item_path
    )
    resp = requests.get(first_url, headers=HEADERS, timeout=25)
    resp.raise_for_status()
    data = resp.json()

    if "RESULT" in data:
        result = data["RESULT"]
        return [], f"{result.get('CODE', '')}: {result.get('MESSAGE', '')}"

    stat_obj = data.get(ECOS_SERVICE_SEARCH)
    if not stat_obj:
        return [], f"예상하지 못한 응답: {str(data)[:180]}"

    rows = list(stat_obj.get("row", []) or [])
    total_count = int(stat_obj.get("list_total_count", len(rows)) or 0)
    if total_count <= 0:
        return [], "INFO-200: 해당하는 데이터가 없습니다."

    for first in range(ECOS_PAGE_SIZE + 1, total_count + 1, ECOS_PAGE_SIZE):
        last = min(first + ECOS_PAGE_SIZE - 1, total_count)
        page_url = _build_ecos_search_url(
            api_key, first, last, stat_code, cycle, start_period, end_period, item_path
        )
        page_resp = requests.get(page_url, headers=HEADERS, timeout=25)
        page_resp.raise_for_status()
        page_data = page_resp.json()
        if "RESULT" in page_data:
            result = page_data["RESULT"]
            return rows, f"페이지 조회 중 {result.get('CODE')}: {result.get('MESSAGE')}"
        page_rows = page_data.get(ECOS_SERVICE_SEARCH, {}).get("row", []) or []
        if not page_rows:
            break
        rows.extend(page_rows)

    return rows, f"OK ({total_count}건 중 {len(rows)}행 수집)"


def _is_m2_total_item(code: str, name: str) -> bool:
    code_u = code.strip().upper()
    name_s = name.strip()
    if not code_u:
        return False
    if any(kw.lower() in name_s.lower() for kw in EXCLUDED_SUBITEM_KEYWORDS):
        return False
    if code_u.endswith("00") and ("M2" in name_s.upper() or "광의통화" in name_s):
        return True
    if name_s.upper().startswith("M2(") or name_s == "M2":
        return True
    return False


def _is_gdp_total_item(name: str) -> bool:
    name_s = name.strip()
    if "국내총생산" in name_s and ("시장가격" in name_s or "GDP" in name_s.upper()):
        return True
    return name_s.upper() in ("GDP", "국내총생산")


def _series_from_m2_rows(rows: list[dict], preferred_item_code: str | None = None) -> pd.Series:
    if not rows:
        return pd.Series(dtype=float)

    df = pd.DataFrame(rows)
    code_cols = [c for c in df.columns if c.upper() in ("ITEM_CODE1", "ITEM_CODE")]
    name_cols = [c for c in df.columns if c.upper() in ("ITEM_NAME1", "ITEM_NAME")]

    if preferred_item_code and code_cols:
        mask = pd.Series(False, index=df.index)
        for col in code_cols:
            mask |= df[col].astype(str).str.strip().eq(preferred_item_code)
        if mask.any():
            df = df.loc[mask]
    elif name_cols:
        mask = pd.Series(False, index=df.index)
        for col in name_cols:
            s_name = df[col].astype(str)
            hit = s_name.str.contains(r"^M2\b|광의통화", case=False, regex=True, na=False)
            for kw in EXCLUDED_SUBITEM_KEYWORDS:
                hit &= ~s_name.str.contains(kw, case=False, regex=False, na=False)
            mask |= hit
        if mask.any():
            df = df.loc[mask]

    return _parse_ecos_rows_to_series(df.to_dict("records"), name="M2_조원")


@st.cache_data(ttl=1800, show_spinner=False)
def _fetch_m2_ecos(
    api_key: str,
    start_ym: str,
    end_ym: str,
    preferred_candidate: tuple[str, str, str | None, str | None, str] | None = None,
) -> tuple[pd.Series, list[str]]:
    logs: list[str] = []
    if not api_key:
        return pd.Series(dtype=float), ["ECOS API 키가 비어 있습니다."]

    candidates = (
        [preferred_candidate] + [c for c in ECOS_M2_CANDIDATES if c != preferred_candidate]
        if preferred_candidate
        else list(ECOS_M2_CANDIDATES)
    )

    for stat_code, cycle, mapped_code, item2, desc in candidates:
        item_rows, item_status = _fetch_ecos_item_list(api_key, stat_code)
        logs.append(f"[{stat_code}] {item_status}")

        discovered_totals: list[tuple[str, str]] = []
        for item in item_rows:
            code = str(item.get("ITEM_CODE", "")).strip()
            name = str(item.get("ITEM_NAME", "")).strip()
            if _is_m2_total_item(code, name):
                discovered_totals.append((code, name))

        attempts: list[tuple[str | None, str]] = []
        if mapped_code:
            attempts.append((mapped_code, "지정 항목코드"))
        for code, name in discovered_totals:
            if code != mapped_code:
                attempts.append((code, f"ECOS 항목목록:{name}"))
        attempts.append((None, "표 전체 조회 후 총액 필터"))

        tried: set[str | None] = set()
        for code, source in attempts:
            if code in tried:
                continue
            tried.add(code)
            item_path = f"{code}/{item2}" if (code and item2) else code
            try:
                rows, status = _fetch_ecos_paged_rows(
                    api_key, stat_code, cycle, start_ym, end_ym, item_path
                )
                series = _series_from_m2_rows(rows, code)
                logs.append(
                    f"[{stat_code}/{item_path or 'ALL'} | {source}] {status}; 유효 월수={len(series)}"
                )
                if len(series) >= 2:
                    return series, logs + [f"선택 계열: {stat_code}/{item_path or 'ALL'} ({desc})"]
            except requests.RequestException as exc:
                logs.append(f"[{stat_code}/{item_path or 'ALL'}] 네트워크/HTTP 오류: {exc}")
            except (ValueError, KeyError, TypeError) as exc:
                logs.append(f"[{stat_code}/{item_path or 'ALL'}] 응답 해석 오류: {exc}")

    return pd.Series(dtype=float), logs


@st.cache_data(ttl=1800, show_spinner=False)
def _fetch_gdp_ecos(
    api_key: str,
    start_dt_str: str,
    end_dt_str: str,
) -> tuple[pd.Series, list[str]]:
    """
    ECOS 2.1.2.1.3. 경제활동별 GDP 및 GNI(원계열, 명목, 분기 및 연간) [200Y105] 조회
    분기(Q) 4분기 합산(TTM) 우선, 실패 시 연간(A) 폴백
    """
    logs: list[str] = []
    if not api_key:
        return pd.Series(dtype=float), ["ECOS API 키가 비어 있습니다."]

    start_dt = pd.Timestamp(start_dt_str) - pd.DateOffset(years=1)
    end_dt = pd.Timestamp(end_dt_str)

    item_rows, item_status = _fetch_ecos_item_list(api_key, ECOS_GDP_STAT_CODE)
    logs.append(f"[{ECOS_GDP_STAT_CODE}] {item_status}")

    gdp_items: list[tuple[str, str]] = []
    for item in item_rows:
        code = str(item.get("ITEM_CODE", "")).strip()
        name = str(item.get("ITEM_NAME", "")).strip()
        if code and _is_gdp_total_item(name):
            gdp_items.append((code, name))

    # 자동 탐색에서 못 찾으면 자주 쓰이는 총액 코드 후보(시장가격 국내총생산)를 시도
    attempts: list[tuple[str | None, str]] = [(c, f"항목목록:{n}") for c, n in gdp_items]
    for fallback_code in ("1400", "9999", "10101"):
        if all(c != fallback_code for c, _ in attempts):
            attempts.append((fallback_code, "기본 후보"))

    for cycle in ("Q", "A"):
        if cycle == "Q":
            q_start = f"{start_dt.year}Q1"
            q_end = f"{end_dt.year}Q4"
            p_start, p_end = q_start, q_end
        else:
            p_start, p_end = str(start_dt.year), str(end_dt.year)

        for code, source in attempts:
            try:
                rows, status = _fetch_ecos_paged_rows(
                    api_key, ECOS_GDP_STAT_CODE, cycle, p_start, p_end, code
                )
                s_gdp = _parse_ecos_gdp_rows_to_series(rows, cycle)
                logs.append(
                    f"[{ECOS_GDP_STAT_CODE}/{cycle}/{code} | {source}] {status}; 유효 포인트={len(s_gdp)}"
                )
                if len(s_gdp) >= 2:
                    label = "TTM 4분기 합산" if cycle == "Q" else "연간 명목"
                    return s_gdp, logs + [f"선택 계열: {ECOS_GDP_STAT_CODE}/{cycle}/{code} ({label})"]
            except requests.RequestException as exc:
                logs.append(f"[{ECOS_GDP_STAT_CODE}/{cycle}/{code}] 네트워크/HTTP 오류: {exc}")
            except (ValueError, KeyError, TypeError) as exc:
                logs.append(f"[{ECOS_GDP_STAT_CODE}/{cycle}/{code}] 응답 해석 오류: {exc}")

    return pd.Series(dtype=float), logs


def _get_m2_series(
    start_dt: pd.Timestamp,
    end_dt: pd.Timestamp,
    preferred_candidate: tuple[str, str, str | None, str | None, str] | None = None,
) -> tuple[pd.Series, str, list[str]]:
    api_key, key_source = _get_ecos_api_key()
    start_ym = start_dt.strftime("%Y%m")
    end_ym = end_dt.strftime("%Y%m")
    all_logs: list[str] = [f"키 소스: {key_source} (길이: {len(api_key)}자)"]

    if not api_key:
        return pd.Series(dtype=float), "ECOS API 키 미등록", all_logs

    s_ecos, ecos_logs = _fetch_m2_ecos(api_key, start_ym, end_ym, preferred_candidate)
    all_logs.extend(ecos_logs)
    if not s_ecos.empty:
        return s_ecos, f"한국은행 ECOS M2 ({key_source})", all_logs

    return pd.Series(dtype=float), "ECOS M2 조회 실패", all_logs


def _get_gdp_series(
    start_dt: pd.Timestamp,
    end_dt: pd.Timestamp,
) -> tuple[pd.Series, str, list[str]]:
    api_key, key_source = _get_ecos_api_key()
    if not api_key:
        return pd.Series(dtype=float), "ECOS API 키 미등록", ["ECOS API 키가 비어 있습니다."]

    s_gdp, gdp_logs = _fetch_gdp_ecos(
        api_key, start_dt.strftime("%Y-%m-%d"), end_dt.strftime("%Y-%m-%d")
    )
    if not s_gdp.empty:
        return s_gdp, f"한국은행 ECOS 200Y105 ({key_source})", gdp_logs

    return pd.Series(dtype=float), "ECOS GDP 조회 실패", gdp_logs


# ==============================================================================
# 2. KOSPI 시가총액 월별 시계열 수집 (단위: 조원)
# ==============================================================================
@st.cache_data(ttl=1800, show_spinner=False)
def _fetch_kospi_index_monthly(start_str: str, end_str: str) -> tuple[pd.Series, list[str]]:
    logs: list[str] = []
    try:
        import FinanceDataReader as fdr

        df = fdr.DataReader("KS11", start_str, end_str)
        if isinstance(df, pd.DataFrame) and not df.empty and "Close" in df.columns:
            df.index = pd.to_datetime(df.index)
            s = pd.to_numeric(df["Close"], errors="coerce").dropna()
            s_m = s.resample("ME").last().dropna()
            if len(s_m) >= 2:
                return s_m, [f"[FDR KS11] {len(s_m)}개월 조회 성공"]
        logs.append("[FDR KS11] 데이터 비어 있음")
    except Exception as e:
        logs.append(f"[FDR KS11] 예외: {e}")

    try:
        yf_df = yf.download("^KS11", start=start_str, end=end_str, auto_adjust=True, progress=False)
        if isinstance(yf_df, pd.DataFrame) and not yf_df.empty:
            if isinstance(yf_df.columns, pd.MultiIndex):
                yf_df.columns = yf_df.columns.get_level_values(0)
            yf_df.index = pd.to_datetime(yf_df.index)
            s = pd.to_numeric(yf_df["Close"], errors="coerce").dropna()
            s_m = s.resample("ME").last().dropna()
            if len(s_m) >= 2:
                return s_m, [f"[yfinance ^KS11] {len(s_m)}개월 조회 성공"]
        logs.append("[yfinance ^KS11] 데이터 비어 있음")
    except Exception as e:
        logs.append(f"[yfinance ^KS11] 예외: {e}")

    return pd.Series(dtype=float), logs


@st.cache_data(ttl=1800, show_spinner=False)
def _fetch_kospi_mcap_anchor_krx() -> tuple[float, float] | None:
    try:
        from pykrx import stock

        today = datetime.now(KST)
        for delta in range(0, 10):
            d_str = (today - timedelta(days=delta)).strftime("%Y%m%d")
            cap_df = stock.get_market_cap_by_ticker(d_str, market="KOSPI")
            idx_df = stock.get_index_ohlcv_by_date(d_str, d_str, "1001")
            if cap_df is not None and not cap_df.empty and idx_df is not None and not idx_df.empty:
                total_mcap_tril = float(cap_df["시가총액"].sum()) / 1e12
                idx_close = float(idx_df["종가"].iloc[-1])
                if total_mcap_tril > 500 and idx_close > 500:
                    return total_mcap_tril, idx_close
    except Exception:
        pass
    return None


def _get_kospi_mcap_series(
    start_dt: pd.Timestamp,
    end_dt: pd.Timestamp,
    mcap_per_pt_override: float | None = None,
) -> tuple[pd.Series, pd.Series, str, list[str]]:
    start_str = start_dt.strftime("%Y-%m-%d")
    end_str = (end_dt + timedelta(days=7)).strftime("%Y-%m-%d")
    idx_m, idx_logs = _fetch_kospi_index_monthly(start_str, end_str)
    if idx_m.empty:
        return pd.Series(dtype=float), pd.Series(dtype=float), "KOSPI 지수 조회 실패", idx_logs

    if mcap_per_pt_override and mcap_per_pt_override > 0:
        ratio = mcap_per_pt_override
        src_desc = f"KOSPI 지수 × 사용자 환산계수 ({ratio:.3f}조원/pt)"
    else:
        anchor = _fetch_kospi_mcap_anchor_krx()
        if anchor is not None:
            mcap_tril, idx_pt = anchor
            ratio = mcap_tril / idx_pt
            src_desc = f"KOSPI 지수 × KRX 시총 앵커 ({ratio:.3f}조원/pt)"
        else:
            ratio = 0.85
            src_desc = "KOSPI 지수 × 기본 환산계수 (0.850조원/pt)"

    mcap_m = (idx_m * ratio).rename("KOSPI_시가총액_조원")
    return mcap_m, idx_m.rename("KOSPI_지수"), src_desc, idx_logs


# ==============================================================================
# 3. Plotly 차트 생성 (1행: 시총/M2, 2행: 시총/GDP)
# ==============================================================================
def _build_mcap_m2_gdp_chart(
    df: pd.DataFrame,
    avg_m2_ratio: float,
    std_m2_ratio: float,
    avg_gdp_ratio: float | None = None,
    std_gdp_ratio: float | None = None,
    show_article_ref: bool = True,
) -> go.Figure:
    fig = make_subplots(
        rows=2,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.11,
        row_heights=[0.50, 0.50],
        subplot_titles=(
            "<b>KOSPI 시가총액 / M2 비율 추이 (%)</b>",
            "<b>KOSPI 시가총액 / GDP 비율 추이 (%)</b> — ECOS 2.1.2.1.3 (200Y105)",
        ),
    )

    # 1행: 시가총액 / M2
    fig.add_trace(
        go.Scatter(
            x=df.index,
            y=df["M2_Ratio_pct"],
            mode="lines",
            name="KOSPI 시가총액 / M2 (%)",
            line=dict(color="#38bdf8", width=2.5),
            hovertemplate="기준월: %{x|%Y-%m}<br>시총 / M2: <b>%{y:.2f}%</b><extra></extra>",
        ),
        row=1,
        col=1,
    )
    fig.add_hline(
        y=avg_m2_ratio,
        line=dict(color="#facc15", width=2.0, dash="dash"),
        annotation_text=f"M2 평균: {avg_m2_ratio:.1f}%",
        annotation_position="top right",
        annotation_font=dict(color="#facc15", size=11.5),
        row=1,
        col=1,
    )
    fig.add_hrect(
        y0=max(0.0, avg_m2_ratio - std_m2_ratio),
        y1=avg_m2_ratio + std_m2_ratio,
        fillcolor="rgba(250, 204, 21, 0.08)",
        line_width=0,
        row=1,
        col=1,
    )
    if show_article_ref:
        fig.add_hline(
            y=58.0,
            line=dict(color="#f97316", width=1.4, dash="dot"),
            annotation_text="기사 참고 (2005~2025 평균: 58%)",
            annotation_position="bottom right",
            annotation_font=dict(color="#fb923c", size=10.5),
            row=1,
            col=1,
        )

    # 2행: 시가총액 / GDP (버핏지수)
    if "GDP_Ratio_pct" in df.columns and df["GDP_Ratio_pct"].notna().any():
        fig.add_trace(
            go.Scatter(
                x=df.index,
                y=df["GDP_Ratio_pct"],
                mode="lines",
                name="KOSPI 시가총액 / GDP (%)",
                line=dict(color="#34d399", width=2.5),
                hovertemplate="기준월: %{x|%Y-%m}<br>시총 / GDP: <b>%{y:.2f}%</b><extra></extra>",
            ),
            row=2,
            col=1,
        )
        if avg_gdp_ratio is not None and not np.isnan(avg_gdp_ratio):
            fig.add_hline(
                y=avg_gdp_ratio,
                line=dict(color="#facc15", width=2.0, dash="dash"),
                annotation_text=f"GDP 평균: {avg_gdp_ratio:.1f}%",
                annotation_position="top right",
                annotation_font=dict(color="#facc15", size=11.5),
                row=2,
                col=1,
            )
            if std_gdp_ratio is not None and not np.isnan(std_gdp_ratio):
                fig.add_hrect(
                    y0=max(0.0, avg_gdp_ratio - std_gdp_ratio),
                    y1=avg_gdp_ratio + std_gdp_ratio,
                    fillcolor="rgba(52, 211, 153, 0.08)",
                    line_width=0,
                    row=2,
                    col=1,
                )

    fig.update_yaxes(
        title_text="시가총액 / M2 (%)",
        ticksuffix="%",
        gridcolor="#1e293b",
        tickfont=dict(color="#cbd5e1", size=10.5),
        row=1,
        col=1,
    )
    fig.update_yaxes(
        title_text="시가총액 / GDP (%)",
        ticksuffix="%",
        gridcolor="#1e293b",
        tickfont=dict(color="#cbd5e1", size=10.5),
        row=2,
        col=1,
    )
    fig.update_xaxes(
        tickformat="%Y-%m",
        gridcolor="#1e293b",
        tickfont=dict(color="#cbd5e1", size=10.5),
        row=2,
        col=1,
    )

    fig.update_layout(
        title=dict(
            text="<b>KOSPI 시가총액 / M2 및 시가총액 / GDP 비율 추이</b> (노란 점선 = 조회 기간 평균선)",
            font=dict(size=16, color="#f8fafc"),
            x=0.02,
            y=0.98,
        ),
        paper_bgcolor="#0f172a",
        plot_bgcolor="#0f172a",
        height=720,
        margin=dict(l=60, r=40, t=86, b=46),
        legend=dict(
            orientation="h",
            yanchor="bottom",
            y=1.02,
            xanchor="right",
            x=1.0,
            font=dict(size=11, color="#e2e8f0"),
        ),
        hovermode="x unified",
    )
    return fig


# ==============================================================================
# 4. 메인 렌더링
# ==============================================================================
def render():
    now_kst = datetime.now(KST).date()
    default_start = now_kst - timedelta(days=365 * 10)
    _, key_source = _get_ecos_api_key()

    if "mma_start_date" not in st.session_state:
        st.session_state["mma_start_date"] = default_start
    if "mma_end_date" not in st.session_state:
        st.session_state["mma_end_date"] = now_kst

    col_title, col_ref = st.columns([8, 2])
    with col_title:
        st.markdown("## 🏛️ 시장분석(중장기) — KOSPI 시가총액 / M2 · GDP 비율")
        st.caption(
            f"시가총액을 광의통화(M2) 및 명목 GDP(`200Y105`)로 나눈 중장기 밸류에이션 지표입니다. "
            f"(기본 조회 기간: 10년 | ECOS 키 상태: **{key_source}**)"
        )
    with col_ref:
        if st.button("🔄 데이터 새로고침", key="mma_refresh_btn", use_container_width=True):
            st.cache_data.clear()
            st.rerun()

    q_cols = st.columns([1.1, 1.1, 1.1, 1.8, 4.9])
    with q_cols[0]:
        if st.button("최근 5년", use_container_width=True, key="mma_q5"):
            st.session_state["mma_start_date"] = now_kst - timedelta(days=365 * 5)
            st.session_state["mma_end_date"] = now_kst
            st.rerun()
    with q_cols[1]:
        if st.button("최근 10년 (기본)", use_container_width=True, key="mma_q10"):
            st.session_state["mma_start_date"] = now_kst - timedelta(days=365 * 10)
            st.session_state["mma_end_date"] = now_kst
            st.rerun()
    with q_cols[2]:
        if st.button("최근 20년", use_container_width=True, key="mma_q20"):
            st.session_state["mma_start_date"] = now_kst - timedelta(days=365 * 20)
            st.session_state["mma_end_date"] = now_kst
            st.rerun()
    with q_cols[3]:
        if st.button("2005~2025 (기사 기준)", use_container_width=True, key="mma_q_art"):
            st.session_state["mma_start_date"] = datetime(2005, 1, 1).date()
            st.session_state["mma_end_date"] = datetime(2025, 12, 31).date()
            st.rerun()

    c_in1, c_in2, c_in3, c_in4 = st.columns([2.0, 2.0, 3.0, 3.0])
    with c_in1:
        start_date = st.date_input(
            "시작일",
            value=st.session_state["mma_start_date"],
            key="mma_start_date_input",
        )
    with c_in2:
        end_date = st.date_input(
            "종료일",
            value=st.session_state["mma_end_date"],
            key="mma_end_date_input",
        )
    with c_in3:
        m2_preset_label = st.selectbox(
            "ECOS M2 신지표 계열",
            options=list(M2_SERIES_PRESETS.keys()),
            index=0,
            key="mma_m2_preset",
        )
    with c_in4:
        st.markdown("<div style='height:28px;'></div>", unsafe_allow_html=True)
        show_article_ref = st.checkbox(
            "기사 참고선(2005~2025 장기평균 58%) 함께 표시",
            value=True,
            key="mma_show_ref_58",
        )

    st.session_state["mma_start_date"] = start_date
    st.session_state["mma_end_date"] = end_date

    if start_date >= end_date:
        st.error("시작일은 종료일보다 이전 날짜여야 합니다.")
        return

    start_ts = pd.Timestamp(start_date)
    end_ts = pd.Timestamp(end_date)
    preferred_candidate = M2_SERIES_PRESETS[m2_preset_label]

    with st.spinner("KOSPI 시가총액 및 ECOS M2 · GDP 데이터를 불러오는 중입니다..."):
        m2_s, m2_src, m2_logs = _get_m2_series(start_ts, end_ts, preferred_candidate)
        gdp_s, gdp_src, gdp_logs = _get_gdp_series(start_ts, end_ts)
        mcap_s, idx_s, mcap_src, mcap_logs = _get_kospi_mcap_series(start_ts, end_ts)

    if m2_s.empty or mcap_s.empty:
        st.error(f"데이터 조회에 실패했습니다. (M2: {m2_src} / KOSPI: {mcap_src})")
        with st.expander("🔍 상세 진단 로그 보기", expanded=True):
            st.markdown("**[M2 조회 로그]**")
            for line in m2_logs:
                st.code(line, language="text")
            st.markdown("**[GDP 조회 로그]**")
            for line in gdp_logs:
                st.code(line, language="text")
            st.markdown("**[KOSPI 조회 로그]**")
            for line in mcap_logs:
                st.code(line, language="text")
        return

    combined = pd.DataFrame({
        "KOSPI_지수": idx_s,
        "KOSPI_시가총액_조원": mcap_s,
        "M2_조원": m2_s,
        "GDP_조원": gdp_s,
    }).sort_index()
    combined["M2_조원"] = combined["M2_조원"].ffill()
    combined["GDP_조원"] = combined["GDP_조원"].ffill()
    combined = combined.dropna(subset=["KOSPI_시가총액_조원", "M2_조원"])
    combined = combined.loc[
        (combined.index >= start_ts) & (combined.index <= end_ts + pd.offsets.MonthEnd(0))
    ]

    if combined.empty or len(combined) < 2:
        st.warning("선택한 기간에 겹치는 데이터가 부족합니다. 기간을 넓혀 주세요.")
        return

    combined["M2_Ratio_pct"] = (combined["KOSPI_시가총액_조원"] / combined["M2_조원"]) * 100.0
    combined["GDP_Ratio_pct"] = (combined["KOSPI_시가총액_조원"] / combined["GDP_조원"]) * 100.0

    curr_m2_ratio = float(combined["M2_Ratio_pct"].iloc[-1])
    avg_m2_ratio = float(combined["M2_Ratio_pct"].mean())
    std_m2_ratio = float(combined["M2_Ratio_pct"].std(ddof=0))
    diff_m2_vs_avg = curr_m2_ratio - avg_m2_ratio

    valid_gdp = combined["GDP_Ratio_pct"].dropna()
    if not valid_gdp.empty:
        curr_gdp_ratio = float(valid_gdp.iloc[-1])
        avg_gdp_ratio = float(valid_gdp.mean())
        std_gdp_ratio = float(valid_gdp.std(ddof=0))
        diff_gdp_vs_avg = curr_gdp_ratio - avg_gdp_ratio
    else:
        curr_gdp_ratio = avg_gdp_ratio = std_gdp_ratio = diff_gdp_vs_avg = np.nan

    latest_dt_str = combined.index.max().strftime("%Y-%m")

    m1, m2, m3, m4 = st.columns(4)
    m1.metric(
        label=f"현재 시총/M2 ({latest_dt_str})",
        value=f"{curr_m2_ratio:.1f}%",
        delta=f"평균 대비 {diff_m2_vs_avg:+.1f}%p",
        delta_color="inverse" if diff_m2_vs_avg > 0 else "normal",
    )
    m2.metric(
        label="시총/M2 기간 평균",
        value=f"{avg_m2_ratio:.1f}%",
    )
    m3.metric(
        label=f"현재 시총/GDP ({latest_dt_str})",
        value=f"{curr_gdp_ratio:.1f}%" if not np.isnan(curr_gdp_ratio) else "조회 실패",
        delta=f"평균 대비 {diff_gdp_vs_avg:+.1f}%p" if not np.isnan(diff_gdp_vs_avg) else None,
        delta_color="inverse" if (not np.isnan(diff_gdp_vs_avg) and diff_gdp_vs_avg > 0) else "normal",
    )
    m4.metric(
        label="시총/GDP 기간 평균",
        value=f"{avg_gdp_ratio:.1f}%" if not np.isnan(avg_gdp_ratio) else "-",
    )

    if gdp_s.empty:
        st.warning(f"GDP 데이터 조회에 실패하여 시총/GDP 차트가 비어 있습니다. ({gdp_src})")
        with st.expander("🔍 GDP 조회 진단 로그 보기"):
            for line in gdp_logs:
                st.code(line, language="text")

    st.caption(
        f"데이터 출처: **{mcap_src}**  |  **{m2_src}**  |  **{gdp_src}**  |  "
        f"표본 수: **{len(combined)}개월** ({combined.index.min().strftime('%Y-%m')} ~ {latest_dt_str})"
    )

    fig = _build_mcap_m2_gdp_chart(
        df=combined,
        avg_m2_ratio=avg_m2_ratio,
        std_m2_ratio=std_m2_ratio,
        avg_gdp_ratio=None if np.isnan(avg_gdp_ratio) else avg_gdp_ratio,
        std_gdp_ratio=None if np.isnan(std_gdp_ratio) else std_gdp_ratio,
        show_article_ref=show_article_ref,
    )
    st.plotly_chart(fig, use_container_width=True, key="mma_main_plotly_chart")

    with st.expander("📋 월별 상세 데이터 보기"):
        disp_df = combined.copy().sort_index(ascending=False)
        disp_df.index = disp_df.index.strftime("%Y-%m")
        disp_df = disp_df.rename(
            columns={
                "KOSPI_지수": "KOSPI 지수(pt)",
                "KOSPI_시가총액_조원": "KOSPI 시가총액(조원)",
                "M2_조원": "M2 광의통화(조원)",
                "GDP_조원": "GDP(TTM, 조원)",
                "M2_Ratio_pct": "시총/M2 비율(%)",
                "GDP_Ratio_pct": "시총/GDP 비율(%)",
            }
        )
        disp_df["M2 평균 대비(%p)"] = disp_df["시총/M2 비율(%)"] - avg_m2_ratio
        st.dataframe(
            disp_df.style.format(
                {
                    "KOSPI 지수(pt)": "{:,.2f}",
                    "KOSPI 시가총액(조원)": "{:,.1f}",
                    "M2 광의통화(조원)": "{:,.1f}",
                    "GDP(TTM, 조원)": "{:,.1f}",
                    "시총/M2 비율(%)": "{:.2f}%",
                    "시총/GDP 비율(%)": "{:.2f}%",
                    "M2 평균 대비(%p)": "{:+.2f}%p",
                },
                na_rep="-",
            ),
            use_container_width=True,
        )
