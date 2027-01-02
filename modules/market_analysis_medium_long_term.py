# modules/market_analysis_medium_long_term.py
from datetime import datetime, timedelta
import io
import json
import os
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import requests
import streamlit as st
import yfinance as yf

try:
    from pykrx import stock as krx_stock
    HAS_PYKRX = True
except Exception:
    HAS_PYKRX = False

MENU_NAME = "시장분석(중장기)"
KST = ZoneInfo("Asia/Seoul")

# ==============================================================================
# [중기] medium_market_analysis (1).py 섹션
# ==============================================================================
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
def _fetch_index_daily(symbol_fdr: str, symbol_yf: str, krx_code: str, start_str: str, end_str: str) -> tuple[pd.Series, list[str]]:
    logs: list[str] = []
    try:
        import FinanceDataReader as fdr

        df = fdr.DataReader(symbol_fdr, start_str, end_str)
        if isinstance(df, pd.DataFrame) and not df.empty and "Close" in df.columns:
            df.index = pd.to_datetime(df.index).tz_localize(None)
            s = pd.to_numeric(df["Close"], errors="coerce").dropna()
            s = s[~s.index.duplicated(keep="last")].sort_index()
            if len(s) >= 2:
                return s, [f"[FDR {symbol_fdr}] {len(s)}일 조회 성공"]
        logs.append(f"[FDR {symbol_fdr}] 데이터 비어 있음")
    except Exception as e:
        logs.append(f"[FDR {symbol_fdr}] 예외: {e}")

    try:
        yf_df = yf.download(symbol_yf, start=start_str, end=end_str, auto_adjust=True, progress=False)
        if isinstance(yf_df, pd.DataFrame) and not yf_df.empty:
            if isinstance(yf_df.columns, pd.MultiIndex):
                yf_df.columns = yf_df.columns.get_level_values(0)
            yf_df.index = pd.to_datetime(yf_df.index).tz_localize(None)
            s = pd.to_numeric(yf_df["Close"], errors="coerce").dropna()
            s = s[~s.index.duplicated(keep="last")].sort_index()
            if len(s) >= 2:
                return s, [f"[yfinance {symbol_yf}] {len(s)}일 조회 성공"]
        logs.append(f"[yfinance {symbol_yf}] 데이터 비어 있음")
    except Exception as e:
        logs.append(f"[yfinance {symbol_yf}] 예외: {e}")

    if HAS_PYKRX:
        try:
            s_dt = datetime.strptime(start_str, "%Y-%m-%d").strftime("%Y%m%d")
            e_dt = datetime.strptime(end_str, "%Y-%m-%d").strftime("%Y%m%d")
            df_krx = krx_stock.get_index_ohlcv(s_dt, e_dt, krx_code)
            if df_krx is not None and not df_krx.empty and "종가" in df_krx.columns:
                s = pd.to_numeric(df_krx["종가"], errors="coerce").dropna()
                s.index = pd.to_datetime(s.index).tz_localize(None)
                s = s[~s.index.duplicated(keep="last")].sort_index()
                if len(s) >= 2:
                    return s, [f"[pykrx {krx_code}] {len(s)}일 조회 성공"]
        except Exception as e:
            logs.append(f"[pykrx {krx_code}] 예외: {e}")

    return pd.Series(dtype=float), logs


@st.cache_data(ttl=1800, show_spinner=False)
def _fetch_kospi_index_monthly(start_str: str, end_str: str) -> tuple[pd.Series, list[str]]:
    s_daily, logs = _fetch_index_daily("KS11", "^KS11", "1001", start_str, end_str)
    if s_daily.empty:
        return pd.Series(dtype=float), logs
    s_m = s_daily.resample("ME").last().dropna()
    if len(s_m) >= 2:
        return s_m, logs + [f"월별 리샘플 {len(s_m)}개월"]
    return pd.Series(dtype=float), logs + ["월별 리샘플 데이터 부족"]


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


def _build_kospi_kosdaq_ma_chart(
    kospi_daily: pd.Series,
    kosdaq_daily: pd.Series,
    start_ts: pd.Timestamp,
    end_ts: pd.Timestamp,
) -> go.Figure:
    """중기 탭 상단: 좌측 KOSPI 지수(+20/50/200일선), 우측 KOSDAQ 지수(+20/50/200일선)"""
    fig = make_subplots(specs=[[{"secondary_y": True}]])

    def _add_index_and_mas(
        s: pd.Series,
        label: str,
        line_color: str,
        secondary: bool,
        ma_styles: dict[int, tuple[str, str]],
    ):
        if s is None or s.empty:
            return
        s_sorted = s.sort_index()
        ma_map = {w: s_sorted.rolling(w, min_periods=max(5, w // 2)).mean() for w in (20, 50, 200)}
        s_view = s_sorted.loc[(s_sorted.index >= start_ts) & (s_sorted.index <= end_ts)]
        if s_view.empty:
            s_view = s_sorted

        fig.add_trace(
            go.Scatter(
                x=s_view.index,
                y=s_view.values,
                mode="lines",
                name=f"{label} 지수 ({'좌측' if not secondary else '우측'})",
                line=dict(color=line_color, width=2.5),
                hovertemplate=f"%{{x|%Y-%m-%d}}<br>{label}: <b>%{{y:,.2f}}</b><extra></extra>",
            ),
            secondary_y=secondary,
        )
        for w, (c_hex, dash_style) in ma_styles.items():
            m_view = ma_map[w].reindex(s_view.index)
            fig.add_trace(
                go.Scatter(
                    x=m_view.index,
                    y=m_view.values,
                    mode="lines",
                    name=f"{label} {w}일선",
                    line=dict(color=c_hex, width=1.4, dash=dash_style),
                    hovertemplate=f"%{{x|%Y-%m-%d}}<br>{label} {w}일선: %{{y:,.2f}}<extra></extra>",
                ),
                secondary_y=secondary,
            )

    _add_index_and_mas(
        kospi_daily,
        "KOSPI",
        "#38bdf8",
        False,
        {
            20: ("#facc15", "solid"),
            50: ("#fb923c", "dash"),
            200: ("#a78bfa", "dot"),
        },
    )
    _add_index_and_mas(
        kosdaq_daily,
        "KOSDAQ",
        "#34d399",
        True,
        {
            20: ("#fde047", "dash"),
            50: ("#f472b6", "dashdot"),
            200: ("#2dd4bf", "dot"),
        },
    )

    fig.update_layout(
        title=dict(
            text="<b>KOSPI(좌측) · KOSDAQ(우측) 지수 및 이동평균선 (20일 · 50일 · 200일)</b>",
            font=dict(size=15, color="#f8fafc"),
            x=0.02,
            y=0.97,
        ),
        paper_bgcolor="#0f172a",
        plot_bgcolor="#0f172a",
        height=430,
        margin=dict(l=60, r=60, t=72, b=36),
        legend=dict(
            orientation="h",
            yanchor="bottom",
            y=1.02,
            xanchor="right",
            x=1.0,
            font=dict(size=10.5, color="#e2e8f0"),
        ),
        hovermode="x unified",
    )
    fig.update_yaxes(
        title_text="KOSPI 지수 (좌측)",
        gridcolor="#1e293b",
        tickfont=dict(color="#7dd3fc", size=10.5),
        secondary_y=False,
    )
    fig.update_yaxes(
        title_text="KOSDAQ 지수 (우측)",
        showgrid=False,
        tickfont=dict(color="#6ee7b7", size=10.5),
        secondary_y=True,
    )
    fig.update_xaxes(
        gridcolor="#1e293b",
        tickfont=dict(color="#cbd5e1", size=10.5),
    )
    return fig


# ==============================================================================
# 4. 메인 렌더링
# ==============================================================================
def _render_medium_tab():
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

    ma_start_str = (start_ts - pd.DateOffset(days=365)).strftime("%Y-%m-%d")
    ma_end_str = (end_ts + timedelta(days=7)).strftime("%Y-%m-%d")
    kospi_daily, kp_ma_logs = _fetch_index_daily("KS11", "^KS11", "1001", ma_start_str, ma_end_str)
    kosdaq_daily, kd_ma_logs = _fetch_index_daily("KQ11", "^KQ11", "2001", ma_start_str, ma_end_str)

    fig_idx_ma = _build_kospi_kosdaq_ma_chart(
        kospi_daily=kospi_daily,
        kosdaq_daily=kosdaq_daily,
        start_ts=start_ts,
        end_ts=end_ts,
    )
    st.plotly_chart(fig_idx_ma, use_container_width=True, key="mma_kospi_kosdaq_ma_chart")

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


# ==============================================================================
# [장기] market_analysis_long_term-v3.py 섹션
# ==============================================================================
BASE_AD_VALUE_LONG = 1000
ALL_STOCKS_JSON_PATH_LONG = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "assets",
    "all_stocks.json",
)

def _resolve_all_stocks_json_path_long() -> str:
    """./assets/all_stocks.json 경로를 탐색합니다."""
    candidates = [
        ALL_STOCKS_JSON_PATH_LONG,
        os.path.join(os.getcwd(), "assets", "all_stocks.json"),
        "assets/all_stocks.json",
    ]
    for p in candidates:
        if p and os.path.exists(p):
            return p
    return candidates[0]
# ==============================================================================
# 2. 지수 조회 함수 (yfinance / pykrx)
# ==============================================================================
@st.cache_data(ttl=3600 * 6, show_spinner=False)
def _fetch_index_series_yf_long(start_str: str, end_str: str, market: str) -> pd.Series:
    """yfinance로 KOSPI(^KS11) / KOSDAQ(^KQ11) 지수 일별 종가를 조회합니다."""
    if not HAS_YFINANCE:
        return pd.Series(dtype=float)
    try:
        sym = "^KQ11" if market == "KOSDAQ" else "^KS11"
        s_dt = datetime.strptime(start_str, "%Y%m%d")
        e_dt = datetime.strptime(end_str, "%Y%m%d") + timedelta(days=1)
        hist = yf.download(
            sym,
            start=s_dt.strftime("%Y-%m-%d"),
            end=e_dt.strftime("%Y-%m-%d"),
            progress=False,
            auto_adjust=False,
        )
        if hist is not None and not hist.empty and "Close" in hist.columns:
            if isinstance(hist.columns, pd.MultiIndex):
                hist.columns = hist.columns.get_level_values(0)
            s = pd.to_numeric(hist["Close"], errors="coerce").dropna()
            s.index = pd.to_datetime(s.index).tz_localize(None)
            return s.sort_index()
    except Exception:
        pass
    return pd.Series(dtype=float)


@st.cache_data(ttl=3600 * 6, show_spinner=False)
def _fetch_index_series_krx_long(start_str: str, end_str: str, market: str) -> pd.Series:
    """pykrx로 KOSPI(1001) / KOSDAQ(2001) 지수 일별 종가를 조회합니다."""
    if not HAS_PYKRX:
        return pd.Series(dtype=float)
    try:
        idx_code = "2001" if market == "KOSDAQ" else "1001"
        df_idx = krx_stock.get_index_ohlcv(start_str, end_str, idx_code)
        if df_idx is not None and not df_idx.empty and "종가" in df_idx.columns:
            s = pd.to_numeric(df_idx["종가"], errors="coerce").dropna()
            s.index = pd.to_datetime(s.index)
            return s.sort_index()
    except Exception:
        pass
    return pd.Series(dtype=float)


# ==============================================================================
# 3. 등락 데이터 정규화 및 조회 (all_stocks.json 우선 / pykrx 폴백)
# ==============================================================================
def _normalize_breadth_df_long(
    raw_df: pd.DataFrame,
    market: str,
    start_dt: datetime,
    end_dt: datetime,
    base_value: int,
) -> pd.DataFrame:
    """원본 DataFrame을 표준 컬럼으로 정규화하고 누적 AD 추이를 계산합니다."""
    if raw_df is None or raw_df.empty:
        return pd.DataFrame()

    df = raw_df.copy()
    col_map: dict[str, str] = {}
    for c in df.columns:
        cn = str(c).strip().replace(" ", "").lower()
        if any(k in cn for k in ["일자", "날짜", "dt", "date", "bas_dt", "stnd_date", "cur_dt"]):
            col_map["Date"] = c
        elif any(k in cn for k in ["상승", "adv", "up", "rise", "prdy_vrss_sign_up", "rising"]):
            if "상한" not in cn:
                col_map["ADV"] = c
        elif any(k in cn for k in ["하락", "dec", "down", "fall", "falling"]):
            if "하한" not in cn:
                col_map["DEC"] = c
        elif any(k in cn for k in ["보합", "unch", "flat", "steady"]):
            col_map["UNCH"] = c
        elif any(k in cn for k in ["지수", "현재가", "종가", "index", "close", "cur_prc"]):
            col_map["INDEX"] = c

    if "Date" not in col_map or "ADV" not in col_map or "DEC" not in col_map:
        return pd.DataFrame()

    out = pd.DataFrame()
    out["Date"] = pd.to_datetime(
        df[col_map["Date"]].astype(str).str.replace(".", "-", regex=False).str.replace("/", "-", regex=False),
        errors="coerce",
    )
    out["ADV"] = pd.to_numeric(
        df[col_map["ADV"]].astype(str).str.replace(",", "", regex=False).str.replace("+", "", regex=False),
        errors="coerce",
    )
    out["DEC"] = pd.to_numeric(
        df[col_map["DEC"]].astype(str).str.replace(",", "", regex=False).str.replace("-", "", regex=False),
        errors="coerce",
    )
    if "UNCH" in col_map:
        out["UNCH"] = pd.to_numeric(
            df[col_map["UNCH"]].astype(str).str.replace(",", "", regex=False),
            errors="coerce",
        ).fillna(0)
    else:
        out["UNCH"] = 0

    if "INDEX" in col_map:
        out["INDEX"] = pd.to_numeric(
            df[col_map["INDEX"]].astype(str).str.replace(",", "", regex=False).str.replace("+", "", regex=False).str.replace("-", "", regex=False),
            errors="coerce",
        )
    else:
        out["INDEX"] = np.nan

    out = out.dropna(subset=["Date", "ADV", "DEC"])
    out = out[(out["Date"] >= pd.Timestamp(start_dt)) & (out["Date"] <= pd.Timestamp(end_dt))]
    if out.empty:
        return pd.DataFrame()

    out = out.drop_duplicates("Date").set_index("Date").sort_index()
    out["TOTAL"] = out["ADV"] + out["DEC"] + out["UNCH"]

    if out["INDEX"].isna().all():
        bench_s = _fetch_index_series_krx_long(start_dt.strftime("%Y%m%d"), end_dt.strftime("%Y%m%d"), market)
        if bench_s.empty:
            bench_s = _fetch_index_series_yf_long(start_dt.strftime("%Y%m%d"), end_dt.strftime("%Y%m%d"), market)
        if not bench_s.empty:
            out["INDEX"] = bench_s.reindex(out.index).ffill()

    out["NET_AD"] = out["ADV"] - out["DEC"]
    out["AD_CUM_INDEX"] = base_value + out["NET_AD"].cumsum()
    out["ADV_PCT"] = np.where(out["TOTAL"] > 0, (out["ADV"] / out["TOTAL"]) * 100.0, 0.0)
    out["DEC_PCT"] = np.where(out["TOTAL"] > 0, (out["DEC"] / out["TOTAL"]) * 100.0, 0.0)
    out["ADR_20"] = (
        out["ADV"].rolling(20, min_periods=5).sum()
        / out["DEC"].rolling(20, min_periods=5).sum().replace(0, np.nan)
    ) * 100.0
    return out


@st.cache_data(ttl=3600 * 6, show_spinner=False)
def _load_all_stocks_json_long(json_path: str) -> list[dict]:
    """assets/all_stocks.json 파일을 읽어 종목/일별 레코드 리스트로 반환합니다."""
    if not json_path or not os.path.exists(json_path):
        return []
    try:
        with open(json_path, "r", encoding="utf-8-sig") as f:
            payload = json.load(f)
    except Exception:
        return []

    if isinstance(payload, list):
        return [r for r in payload if isinstance(r, dict)]
    if isinstance(payload, dict):
        for key in ("stocks", "items", "data", "rows", "records", "list"):
            val = payload.get(key)
            if isinstance(val, list):
                return [r for r in val if isinstance(r, dict)]
        flattened: list[dict] = []
        for k, v in payload.items():
            if isinstance(v, list):
                for item in v:
                    if isinstance(item, dict):
                        row = dict(item)
                        row.setdefault("date", k)
                        flattened.append(row)
        return flattened
    return []


def _infer_market_from_row_long(row: dict) -> str:
    raw = str(
        row.get("market")
        or row.get("mrkt")
        or row.get("시장")
        or row.get("시장구분")
        or row.get("exchange")
        or ""
    ).upper()
    if "KQ" in raw or "KOSDAQ" in raw or "코스닥" in raw or raw == "101":
        return "KOSDAQ"
    if "KS" in raw or "KOSPI" in raw or "코스피" in raw or raw == "001" or "STK" in raw:
        return "KOSPI"
    return ""


def _fetch_json_breadth_long(
    start_dt: datetime,
    end_dt: datetime,
    market: str,
    base_value: int,
    json_path: str,
) -> pd.DataFrame:
    """
    ./assets/all_stocks.json에서 시장별(KOSPI/KOSDAQ) 상승/하락/보합 종목수를 집계해
    누적 AD 추이 DataFrame을 생성합니다.
    """
    records = _load_all_stocks_json_long(json_path)
    if not records:
        return pd.DataFrame()

    df = pd.DataFrame(records)
    if df.empty:
        return pd.DataFrame()

    # 케이스 A: 이미 일별 집계(Date + ADV + DEC) 형태인 경우
    norm_direct = _normalize_breadth_df_long(df, market, start_dt, end_dt, base_value)
    if not norm_direct.empty:
        return norm_direct

    # 케이스 B: 종목별/일별 레코드 형태인 경우
    col_map: dict[str, str] = {}
    for c in df.columns:
        cn = str(c).strip().replace(" ", "").lower()
        if any(k in cn for k in ["date", "dt", "날짜", "일자", "bas_dt", "stnd_date"]):
            col_map.setdefault("date", c)
        elif any(k in cn for k in ["market", "mrkt", "시장", "시장구분", "exchange"]):
            col_map.setdefault("market", c)
        elif any(k in cn for k in ["chg_rate", "change_rate", "등락률", "fluctuation", "prdy_ctrt", "pct_change"]):
            col_map.setdefault("chg", c)
        elif any(k in cn for k in ["change", "diff", "전일대비", "대비", "prdy_vrss"]):
            col_map.setdefault("diff", c)

    if "date" not in col_map:
        return pd.DataFrame()

    work = df.copy()
    if "market" in col_map:
        inferred = work.apply(lambda r: _infer_market_from_row_long({col_map["market"]: r[col_map["market"]]}), axis=1)
        work = work[inferred == market.upper()].copy()
    if work.empty:
        return pd.DataFrame()

    work["_dt"] = pd.to_datetime(
        work[col_map["date"]].astype(str).str.replace(".", "-", regex=False).str.replace("/", "-", regex=False),
        errors="coerce",
    )
    work = work.dropna(subset=["_dt"])
    work = work[(work["_dt"] >= pd.Timestamp(start_dt)) & (work["_dt"] <= pd.Timestamp(end_dt))]
    if work.empty:
        return pd.DataFrame()

    if "chg" in col_map:
        metric = pd.to_numeric(
            work[col_map["chg"]].astype(str).str.replace(",", "", regex=False).str.replace("%", "", regex=False),
            errors="coerce",
        )
    elif "diff" in col_map:
        metric = pd.to_numeric(
            work[col_map["diff"]].astype(str).str.replace(",", "", regex=False),
            errors="coerce",
        )
    else:
        return pd.DataFrame()

    work["_metric"] = metric
    work = work.dropna(subset=["_metric"])
    if work.empty:
        return pd.DataFrame()

    grouped = (
        work.groupby("_dt")["_metric"]
        .agg(
            ADV=lambda s: int((s > 0).sum()),
            DEC=lambda s: int((s < 0).sum()),
            UNCH=lambda s: int((s == 0).sum()),
        )
        .reset_index()
        .rename(columns={"_dt": "Date"})
    )

    return _normalize_breadth_df_long(grouped, market, start_dt, end_dt, base_value)


@st.cache_data(ttl=3600 * 6, show_spinner=False)
def _fetch_pykrx_breadth_rows_cached_long(start_str: str, end_str: str, market: str) -> list[dict]:
    """pykrx 전종목 등락률 기준으로 일별 상승/하락/보합 원시 행을 캐싱합니다."""
    if not HAS_PYKRX:
        return []
    idx_s = _fetch_index_series_krx_long(start_str, end_str, market)
    if idx_s.empty:
        return []

    rows: list[dict] = []
    for dt in idx_s.index:
        d_str = dt.strftime("%Y%m%d")
        try:
            df_day = krx_stock.get_market_ohlcv_by_ticker(d_str, market=market)
            if df_day is None or df_day.empty or "등락률" not in df_day.columns:
                continue
            chg = pd.to_numeric(df_day["등락률"], errors="coerce").dropna()
            if chg.empty:
                continue
            adv = int((chg > 0).sum())
            dec = int((chg < 0).sum())
            unch = int((chg == 0).sum())
            rows.append({
                "Date": dt.strftime("%Y-%m-%d"),
                "ADV": adv,
                "DEC": dec,
                "UNCH": unch,
                "INDEX": float(idx_s.loc[dt]),
            })
        except Exception:
            continue
    return rows


def _fetch_pykrx_breadth_fallback_long(start_str: str, end_str: str, market: str, base_value: int, progress_cb=None) -> pd.DataFrame:
    """pykrx 전종목 등락률 기준으로 일별 상승/하락/보합 종목수를 집계합니다."""
    if not HAS_PYKRX:
        return pd.DataFrame()
    idx_s = _fetch_index_series_krx_long(start_str, end_str, market)
    if idx_s.empty:
        return pd.DataFrame()

    total_days = len(idx_s.index)
    if callable(progress_cb):
        progress_cb(0, total_days, f"{market} pykrx 조회/캐시 확인")

    rows = _fetch_pykrx_breadth_rows_cached_long(start_str, end_str, market)
    if callable(progress_cb):
        progress_cb(total_days, total_days, idx_s.index[-1].strftime("%Y%m%d"))

    if not rows:
        return pd.DataFrame()

    raw = pd.DataFrame(rows)
    s_dt = datetime.strptime(start_str, "%Y%m%d")
    e_dt = datetime.strptime(end_str, "%Y%m%d")
    return _normalize_breadth_df_long(raw, market, s_dt, e_dt, base_value)


def fetch_market_breadth_long(
    start_dt: datetime,
    end_dt: datetime,
    market: str,
    base_value: int,
    allow_pykrx_fallback: bool = True,
    progress_cb=None,
) -> tuple[pd.DataFrame, str]:
    """1순위: ./assets/all_stocks.json, 2순위(선택): pykrx 전종목 등락률 집계."""
    json_path = _resolve_all_stocks_json_path_long()
    df_json = _fetch_json_breadth_long(start_dt, end_dt, market, base_value, json_path)
    if not df_json.empty:
        return df_json, "all_stocks.json 활용 조회 완료"

    if allow_pykrx_fallback:
        df_fb = _fetch_pykrx_breadth_fallback_long(
            start_dt.strftime("%Y%m%d"),
            end_dt.strftime("%Y%m%d"),
            market,
            base_value,
            progress_cb=progress_cb,
        )
        if not df_fb.empty:
            return df_fb, "all_stocks.json 미연결 → pykrx 자동 폴백 조회 완료"

    return pd.DataFrame(), "all_stocks.json 및 pykrx 데이터 없음"


# ==============================================================================
# 4. 엑셀 변환 함수
# ==============================================================================
def to_excel_bytes_long(df_kospi: pd.DataFrame, df_kosdaq: pd.DataFrame, base_value: int) -> io.BytesIO:
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        for sheet_name, df_src in [("KOSPI", df_kospi), ("KOSDAQ", df_kosdaq)]:
            if df_src is None or df_src.empty:
                continue
            exp = df_src[["INDEX", "ADV", "DEC", "UNCH", "TOTAL", "NET_AD", "AD_CUM_INDEX", "ADR_20"]].copy()
            exp.columns = [
                f"{sheet_name}_지수",
                "상승종목수",
                "하락종목수",
                "보합종목수",
                "전체종목수",
                "일별순상승(상승-하락)",
                f"누적AD추이(기준={base_value})",
                "ADR_20일(%)",
            ]
            exp.index = exp.index.strftime("%Y-%m-%d")
            exp.index.name = "날짜"
            exp.to_excel(writer, sheet_name=sheet_name)
    output.seek(0)
    return output


# ==============================================================================
# 5. 차트 생성 함수 (기본축: 지수 / 보조축: 기준값 1000 누적 순상승 추이)
# ==============================================================================
def build_index_vs_ad_chart_long(
    df: pd.DataFrame,
    market_name: str,
    base_value: int = BASE_AD_VALUE_LONG,
    index_color: str = "#38bdf8",
    ad_color: str = "#f59e0b",
) -> go.Figure:
    fig = make_subplots(
        rows=2,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.10,
        row_heights=[0.70, 0.30],
        subplot_titles=(
            f"{market_name} 지수(기본축) vs 누적 순상승 추이(보조축, 기준={base_value:,})",
            f"{market_name} 일별 순상승 (상승종목수 - 하락종목수)",
        ),
        specs=[[{"secondary_y": True}], [{"secondary_y": False}]],
    )

    if df["INDEX"].notna().any():
        fig.add_trace(
            go.Scatter(
                x=df.index,
                y=df["INDEX"],
                name=f"{market_name} 지수 (기본축)",
                line=dict(color=index_color, width=2.2),
                hovertemplate=f"날짜: %{{x|%Y-%m-%d}}<br>{market_name} 지수: %{{y:,.2f}}<extra></extra>",
            ),
            row=1,
            col=1,
            secondary_y=False,
        )

    fig.add_trace(
        go.Scatter(
            x=df.index,
            y=df["AD_CUM_INDEX"],
            name=f"누적 순상승 추이 (기준 {base_value:,}, 보조축)",
            line=dict(color=ad_color, width=2.2),
            hovertemplate=f"날짜: %{{x|%Y-%m-%d}}<br>누적 순상승(기준 {base_value:,}): %{{y:,.0f}}<extra></extra>",
        ),
        row=1,
        col=1,
        secondary_y=True,
    )

    fig.add_hline(
        y=base_value,
        line_dash="dot",
        line_color="rgba(245, 158, 11, 0.65)",
        annotation_text=f"기준값 {base_value:,}",
        annotation_position="top right",
        row=1,
        col=1,
        secondary_y=True,
    )

    fig.add_trace(
        go.Scatter(
            x=df.index,
            y=df["NET_AD"],
            mode="lines",
            name="일별 순상승(상승-하락)",
            line=dict(color="#a855f7", width=2.0),
            hovertemplate="날짜: %{x|%Y-%m-%d}<br>순상승: %{y:+,.0f}종목<extra></extra>",
        ),
        row=2,
        col=1,
    )
    fig.add_hline(y=0, line_color="#94a3b8", line_width=1, row=2, col=1)

    if "NET_AD" in df.columns and df["NET_AD"].notna().any():
        net_s = df["NET_AD"].dropna()
        max_val = float(net_s.max())
        min_val = float(net_s.min())
        max_dt_str = net_s.idxmax().strftime("%Y-%m-%d")
        min_dt_str = net_s.idxmin().strftime("%Y-%m-%d")

        fig.add_hline(
            y=max_val,
            line_dash="dot",
            line_color="#ef4444",
            line_width=1.4,
            annotation_text=f"최고: {max_val:+,.0f} ({max_dt_str})",
            annotation_position="top right",
            annotation_font=dict(color="#f87171", size=10.5),
            row=2,
            col=1,
        )
        fig.add_hline(
            y=min_val,
            line_dash="dot",
            line_color="#38bdf8",
            line_width=1.4,
            annotation_text=f"최저: {min_val:+,.0f} ({min_dt_str})",
            annotation_position="bottom right",
            annotation_font=dict(color="#7dd3fc", size=10.5),
            row=2,
            col=1,
        )

    fig.update_layout(
        height=600,
        template="plotly_dark",
        hovermode="x unified",
        legend=dict(orientation="h", yanchor="bottom", y=1.04, xanchor="right", x=1),
        margin=dict(l=55, r=55, t=65, b=35),
    )
    fig.update_yaxes(title_text=f"{market_name} 지수 (기본축)", row=1, col=1, secondary_y=False)
    fig.update_yaxes(
        title_text=f"누적 순상승 (기준 {base_value:,}, 보조축)",
        row=1,
        col=1,
        secondary_y=True,
        showgrid=False,
    )
    fig.update_yaxes(title_text="일별 순상승 (종목수)", row=2, col=1)
    return fig


def _render_market_section_long(df: pd.DataFrame, market_name: str, base_value: int, index_color: str, ad_color: str):
    if df is None or df.empty:
        st.warning(f"{market_name} 조회 데이터가 없습니다.")
        return

    latest = df.iloc[-1]
    latest_date = df.index[-1].strftime("%Y-%m-%d")

    st.subheader(f"📌 {market_name} 요약 ({latest_date})")
    m1, m2, m3, m4, m5 = st.columns(5)
    m1.metric(f"{market_name} 지수", f"{latest['INDEX']:,.2f}" if pd.notna(latest["INDEX"]) else "N/A")
    m2.metric(
        "누적 순상승 추이",
        f"{int(latest['AD_CUM_INDEX']):,}",
        f"기준 {base_value:,} 대비 {int(latest['AD_CUM_INDEX'] - base_value):+,}",
    )
    m3.metric("당일 상승 종목수", f"{int(latest['ADV']):,}개", f"{latest['ADV_PCT']:.1f}%")
    m4.metric("당일 하락 종목수", f"{int(latest['DEC']):,}개", f"{latest['DEC_PCT']:.1f}%", delta_color="inverse")
    m5.metric("당일 순상승(상승-하락)", f"{int(latest['NET_AD']):+,}개", f"보합 {int(latest['UNCH']):,}개", delta_color="off")

    fig = build_index_vs_ad_chart_long(df, market_name, base_value=base_value, index_color=index_color, ad_color=ad_color)
    st.plotly_chart(fig, use_container_width=True)

    with st.expander(f"📋 {market_name} 일별 데이터 테이블 보기"):
        disp = df[["INDEX", "ADV", "DEC", "UNCH", "TOTAL", "NET_AD", "AD_CUM_INDEX", "ADR_20"]].sort_index(ascending=False).copy()
        disp.columns = [
            f"{market_name} 지수",
            "상승종목수",
            "하락종목수",
            "보합종목수",
            "전체종목수",
            "일별순상승(상승-하락)",
            f"누적AD추이(기준 {base_value:,})",
            "ADR 20일(%)",
        ]
        st.dataframe(
            disp.style.format(
                {
                    f"{market_name} 지수": "{:,.2f}",
                    "상승종목수": "{:,.0f}",
                    "하락종목수": "{:,.0f}",
                    "보합종목수": "{:,.0f}",
                    "전체종목수": "{:,.0f}",
                    "일별순상승(상승-하락)": "{:+,.0f}",
                    f"누적AD추이(기준 {base_value:,})": "{:,.0f}",
                    "ADR 20일(%)": "{:.1f}",
                },
                na_rep="-",
            ),
            use_container_width=True,
        )


# ==============================================================================
# 6. Streamlit 화면 렌더링
# ==============================================================================
def _render_long_tab():
    st.title(f"📈 {MENU_NAME} : KOSPI · KOSDAQ 지수 vs 누적 순상승(AD)")
    st.caption(
        "`./assets/all_stocks.json` 데이터를 우선 활용하며, 파일이 없거나 비어 있을 경우 "
        "**pykrx 자동 폴백**을 지원합니다. 기본 기간은 **최근 3개월**, 기준값은 **1,000**입니다."
    )

    now_kst = datetime.now(KST).replace(tzinfo=None)
    default_start = (pd.Timestamp(now_kst) - pd.DateOffset(months=3)).date()
    default_end = now_kst.date()

    with st.expander("⚙️ 조회 기간 · 기준값 설정", expanded=True):
        c1, c2, c3, c4 = st.columns([1.4, 1.4, 1.2, 1.2])
        with c1:
            start_date = st.date_input("시작일", value=default_start, max_value=default_end, key="mkt_lt_start")
        with c2:
            end_date = st.date_input("종료일", value=default_end, min_value=start_date, max_value=default_end, key="mkt_lt_end")
        with c3:
            base_value = int(
                st.number_input("기준값 (기본 1000)", min_value=0, max_value=100000, value=BASE_AD_VALUE_LONG, step=100, key="mkt_lt_base")
            )
        with c4:
            st.write("")
            st.write("")
            run_btn = st.button("🔄 조회 실행", type="primary", use_container_width=True)

        allow_fallback = st.checkbox(
            "all_stocks.json 미연결 시 pykrx 자동 폴백 사용",
            value=True,
            key="mkt_lt_pykrx_fallback",
        )

        json_path_disp = _resolve_all_stocks_json_path_long()
        json_exists = os.path.exists(json_path_disp)
        st.caption(
            f"데이터 소스 파일: `{json_path_disp}` "
            f"({'연결됨' if json_exists else '파일 없음 — pykrx 폴백 사용'})"
        )

    if start_date >= end_date:
        st.warning("시작일은 종료일보다 이전이어야 합니다.")
        return

    s_dt = datetime.combine(start_date, datetime.min.time())
    e_dt = datetime.combine(end_date, datetime.min.time())

    if run_btn or ("mkt_lt_init" not in st.session_state):
        st.session_state["mkt_lt_init"] = True
        prog_box = st.empty()
        prog_bar = prog_box.progress(0, text="장기 데이터 조회 준비 중...")
        log_lines: list[str] = []

        def _make_cb(mkt_label: str, base_pct: float, span_pct: float):
            def _cb(cur: int, total: int, d_str: str):
                ratio = (cur / max(total, 1))
                pct = min(99, int(base_pct + ratio * span_pct))
                msg = f"[{mkt_label}] {d_str} 집계 중 ({cur}/{total} 거래일)"
                prog_bar.progress(pct, text=msg)
            return _cb

        log_lines.append(f"KOSPI 조회 시작 ({start_date} ~ {end_date})")
        df_kospi, m_kp = fetch_market_breadth_long(
            s_dt, e_dt, "KOSPI", base_value,
            allow_pykrx_fallback=allow_fallback,
            progress_cb=_make_cb("KOSPI", 0.0, 48.0),
        )
        log_lines.append(f"KOSPI 완료: {m_kp} (행 수: {len(df_kospi)})")
        prog_bar.progress(50, text=f"KOSPI 완료 ({len(df_kospi)}일) → KOSDAQ 조회 시작")

        df_kosdaq, m_kd = fetch_market_breadth_long(
            s_dt, e_dt, "KOSDAQ", base_value,
            allow_pykrx_fallback=allow_fallback,
            progress_cb=_make_cb("KOSDAQ", 50.0, 48.0),
        )
        log_lines.append(f"KOSDAQ 완료: {m_kd} (행 수: {len(df_kosdaq)})")
        prog_bar.progress(100, text="장기 데이터 조회 완료!")

        status_msgs = [f"KOSPI: {m_kp}", f"KOSDAQ: {m_kd}"]
        st.session_state["mkt_lt_kp_df"] = df_kospi
        st.session_state["mkt_lt_kd_df"] = df_kosdaq
        st.session_state["mkt_lt_msgs"] = status_msgs
        st.session_state["mkt_lt_logs"] = log_lines
    else:
        df_kospi = st.session_state.get("mkt_lt_kp_df", pd.DataFrame())
        df_kosdaq = st.session_state.get("mkt_lt_kd_df", pd.DataFrame())
        status_msgs = st.session_state.get("mkt_lt_msgs", [])

    for msg in status_msgs:
        st.caption(f"• {msg}")
    saved_logs = st.session_state.get("mkt_lt_logs", [])
    if saved_logs:
        with st.expander("🕒 조회 진행상황 로그", expanded=False):
            for ln in saved_logs:
                st.code(ln, language="text")

    if (df_kospi is None or df_kospi.empty) and (df_kosdaq is None or df_kosdaq.empty):
        st.warning("조회된 데이터가 없습니다. ./assets/all_stocks.json 파일을 확인해 주세요.")
        return

    st.download_button(
        label="📥 KOSPI · KOSDAQ 통합 엑셀 다운로드 (.xlsx)",
        data=to_excel_bytes_long(df_kospi, df_kosdaq, base_value=base_value),
        file_name=f"market_ad_{start_date}_{end_date}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )

    tab_kospi, tab_kosdaq = st.tabs([
        "📊 KOSPI (기본축: 지수 / 보조축: 누적 순상승)",
        "📊 KOSDAQ (기본축: 지수 / 보조축: 누적 순상승)",
    ])
    with tab_kospi:
        _render_market_section_long(df_kospi, "KOSPI", base_value=base_value, index_color="#38bdf8", ad_color="#f59e0b")
    with tab_kosdaq:
        _render_market_section_long(df_kosdaq, "KOSDAQ", base_value=base_value, index_color="#22c55e", ad_color="#f97316")



# ==============================================================================
# 통합 진입점 (중기 / 장기 탭)
# ==============================================================================
def render():
    st.markdown("## 📊 시장분석(중장기)")
    tab_medium, tab_long = st.tabs(["📈 중기", "📉 장기"])

    with tab_medium:
        _render_medium_tab()

    with tab_long:
        _render_long_tab()


if __name__ == "__main__":
    st.set_page_config(page_title=MENU_NAME, layout="wide")
    render()
