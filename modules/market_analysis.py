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

import re
from urllib.parse import quote, unquote
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

try:
    from pykrx import stock as krx_stock
    stock = krx_stock
    HAS_PYKRX = True
except Exception:
    stock = None
    HAS_PYKRX = False

try:
    HAS_YFINANCE = yf is not None
except Exception:
    HAS_YFINANCE = False

MENU_NAME = "시장분석"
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
    show_kospi: bool = True,
    show_kosdaq: bool = False,
) -> go.Figure:
    """
    KOSPI/KOSDAQ 지수 및 20·50·200일선 차트.
    - 개별 범례 클릭(하나씩 켜기/끄기) 유지
    - show_kospi / show_kosdaq 체크박스로 지수+이평선 그룹 일괄 활성/비활성
    - 마우스 드래그 확대(dragmode=zoom), rangeslider, 기간 선택 버튼 지원
    """
    fig = make_subplots(specs=[[{"secondary_y": True}]])

    def _add_index_and_mas(
        s: pd.Series,
        label: str,
        line_color: str,
        secondary: bool,
        ma_styles: dict[int, tuple[str, str]],
        group_visible: bool,
    ):
        if s is None or s.empty:
            return
        s_sorted = s.sort_index()
        ma_map = {w: s_sorted.rolling(w, min_periods=max(5, w // 2)).mean() for w in (20, 50, 200)}
        s_view = s_sorted.loc[(s_sorted.index >= start_ts) & (s_sorted.index <= end_ts)]
        if s_view.empty:
            s_view = s_sorted

        vis = True if group_visible else "legendonly"

        fig.add_trace(
            go.Scatter(
                x=s_view.index,
                y=s_view.values,
                mode="lines",
                name=f"{label} 지수 ({'좌측' if not secondary else '우측'})",
                legendgroup=label,
                visible=vis,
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
                    legendgroup=label,
                    visible=vis,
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
        group_visible=show_kospi,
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
        group_visible=show_kosdaq,
    )

    active_parts = []
    if show_kospi:
        active_parts.append("KOSPI")
    if show_kosdaq:
        active_parts.append("KOSDAQ")
    active_txt = " · ".join(active_parts) if active_parts else "선택 없음"

    fig.update_layout(
        title=dict(
            text=f"<b>{active_txt} 지수 및 이동평균선 (20·50·200일)</b>",
            font=dict(size=15, color="#f8fafc"),
            x=0.02,
            y=0.97,
        ),
        paper_bgcolor="#0f172a",
        plot_bgcolor="#0f172a",
        height=500,
        dragmode="zoom",
        margin=dict(l=60, r=60, t=76, b=40),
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
        rangeslider=dict(visible=True, thickness=0.07, bgcolor="#1e293b"),
        rangeselector=dict(
            bgcolor="#1e293b",
            activecolor="#38bdf8",
            font=dict(color="#f8fafc", size=10),
            buttons=[
                dict(count=1, label="1M", step="month", stepmode="backward"),
                dict(count=3, label="3M", step="month", stepmode="backward"),
                dict(count=6, label="6M", step="month", stepmode="backward"),
                dict(count=1, label="1Y", step="year", stepmode="backward"),
                dict(step="all", label="ALL"),
            ],
        ),
    )
    return fig


def _render_kospi_kosdaq_ma_section(
    kospi_daily: pd.Series,
    kosdaq_daily: pd.Series,
    start_ts: pd.Timestamp,
    end_ts: pd.Timestamp,
    key_prefix: str,
):
    """체크박스로 KOSPI/KOSDAQ 그룹 일괄 활성·비활성 제어 + 개별 범례 클릭 유지."""
    c_kp, c_kd, _ = st.columns([1.8, 1.8, 6.4])
    with c_kp:
        show_kospi = st.checkbox("코스피지수 (지수+이평선)", value=True, key=f"{key_prefix}_show_kospi")
    with c_kd:
        show_kosdaq = st.checkbox("코스닥지수 (지수+이평선)", value=False, key=f"{key_prefix}_show_kosdaq")

    fig_idx_ma = _build_kospi_kosdaq_ma_chart(
        kospi_daily=kospi_daily,
        kosdaq_daily=kosdaq_daily,
        start_ts=start_ts,
        end_ts=end_ts,
        show_kospi=show_kospi,
        show_kosdaq=show_kosdaq,
    )
    st.plotly_chart(fig_idx_ma, use_container_width=True, key=f"{key_prefix}_chart")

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

    _render_kospi_kosdaq_ma_section(
        kospi_daily=kospi_daily,
        kosdaq_daily=kosdaq_daily,
        start_ts=start_ts,
        end_ts=end_ts,
        key_prefix="mma_kospi_kosdaq_ma",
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

# ==============================================================================
# [단기] market_analysis (1).py 섹션
# ==============================================================================
SHORT_MENU_NAME = "시장분석"
DEFAULT_ECOS_NSI_STAT_CD = "AUTO"
DEFAULT_ECOS_NSI_ITEM_CD = "A001"
FALLBACK_ECOS_NSI_CODES = ["523Y001", "522Y001", "521Y001", "524Y001", "525Y001", "901Y009"]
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


def _get_secret_value(key: str) -> str:
    """App settings -> Secrets(st.secrets) 우선 조회, 없으면 환경변수 폴백"""
    try:
        if key in st.secrets and st.secrets[key] is not None:
            val = str(st.secrets[key]).strip()
            if val:
                return val
    except Exception:
        pass
    return os.getenv(key, "").strip()


def _get_data_go_kr_key(override_key: str = "") -> str:
    if override_key and override_key.strip():
        return override_key.strip()
    return _get_secret_value("DATA_GO_KR_API_KEY")


def _get_short_ecos_api_key(override_key: str = "") -> str:
    if override_key and override_key.strip():
        return override_key.strip()
    return _get_secret_value("BOK_ECOS_API_KEY")


def _get_naver_datalab_credentials(override_id: str = "", override_secret: str = "") -> tuple[str, str]:
    client_id = (override_id or "").strip() or _get_secret_value("NAVER_CLIENT_ID")
    client_secret = (override_secret or "").strip() or _get_secret_value("NAVER_CLIENT_SECRET")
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
    api_key: str = "",
    ecos_key: str = "",
    ecos_stat_cd: str = DEFAULT_ECOS_NSI_STAT_CD,
    ecos_item_cd: str = DEFAULT_ECOS_NSI_ITEM_CD,
    naver_client_id: str = "",
    naver_client_secret: str = "",
    search_keyword: str = "주식",
    refresh_nonce: int = 0,
) -> tuple[pd.DataFrame, str]:
    _ = refresh_nonce
    resolved_api_key = _get_data_go_kr_key(api_key)
    resolved_ecos_key = _get_short_ecos_api_key(ecos_key)
    resolved_naver_id, resolved_naver_secret = _get_naver_datalab_credentials(
        naver_client_id, naver_client_secret
    )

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

    df_kofia, kofia_status = _fetch_kofia_deposit_and_credit(
        start_str, end_str, resolved_api_key, refresh_nonce=refresh_nonce
    )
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
        resolved_ecos_key,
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
        resolved_naver_id,
        resolved_naver_secret,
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

    breakouts_50 = _detect_recent_ma_breakouts(idx_full, ma50_full, vol_full, plot_df.index, vol_avg_window=20, vol_mult_min=2.0)
    breakouts_200 = _detect_recent_ma_breakouts(idx_full, ma200_full, vol_full, plot_df.index, vol_avg_window=20, vol_mult_min=2.0)

    latest_50 = breakouts_50[-1] if breakouts_50 else None
    latest_200 = breakouts_200[-1] if breakouts_200 else None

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

    fig_cmp.add_trace(
        go.Scatter(x=plot_df.index, y=idx_plot, name=f"{target_idx} 지수", line=dict(color="#38bdf8", width=2.2, dash="solid")),
        row=1, col=1, secondary_y=False,
    )
    fig_cmp.add_trace(
        go.Scatter(x=plot_df.index, y=ma50_plot, name=f"{target_idx} 50일선", line=dict(color="#facc15", width=1.6, dash="solid")),
        row=1, col=1, secondary_y=False,
    )
    fig_cmp.add_trace(
        go.Scatter(x=plot_df.index, y=ma200_plot, name=f"{target_idx} 200일선", line=dict(color="#c084fc", width=1.7, dash="solid")),
        row=1, col=1, secondary_y=False,
    )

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
                    if pd.notna(ev["vol_ratio"]) else f"50일선 돌파 ({ev['date'].strftime('%Y-%m-%d')})"
                    for ev in breakouts_50
                ],
                hoverinfo="text+y",
            ),
            row=1, col=1, secondary_y=False,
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
                    if pd.notna(ev["vol_ratio"]) else f"200일선 돌파 ({ev['date'].strftime('%Y-%m-%d')})"
                    for ev in breakouts_200
                ],
                hoverinfo="text+y",
            ),
            row=1, col=1, secondary_y=False,
        )
        for ev in breakouts_200[-3:]:
            fig_cmp.add_vline(x=ev["date"], line_dash="dot", line_color="rgba(34, 197, 94, 0.55)", line_width=1.2)

    fig_cmp.add_trace(
        go.Scatter(x=plot_df.index, y=bottom_plot, name="통합저점 지수 (보조축·역축)", line=dict(color="#f97316", width=1.9, dash="solid")),
        row=1, col=1, secondary_y=True,
    )

    if vol_plot.notna().any():
        vol_tril = vol_plot / 1e12
        bar_colors = np.where(idx_plot.diff().fillna(0) >= 0, "rgba(239, 68, 68, 0.65)", "rgba(59, 130, 246, 0.65)")
        fig_cmp.add_trace(go.Bar(x=plot_df.index, y=vol_tril, name="거래대금 (조원)", marker=dict(color=bar_colors)), row=2, col=1)

    fig_cmp.update_layout(
        height=680,
        template="plotly_dark",
        hovermode="x unified",
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
        margin=dict(l=20, r=20, t=55, b=20),
    )
    fig_cmp.update_yaxes(title_text=f"{target_idx} 지수 (pt)", row=1, col=1, secondary_y=False)
    fig_cmp.update_yaxes(title_text="통합저점 지수 (역축, 0~100점)", range=[105, 0], autorange="reversed", row=1, col=1, secondary_y=True, showgrid=False)
    fig_cmp.update_yaxes(title_text="거래대금 (조원)", row=2, col=1)
    st.plotly_chart(fig_cmp, use_container_width=True)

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


def _render_short_tab():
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

    secret_kofia_key = _get_data_go_kr_key()
    secret_ecos_key = _get_short_ecos_api_key()
    secret_naver_id, secret_naver_secret = _get_naver_datalab_credentials()

    missing_keys = [
        name
        for name, val in [
            ("DATA_GO_KR_API_KEY", secret_kofia_key),
            ("BOK_ECOS_API_KEY", secret_ecos_key),
            ("NAVER_CLIENT_ID", secret_naver_id),
            ("NAVER_CLIENT_SECRET", secret_naver_secret),
        ]
        if not val
    ]
    if missing_keys:
        st.info(
            "App settings → Secrets에서 미등록된 키: "
            + ", ".join(f"`{k}`" for k in missing_keys)
            + " (해당 API는 폴백 또는 미조회 상태로 동작합니다.)"
        )

    with st.expander("⚙️ 분석 기간, 기준선 및 API 키 설정 (Secrets 우선)", expanded=False):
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
            api_key_input = st.text_input(
                "공공데이터포털 서비스 키 (임시 오버라이드)",
                value="",
                placeholder="Secrets: DATA_GO_KR_API_KEY",
                type="password",
            )
        with k2:
            ecos_key_input = st.text_input(
                "한국은행 ECOS 인증키 (임시 오버라이드)",
                value="",
                placeholder="Secrets: BOK_ECOS_API_KEY",
                type="password",
            )
        with k3:
            ecos_stat_input = st.text_input("ECOS 뉴스심리지수 통계표 코드 (AUTO=자동탐색)", value=DEFAULT_ECOS_NSI_STAT_CD)
        with k4:
            ecos_item_input = st.text_input("ECOS 항목코드", value=DEFAULT_ECOS_NSI_ITEM_CD)

        n1, n2, n3 = st.columns(3)
        with n1:
            naver_id_input = st.text_input(
                "네이버 데이터랩 Client ID (임시 오버라이드)",
                value="",
                placeholder="Secrets: NAVER_CLIENT_ID",
                type="password",
            )
        with n2:
            naver_secret_input = st.text_input(
                "네이버 데이터랩 Client Secret (임시 오버라이드)",
                value="",
                placeholder="Secrets: NAVER_CLIENT_SECRET",
                type="password",
            )
        with n3:
            search_kw_input = st.text_input("데이터랩 검색어 주제어", value="주식")

        if st.button("🔄 설정 적용 및 데이터 새로고침", key="panel_refresh_btn"):
            _trigger_refresh()

    active_api_key = _get_data_go_kr_key(api_key_input)
    active_ecos_key = _get_short_ecos_api_key(ecos_key_input)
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

    # 단기 탭 상단: 좌측 KOSPI 지수(+20/50/200일선), 우측 KOSDAQ 지수(+20/50/200일선)
    short_start_ts = pd.Timestamp(datetime.today() - timedelta(days=365 * lookback_years))
    short_end_ts = pd.Timestamp(datetime.today())
    kp_short_s = pd.to_numeric(full_df["KOSPI"], errors="coerce").dropna() if "KOSPI" in full_df.columns else pd.Series(dtype=float)
    kd_short_s = pd.to_numeric(full_df["KOSDAQ"], errors="coerce").dropna() if "KOSDAQ" in full_df.columns else pd.Series(dtype=float)
    _render_kospi_kosdaq_ma_section(
        kospi_daily=kp_short_s,
        kosdaq_daily=kd_short_s,
        start_ts=short_start_ts,
        end_ts=short_end_ts,
        key_prefix="short_kospi_kosdaq_ma",
    )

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

    fig.update_layout(height=720, template="plotly_dark", dragmode="zoom", hovermode="x unified", legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1), margin=dict(l=20, r=20, t=50, b=20))
    fig.update_xaxes(rangeslider=dict(visible=True, thickness=0.06, bgcolor="#1e293b"), row=2, col=1)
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




def render():
    st.markdown("## 📊 시장분석(단기·중기·장기)")
    tab_short, tab_medium, tab_long = st.tabs(["⚡ 단기", "📈 중기", "📉 장기"])

    with tab_short:
        _render_short_tab()

    with tab_medium:
        _render_medium_tab()

    with tab_long:
        _render_long_tab()


if __name__ == "__main__":
    st.set_page_config(page_title=MENU_NAME, layout="wide")
    render()
