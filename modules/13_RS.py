# modules/13_RS.py
from datetime import datetime
from io import BytesIO
from pathlib import Path
import re
import subprocess
import sys
from zoneinfo import ZoneInfo

import matplotlib.dates as mdates
import matplotlib.font_manager as fm
from matplotlib.backends.backend_pdf import PdfPages
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import requests
import streamlit as st
import yfinance as yf

# 사이드바 라디오 버튼에 표시될 메뉴명
MENU_NAME = "기업별 RS"
KST = ZoneInfo("Asia/Seoul")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Referer": "https://m.stock.naver.com/",
}

# 주식 단계 오름차순 정렬 우선순위
STAGE_SORT_ORDER: dict[str, int] = {
    "1단계 (바닥/기초)": 1,
    "2단계 (상승 국면)": 2,
    "3단계 (천장/횡보)": 3,
    "4단계 (하락 국면)": 4,
    "데이터 부족": 99,
}

# 단계별 시각 스타일 (라인 색상, 배경 음영 색상, 상단 약칭)
STAGE_VISUAL_STYLE: dict[str, dict[str, str]] = {
    "1단계 (바닥/기초)": {
        "line": "#10b981",
        "fill": "rgba(16, 185, 129, 0.10)",
        "pdf_fill": "#10b981",
        "short": "1단계 (S1)",
    },
    "2단계 (상승 국면)": {
        "line": "#22c55e",
        "fill": "rgba(34, 197, 94, 0.14)",
        "pdf_fill": "#22c55e",
        "short": "2단계 (S2)",
    },
    "3단계 (천장/횡보)": {
        "line": "#f59e0b",
        "fill": "rgba(245, 158, 11, 0.12)",
        "pdf_fill": "#f59e0b",
        "short": "3단계 (S3)",
    },
    "4단계 (하락 국면)": {
        "line": "#ef4444",
        "fill": "rgba(239, 68, 68, 0.12)",
        "pdf_fill": "#ef4444",
        "short": "4단계 (S4)",
    },
    "데이터 부족": {
        "line": "#94a3b8",
        "fill": "rgba(148, 163, 184, 0.08)",
        "pdf_fill": "#94a3b8",
        "short": "N/A",
    },
}

# KRX 목록 조회 실패 시 활용할 주요 한국 상장기업 폴백 목록
FALLBACK_KR_STOCKS: list[dict[str, str]] = [
    {"Code": "005930", "Name": "삼성전자", "Market": "KOSPI"},
    {"Code": "000660", "Name": "SK하이닉스", "Market": "KOSPI"},
    {"Code": "373220", "Name": "LG에너지솔루션", "Market": "KOSPI"},
    {"Code": "207940", "Name": "삼성바이오로직스", "Market": "KOSPI"},
    {"Code": "005380", "Name": "현대차", "Market": "KOSPI"},
    {"Code": "000270", "Name": "기아", "Market": "KOSPI"},
    {"Code": "068270", "Name": "셀트리온", "Market": "KOSPI"},
    {"Code": "035420", "Name": "NAVER", "Market": "KOSPI"},
    {"Code": "035720", "Name": "카카오", "Market": "KOSPI"},
    {"Code": "012450", "Name": "한화에어로스페이스", "Market": "KOSPI"},
    {"Code": "042660", "Name": "한화오션", "Market": "KOSPI"},
    {"Code": "009540", "Name": "HD한국조선해양", "Market": "KOSPI"},
    {"Code": "267260", "Name": "HD현대일렉트릭", "Market": "KOSPI"},
    {"Code": "042700", "Name": "한미반도체", "Market": "KOSPI"},
    {"Code": "007660", "Name": "이수페타시스", "Market": "KOSPI"},
    {"Code": "222800", "Name": "심텍", "Market": "KOSDAQ"},
    {"Code": "353200", "Name": "대덕전자", "Market": "KOSPI"},
    {"Code": "196170", "Name": "알테오젠", "Market": "KOSDAQ"},
    {"Code": "277810", "Name": "레인보우로보틱스", "Market": "KOSDAQ"},
    {"Code": "058470", "Name": "리노공업", "Market": "KOSDAQ"},
    {"Code": "039030", "Name": "이오테크닉스", "Market": "KOSDAQ"},
]


@st.cache_data(ttl=86400, show_spinner=False)
def _load_krx_listing() -> pd.DataFrame:
    """KRX 전체 상장종목(KOSPI/KOSDAQ/KOSDAQ GLOBAL 등) 마스터 로드"""
    try:
        import FinanceDataReader as fdr

        df = fdr.StockListing("KRX")
        if isinstance(df, pd.DataFrame) and not df.empty:
            cols = {c.lower(): c for c in df.columns}
            code_col = cols.get("code") or cols.get("symbol")
            name_col = cols.get("name")
            market_col = cols.get("market")
            if code_col and name_col:
                out = pd.DataFrame({
                    "Code": df[code_col].astype(str).str.strip().str.zfill(6),
                    "Name": df[name_col].astype(str).str.strip(),
                    "Market": df[market_col].astype(str).str.strip() if market_col else "KRX",
                })
                out = out[out["Code"].str.len() == 6].drop_duplicates(subset=["Code"])
                return out.reset_index(drop=True)
    except Exception:
        pass

    return pd.DataFrame(FALLBACK_KR_STOCKS)


def _normalize_market_label(raw_market: str) -> str:
    """시장 구분 문자열을 KOSDAQ / KOSPI / KRX 형태로 정규화"""
    m = (raw_market or "").strip().upper()
    if "KOSDAQ" in m or m in {"KQ", "KOSDAQ GLOBAL"}:
        return "KOSDAQ GLOBAL" if "GLOBAL" in m else "KOSDAQ"
    if "KOSPI" in m or m in {"KS", "STK", "유가증권"}:
        return "KOSPI"
    return raw_market.strip() if raw_market else "KRX"


def _is_kosdaq_market(market: str) -> bool:
    """KOSDAQ 또는 KOSDAQ GLOBAL 여부 판별"""
    m = (market or "").strip().upper()
    return "KOSDAQ" in m or m == "KQ"


def _search_naver_stock_code(query: str) -> tuple[str, str, str] | None:
    """네이버 자동완성 API로 상장기업명/종목코드 검색"""
    q = (query or "").strip()
    if not q:
        return None
    url = "https://ac.stock.naver.com/ac"
    params = {"q": q, "target": "stock"}
    try:
        resp = requests.get(url, params=params, headers=HEADERS, timeout=4)
        resp.raise_for_status()
        data = resp.json()
        items = data.get("items") if isinstance(data, dict) else None
        if isinstance(items, list) and items:
            for it in items:
                code = str(it.get("code", "")).strip().upper()
                name = str(it.get("name", "")).strip()
                mkt = str(it.get("typeCode", "") or it.get("market", "")).strip()
                if len(code) == 6 and code.isalnum() and name:
                    return code, name, _normalize_market_label(mkt)
    except Exception:
        pass
    return None


def _resolve_company(query: str, listing_df: pd.DataFrame) -> tuple[str, str, str] | None:
    """입력된 기업명 또는 6자리 종목코드로 (종목코드, 기업명, 시장구분) 반환"""
    q = (query or "").strip()
    if not q:
        return None

    if not listing_df.empty:
        exact_name = listing_df[listing_df["Name"] == q]
        if not exact_name.empty:
            row = exact_name.iloc[0]
            return str(row["Code"]), str(row["Name"]), _normalize_market_label(str(row["Market"]))

        exact_code = listing_df[listing_df["Code"] == q.zfill(6)]
        if not exact_code.empty:
            row = exact_code.iloc[0]
            return str(row["Code"]), str(row["Name"]), _normalize_market_label(str(row["Market"]))

        partial = listing_df[
            listing_df["Name"].str.contains(q, case=False, na=False, regex=False)
        ]
        if not partial.empty:
            row = partial.iloc[0]
            return str(row["Code"]), str(row["Name"]), _normalize_market_label(str(row["Market"]))

    naver_found = _search_naver_stock_code(q)
    if naver_found:
        return naver_found

    cleaned = q.split(".")[0].strip().upper()
    if len(cleaned) == 6 and cleaned.isalnum():
        return cleaned, q, "KRX"

    return None


def _parse_company_queries(raw_text: str) -> list[str]:
    """쉼표(,), 줄바꿈(\n), 세미콜론(;)으로 구분된 여러 기업명 입력 파싱"""
    if not raw_text:
        return []
    tokens = re.split(r"[,;\n\r]+", raw_text)
    cleaned: list[str] = []
    for tok in tokens:
        t = tok.strip()
        if t and t not in cleaned:
            cleaned.append(t)
    return cleaned


@st.cache_data(ttl=1800, show_spinner=False)
def _fetch_index_2y(fdr_symbol: str, yf_symbol: str) -> pd.Series:
    """지수(KOSPI/KOSDAQ) 일봉 종가 조회"""
    try:
        import FinanceDataReader as fdr

        idx_df = fdr.DataReader(fdr_symbol)
        if isinstance(idx_df, pd.DataFrame) and not idx_df.empty and "Close" in idx_df.columns:
            idx_df.index = pd.to_datetime(idx_df.index)
            idx_df = idx_df.loc[~idx_df.index.duplicated(keep="last")].sort_index()
            cutoff = idx_df.index.max() - pd.DateOffset(years=3, months=2)
            s = pd.to_numeric(idx_df.loc[idx_df.index >= cutoff, "Close"], errors="coerce").dropna()
            if len(s) >= 30:
                return s
    except Exception:
        pass

    try:
        yf_df = yf.download(yf_symbol, period="3y", auto_adjust=True, progress=False)
        if isinstance(yf_df, pd.DataFrame) and not yf_df.empty:
            if isinstance(yf_df.columns, pd.MultiIndex):
                yf_df.columns = yf_df.columns.get_level_values(0)
            yf_df.index = pd.to_datetime(yf_df.index)
            yf_df = yf_df.loc[~yf_df.index.duplicated(keep="last")].sort_index()
            if "Close" in yf_df.columns:
                s = pd.to_numeric(yf_df["Close"], errors="coerce").dropna()
                if not s.empty:
                    return s
    except Exception:
        pass

    return pd.Series(dtype=float)


@st.cache_data(ttl=1800, show_spinner=False)
def _fetch_kospi_2y() -> pd.Series:
    """코스피(^KS11) 일봉 종가 조회"""
    return _fetch_index_2y("KS11", "^KS11")


@st.cache_data(ttl=1800, show_spinner=False)
def _fetch_kosdaq_2y() -> pd.Series:
    """코스닥(^KQ11) 일봉 종가 조회"""
    return _fetch_index_2y("KQ11", "^KQ11")


@st.cache_data(ttl=1800, show_spinner=False)
def _fetch_stock_ohlcv_2y(code: str, market: str) -> pd.DataFrame:
    """개별 한국 상장종목 최근 3년 일봉 종가 및 거래량 조회"""
    df = pd.DataFrame()
    try:
        import FinanceDataReader as fdr

        fdr_df = fdr.DataReader(code)
        if isinstance(fdr_df, pd.DataFrame) and not fdr_df.empty and "Close" in fdr_df.columns:
            df = fdr_df.copy()
    except Exception:
        pass

    if df.empty:
        suffixes = [".KS", ".KQ"]
        if _is_kosdaq_market(market):
            suffixes = [".KQ", ".KS"]

        for sfx in suffixes:
            try:
                yf_df = yf.download(f"{code}{sfx}", period="3y", auto_adjust=True, progress=False)
                if isinstance(yf_df, pd.DataFrame) and not yf_df.empty:
                    if isinstance(yf_df.columns, pd.MultiIndex):
                        yf_df.columns = yf_df.columns.get_level_values(0)
                    if "Close" in yf_df.columns:
                        df = yf_df.copy()
                        break
            except Exception:
                continue

    if df.empty or "Close" not in df.columns:
        return pd.DataFrame(columns=["Close", "Volume"])

    df.index = pd.to_datetime(df.index)
    df = df.loc[~df.index.duplicated(keep="last")].sort_index()
    cutoff = df.index.max() - pd.DateOffset(years=3, months=2)
    sub = df.loc[df.index >= cutoff].copy()

    close_s = pd.to_numeric(sub["Close"], errors="coerce")
    vol_s = (
        pd.to_numeric(sub["Volume"], errors="coerce").fillna(0.0)
        if "Volume" in sub.columns
        else pd.Series(0.0, index=sub.index)
    )
    out = pd.DataFrame({"Close": close_s, "Volume": vol_s}).dropna(subset=["Close"])
    return out


def _compute_mansfield_rs(s_weekly: pd.Series, bench_daily: pd.Series) -> tuple[pd.Series, pd.Series]:
    """
    Mansfield Relative Strength (MRS) 계산 (주봉 W-FRI 기준):
    1) RS_Ratio = 종목 주봉 종가 / 벤치마크(KOSPI 또는 KOSDAQ) 주봉 종가
    2) MRS(%) = ((RS_Ratio / SMA(RS_Ratio, 52)) - 1.0) * 100.0
    """
    s_clean = pd.to_numeric(s_weekly, errors="coerce").ffill().bfill()
    if bench_daily is None or bench_daily.empty:
        zeros = pd.Series(0.0, index=s_weekly.index, dtype=float)
        ones = pd.Series(1.0, index=s_weekly.index, dtype=float)
        return zeros, ones

    b_clean = pd.to_numeric(bench_daily, errors="coerce").ffill().bfill()
    bench_weekly = b_clean.resample("W-FRI").last().ffill().bfill()
    bench_weekly = bench_weekly.reindex(s_weekly.index).ffill().bfill()

    rs_ratio = s_clean / bench_weekly.replace(0.0, np.nan)
    rs_ratio = rs_ratio.replace([np.inf, -np.inf], np.nan).ffill().bfill()

    rs_ma52 = rs_ratio.rolling(window=52, min_periods=12).mean()
    mrs = ((rs_ratio / rs_ma52.replace(0.0, np.nan)) - 1.0) * 100.0
    mrs = (
        mrs.replace([np.inf, -np.inf], np.nan)
        .interpolate(method="linear", limit_direction="both")
        .fillna(0.0)
    )

    t_1w = s_clean.pct_change(1)
    b_1w = bench_weekly.pct_change(1)
    denom = np.where(b_1w.abs() >= 1e-5, b_1w, np.where(b_1w >= 0, 1e-5, -1e-5))
    rs_1w_ratio = pd.Series(t_1w.to_numpy(dtype=float) / denom, index=s_weekly.index, dtype=float)
    rs_1w_ratio = (
        rs_1w_ratio.replace([np.inf, -np.inf], np.nan)
        .interpolate(method="linear", limit_direction="both")
        .fillna(1.0)
    )

    return mrs, rs_1w_ratio


def _compute_daily_mansfield_rs(s_daily: pd.Series, bench_daily: pd.Series) -> tuple[pd.Series, pd.Series]:
    """
    일봉 기준 Mansfield Relative Strength (MRS) 계산:
    1) RS_Ratio = 종목 일봉 종가 / 벤치마크(KOSPI 또는 KOSDAQ) 일봉 종가
    2) MRS(%) = ((RS_Ratio / SMA(RS_Ratio, 200)) - 1.0) * 100.0
    """
    s_clean = pd.to_numeric(s_daily, errors="coerce").ffill().bfill()
    if bench_daily is None or bench_daily.empty:
        zeros = pd.Series(0.0, index=s_daily.index, dtype=float)
        ones = pd.Series(1.0, index=s_daily.index, dtype=float)
        return zeros, ones

    b_clean = pd.to_numeric(bench_daily, errors="coerce").ffill().bfill()
    b_aligned = b_clean.reindex(s_clean.index).ffill().bfill()

    rs_ratio = s_clean / b_aligned.replace(0.0, np.nan)
    rs_ratio = rs_ratio.replace([np.inf, -np.inf], np.nan).ffill().bfill()

    rs_ma200 = rs_ratio.rolling(window=200, min_periods=40).mean()
    mrs = ((rs_ratio / rs_ma200.replace(0.0, np.nan)) - 1.0) * 100.0
    mrs = (
        mrs.replace([np.inf, -np.inf], np.nan)
        .interpolate(method="linear", limit_direction="both")
        .fillna(0.0)
    )

    t_1d = s_clean.pct_change(1)
    b_1d = b_aligned.pct_change(1)
    denom = np.where(b_1d.abs() >= 1e-5, b_1d, np.where(b_1d >= 0, 1e-5, -1e-5))
    rs_1d_ratio = pd.Series(t_1d.to_numpy(dtype=float) / denom, index=s_clean.index, dtype=float)
    rs_1d_ratio = (
        rs_1d_ratio.replace([np.inf, -np.inf], np.nan)
        .interpolate(method="linear", limit_direction="both")
        .fillna(1.0)
    )

    return mrs, rs_1d_ratio


def _classify_stage_sequence(
    series_close: pd.Series, ma_line: pd.Series, slope_lookback: int = 4, slope_threshold: float = 0.15
) -> list[str]:
    """
    스탠 와인스타인 4단계 순환 논리에 따른 시계열 단계 판별:
    - 명확한 상승 추세(주가 >= 이평선 & 이평선 기울기 상승) -> 2단계 (상승 국면)
    - 명확한 하락 추세(주가 < 이평선 & 이평선 기울기 하락) -> 4단계 (하락 국면)
    - 이평선이 평평해지거나 주가가 이평선 부근에서 횡보하는 구간:
      * 직전 추세가 2단계(상승)였으면 -> 3단계 (천장/횡보)
      * 직전 추세가 4단계(하락)였으면 -> 1단계 (바닥/기초)
    """
    stages: list[str] = []
    closes = series_close.to_numpy(dtype=float)
    mas = ma_line.to_numpy(dtype=float)
    prev_trend: str | None = None

    for i in range(len(series_close)):
        c_val = closes[i]
        m_val = mas[i]
        prev_idx = max(0, i - slope_lookback)
        prev_m = mas[prev_idx]

        if not (np.isfinite(c_val) and np.isfinite(m_val) and np.isfinite(prev_m)) or m_val <= 0:
            stages.append("데이터 부족")
            continue

        ma_slope_pct = ((m_val - prev_m) / prev_m * 100.0) if prev_m > 0 else 0.0

        if c_val >= m_val and ma_slope_pct > slope_threshold:
            stage = "2단계 (상승 국면)"
            prev_trend = "2단계"
        elif c_val < m_val and ma_slope_pct < -slope_threshold:
            stage = "4단계 (하락 국면)"
            prev_trend = "4단계"
        else:
            if prev_trend == "2단계":
                stage = "3단계 (천장/횡보)"
            elif prev_trend == "4단계":
                stage = "1단계 (바닥/기초)"
            else:
                stage = "3단계 (천장/횡보)" if c_val >= m_val else "1단계 (바닥/기초)"

        stages.append(stage)

    return stages


def _build_stage_blocks(series_close: pd.Series, stages: list[str]) -> list[dict]:
    """연속된 동일 단계 구간(블록) 목록 생성"""
    blocks: list[dict] = []
    if len(series_close) == 0 or not stages:
        return blocks

    start_idx = 0
    cur_stage = stages[0]
    for i in range(1, len(stages)):
        if stages[i] != cur_stage:
            blocks.append({
                "stage": cur_stage,
                "start_idx": start_idx,
                "end_idx": i - 1,
                "start_date": series_close.index[start_idx],
                "end_date": series_close.index[i - 1],
            })
            start_idx = i
            cur_stage = stages[i]

    blocks.append({
        "stage": cur_stage,
        "start_idx": start_idx,
        "end_idx": len(series_close) - 1,
        "start_date": series_close.index[start_idx],
        "end_date": series_close.index[len(series_close) - 1],
    })
    return blocks


def _compute_stage_series_and_blocks(
    series_close: pd.Series,
    ma_line: pd.Series,
    slope_lookback: int = 4,
    slope_threshold: float = 0.15,
) -> tuple[pd.Series, list[dict]]:
    """시계열의 단계 시리즈와 연속된 동일 단계 구간(블록) 목록 생성"""
    stages = _classify_stage_sequence(
        series_close,
        ma_line,
        slope_lookback=slope_lookback,
        slope_threshold=slope_threshold,
    )
    stage_series = pd.Series(stages, index=series_close.index, dtype=str)
    blocks = _build_stage_blocks(series_close, stages)
    return stage_series, blocks


def _evaluate_latest_breakout(
    s_series: pd.Series, ma_line: pd.Series, vol_series: pd.Series, lookback: int = 4
) -> tuple[bool, float, bool]:
    """
    가장 최근 봉 기준 Breakout(돌파) 조건 판별:
    1) 최근 거래량이 직전 N봉 평균 거래량의 2배 이상
    2) 이동평균선을 상향 돌파(직전 봉 종가 <= 직전 이평선 & 최근 봉 종가 >= 최근 이평선)
    반환: (is_breakout, vol_ratio_vs_prior, crossed_ma)
    """
    if len(s_series) < 2 or vol_series.empty:
        return False, 0.0, False

    curr_close = float(s_series.iloc[-1])
    prev_close = float(s_series.iloc[-2])

    curr_ma = float(ma_line.iloc[-1]) if pd.notna(ma_line.iloc[-1]) else np.nan
    prev_ma = float(ma_line.iloc[-2]) if pd.notna(ma_line.iloc[-2]) else np.nan
    crossed_ma = bool(
        np.isfinite(curr_ma)
        and np.isfinite(prev_ma)
        and prev_close <= prev_ma
        and curr_close >= curr_ma
    )

    curr_vol = float(vol_series.iloc[-1])
    prior_vol = vol_series.iloc[-(lookback + 1) : -1] if len(vol_series) >= (lookback + 1) else vol_series.iloc[:-1]
    avg_prior_vol = float(prior_vol.mean()) if not prior_vol.empty else 0.0
    vol_ratio = (curr_vol / avg_prior_vol) if avg_prior_vol > 0 else 0.0
    vol_2x = bool(vol_ratio >= 2.0)

    return bool(vol_2x and crossed_ma), float(vol_ratio), crossed_ma


def _scan_recent_daily_breakouts(
    s_daily: pd.Series, ma200: pd.Series, d_vol: pd.Series, window_days: int = 5, vol_lookback: int = 20
) -> dict:
    """
    최근 1주일(기본 5영업일) 동안 하루라도 일봉 돌파 기준을 충족했는지 검사합니다.
    - 정석 상향 돌파: 직전일 종가 <= 직전일 200일선 이고 당일 종가 >= 당일 200일선 + 거래량 2배 이상
    - 추세/급등 돌파: 당일 종가 >= 당일 200일선(상승추세 위 위치)이고 거래량 2배 이상 + 당일 상승 마감(종가 >= 직전일 종가)
    """
    n = len(s_daily)
    if n < 2 or d_vol.empty:
        return {
            "is_breakout": False,
            "breakout_dates": [],
            "latest_breakout_date": None,
            "latest_breakout_date_str": None,
            "latest_breakout_price": None,
            "latest_breakout_type": None,
            "max_vol_ratio": 0.0,
            "latest_vol_ratio": 0.0,
        }

    start_pos = max(1, n - window_days)
    hits: list[dict] = []

    for pos in range(start_pos, n):
        curr_close = float(s_daily.iloc[pos])
        prev_close = float(s_daily.iloc[pos - 1])
        curr_ma = float(ma200.iloc[pos]) if pd.notna(ma200.iloc[pos]) else np.nan
        prev_ma = float(ma200.iloc[pos - 1]) if pd.notna(ma200.iloc[pos - 1]) else np.nan

        crossed_ma = bool(
            np.isfinite(curr_ma)
            and np.isfinite(prev_ma)
            and prev_close <= prev_ma
            and curr_close >= curr_ma
        )
        above_ma_surge = bool(
            np.isfinite(curr_ma)
            and curr_close >= curr_ma
            and curr_close >= prev_close
        )

        curr_vol = float(d_vol.iloc[pos])
        prior_start = max(0, pos - vol_lookback)
        prior_vol = d_vol.iloc[prior_start:pos]
        avg_prior_vol = float(prior_vol.mean()) if not prior_vol.empty else 0.0
        vol_ratio = (curr_vol / avg_prior_vol) if avg_prior_vol > 0 else 0.0
        vol_2x = bool(vol_ratio >= 2.0)

        if vol_2x and (crossed_ma or above_ma_surge):
            dt_obj = pd.Timestamp(s_daily.index[pos])
            brk_type = "상향돌파" if crossed_ma else "200일선위 대량돌파"
            hits.append({
                "date": dt_obj,
                "date_str": dt_obj.strftime("%Y-%m-%d"),
                "price": curr_close,
                "vol_ratio": float(vol_ratio),
                "brk_type": brk_type,
            })

    if not hits:
        curr_vol = float(d_vol.iloc[-1])
        prior_vol = d_vol.iloc[-(vol_lookback + 1) : -1] if n >= (vol_lookback + 1) else d_vol.iloc[:-1]
        avg_prior_vol = float(prior_vol.mean()) if not prior_vol.empty else 0.0
        latest_ratio = (curr_vol / avg_prior_vol) if avg_prior_vol > 0 else 0.0
        return {
            "is_breakout": False,
            "breakout_dates": [],
            "latest_breakout_date": None,
            "latest_breakout_date_str": None,
            "latest_breakout_price": None,
            "latest_breakout_type": None,
            "max_vol_ratio": 0.0,
            "latest_vol_ratio": float(latest_ratio),
        }

    latest_hit = hits[-1]
    max_ratio = max(h["vol_ratio"] for h in hits)
    return {
        "is_breakout": True,
        "breakout_dates": [h["date_str"] for h in hits],
        "latest_breakout_date": latest_hit["date"],
        "latest_breakout_date_str": latest_hit["date_str"],
        "latest_breakout_price": latest_hit["price"],
        "latest_breakout_type": latest_hit["brk_type"],
        "max_vol_ratio": float(max_ratio),
        "latest_vol_ratio": float(latest_hit["vol_ratio"]),
    }


def _prepare_daily_200ma_payload(
    s_daily_full: pd.Series,
    v_daily_full: pd.Series,
    bench_daily_full: pd.Series,
    bench_label: str,
) -> dict | None:
    """일봉 200일 이동평균선 기준 차트 페이로드 생성 (최근 1주일 내 돌파 시 시기 표기)"""
    if len(s_daily_full) < 20:
        return None

    d_vol_ma20_full = v_daily_full.shift(1).rolling(window=20, min_periods=1).mean()
    ma200_full = s_daily_full.rolling(window=200, min_periods=40).mean()
    mrs_full, rs_1d_full = _compute_daily_mansfield_rs(s_daily_full, bench_daily_full)
    stage_full, _ = _compute_stage_series_and_blocks(
        s_daily_full, ma200_full, slope_lookback=20, slope_threshold=0.25
    )

    chart_cutoff = s_daily_full.index.max() - pd.DateOffset(years=2)
    mask_2y = s_daily_full.index >= chart_cutoff
    if mask_2y.sum() < 20:
        mask_2y = pd.Series(True, index=s_daily_full.index)

    s_daily = s_daily_full.loc[mask_2y]
    d_vol = v_daily_full.loc[mask_2y]
    d_vol_ma20 = d_vol_ma20_full.loc[mask_2y]
    ma200 = ma200_full.loc[mask_2y]
    mrs = mrs_full.loc[mask_2y]
    rs_1d = rs_1d_full.loc[mask_2y]
    stage_series = stage_full.loc[mask_2y]
    stage_blocks = _build_stage_blocks(s_daily, stage_series.tolist())

    curr_stage = str(stage_series.iloc[-1]) if not stage_series.empty else "데이터 부족"
    stage_color = STAGE_VISUAL_STYLE.get(curr_stage, STAGE_VISUAL_STYLE["데이터 부족"])["line"]
    curr_price = float(s_daily.iloc[-1])
    curr_ma200 = float(ma200.dropna().iloc[-1]) if not ma200.dropna().empty else np.nan
    curr_mrs = float(mrs.iloc[-1]) if not mrs.empty else np.nan
    curr_rs_1d = float(rs_1d.iloc[-1]) if not rs_1d.empty else np.nan
    dist_pct = ((curr_price - curr_ma200) / curr_ma200 * 100.0) if (np.isfinite(curr_ma200) and curr_ma200 > 0) else 0.0

    brk_info = _scan_recent_daily_breakouts(s_daily, ma200, d_vol, window_days=5, vol_lookback=20)
    is_breakout = bool(brk_info["is_breakout"])
    vol_ratio_20d = float(brk_info["max_vol_ratio"]) if is_breakout else float(brk_info["latest_vol_ratio"])

    return {
        "timeframe": "daily",
        "ma_label": "200일 이동평균선",
        "ma_short_label": "200일선",
        "vol_ma_label": "20일 평균 거래량",
        "vol_ratio_label": "거래량(20일평균비)",
        "rs_1p_label": "1일 등락률 비율",
        "min_block_span": 15,
        "stage": curr_stage,
        "stage_color": stage_color,
        "benchmark": bench_label,
        "curr_price": curr_price,
        "curr_ma": curr_ma200,
        "curr_rs": curr_mrs,
        "curr_rs_1p": curr_rs_1d,
        "dist_pct": dist_pct,
        "is_breakout": is_breakout,
        "breakout_dates": brk_info["breakout_dates"],
        "latest_breakout_date": brk_info["latest_breakout_date"],
        "latest_breakout_date_str": brk_info.get("latest_breakout_date_str"),
        "latest_breakout_price": brk_info["latest_breakout_price"],
        "latest_breakout_type": brk_info.get("latest_breakout_type"),
        "vol_ratio": vol_ratio_20d,
        "close": s_daily,
        "vol": d_vol,
        "vol_ma": d_vol_ma20,
        "ma": ma200,
        "rs": mrs,
        "rs_1p": rs_1d,
        "stage_series": stage_series,
        "stage_blocks": stage_blocks,
    }


def _prepare_company_item(
    code: str,
    name: str,
    market: str,
    ohlcv_df: pd.DataFrame,
    kospi_daily: pd.Series,
    kosdaq_daily: pd.Series,
) -> dict | None:
    """개별 기업의 주봉(30주선) 및 일봉(200일선) 데이터, Mansfield RS, Breakout 판별 생성"""
    if ohlcv_df.empty or len(ohlcv_df) < 30 or "Close" not in ohlcv_df.columns:
        return None

    s_daily_full = pd.to_numeric(ohlcv_df["Close"], errors="coerce").dropna()
    if len(s_daily_full) < 30:
        return None

    v_daily_full = (
        pd.to_numeric(ohlcv_df["Volume"], errors="coerce").reindex(s_daily_full.index).fillna(0.0)
        if "Volume" in ohlcv_df.columns
        else pd.Series(0.0, index=s_daily_full.index)
    )

    s_weekly_full = s_daily_full.resample("W-FRI").last().dropna()
    if len(s_weekly_full) < 10:
        return None

    w_vol_full = v_daily_full.resample("W-FRI").sum().reindex(s_weekly_full.index).fillna(0.0)
    w_vol_ma4_full = w_vol_full.shift(1).rolling(window=4, min_periods=1).mean()

    norm_market = _normalize_market_label(market)
    use_kosdaq = _is_kosdaq_market(norm_market)
    bench_daily = kosdaq_daily if use_kosdaq else kospi_daily
    bench_label = "KOSDAQ" if use_kosdaq else "KOSPI"

    ma30_full = s_weekly_full.rolling(window=30, min_periods=10).mean()
    mrs_full, rs_1w_full = _compute_mansfield_rs(s_weekly_full, bench_daily)
    stage_full, _ = _compute_stage_series_and_blocks(s_weekly_full, ma30_full)

    chart_cutoff = s_weekly_full.index.max() - pd.DateOffset(years=2)
    mask_2y = s_weekly_full.index >= chart_cutoff
    if mask_2y.sum() < 8:
        mask_2y = pd.Series(True, index=s_weekly_full.index)

    s_weekly = s_weekly_full.loc[mask_2y]
    w_vol = w_vol_full.loc[mask_2y]
    w_vol_ma4 = w_vol_ma4_full.loc[mask_2y]
    ma30 = ma30_full.loc[mask_2y]
    mrs = mrs_full.loc[mask_2y]
    rs_1w = rs_1w_full.loc[mask_2y]
    stage_series = stage_full.loc[mask_2y]
    stage_blocks = _build_stage_blocks(s_weekly, stage_series.tolist())

    curr_stage = str(stage_series.iloc[-1]) if not stage_series.empty else "데이터 부족"
    stage_order = STAGE_SORT_ORDER.get(curr_stage, 99)
    stage_color = STAGE_VISUAL_STYLE.get(curr_stage, STAGE_VISUAL_STYLE["데이터 부족"])["line"]

    curr_price = float(s_weekly.iloc[-1])
    curr_vol = float(w_vol.iloc[-1]) if not w_vol.empty else 0.0
    curr_ma30 = float(ma30.dropna().iloc[-1]) if not ma30.dropna().empty else np.nan
    curr_mrs = float(mrs.iloc[-1]) if not mrs.empty else np.nan
    curr_rs_1w = float(rs_1w.iloc[-1]) if not rs_1w.empty else np.nan
    dist_pct = ((curr_price - curr_ma30) / curr_ma30 * 100.0) if (np.isfinite(curr_ma30) and curr_ma30 > 0) else 0.0

    is_breakout, vol_ratio_4w, crossed_ma30 = _evaluate_latest_breakout(s_weekly, ma30, w_vol, lookback=4)

    daily_200ma = _prepare_daily_200ma_payload(
        s_daily_full=s_daily_full,
        v_daily_full=v_daily_full,
        bench_daily_full=bench_daily,
        bench_label=bench_label,
    )

    return {
        "code": code,
        "name": name,
        "market": norm_market,
        "benchmark": bench_label,
        "stage": curr_stage,
        "stage_order": stage_order,
        "stage_color": stage_color,
        "curr_price": curr_price,
        "curr_vol": curr_vol,
        "curr_ma30": curr_ma30,
        "curr_rs": curr_mrs,
        "curr_rs_1w": curr_rs_1w,
        "dist_pct": dist_pct,
        "is_breakout": is_breakout,
        "vol_ratio_4w": vol_ratio_4w,
        "crossed_ma30": crossed_ma30,
        "weekly_close": s_weekly,
        "weekly_vol": w_vol,
        "weekly_vol_ma4": w_vol_ma4,
        "ma30": ma30,
        "rs": mrs,
        "rs_1w": rs_1w,
        "stage_series": stage_series,
        "stage_blocks": stage_blocks,
        "daily_200ma": daily_200ma,
    }


def _render_company_header(item: dict, override_payload: dict | None = None) -> None:
    """개별 기업 카드 상단 헤더 배너 렌더링 (한 줄 HTML로 마크다운 파싱 오류 방지)"""
    safe_name = item["name"].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    safe_mkt = item["market"].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    safe_bench = item["benchmark"].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    if override_payload is not None:
        safe_stage = str(override_payload["stage"]).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        stage_color = override_payload["stage_color"]
        show_breakout = bool(override_payload.get("is_breakout", False))
        brk_date_str = str(override_payload.get("latest_breakout_date_str") or "").strip()
        brk_text = f"돌파 ({brk_date_str})" if brk_date_str else "돌파"
        tf_badge = (
            '<span style="background-color: #0284c7; color: #ffffff; padding: 2px 7px; '
            'border-radius: 10px; font-size: 11px; font-weight: 700; flex-shrink: 0; '
            'margin-left: 6px;">일봉 · 200일선</span>'
        )
    else:
        safe_stage = item["stage"].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        stage_color = item["stage_color"]
        show_breakout = bool(item.get("is_breakout", False))
        brk_text = "돌파"
        tf_badge = ""

    breakout_badge = (
        f'<span style="background-color: #f59e0b; color: #0f172a; padding: 2px 8px; '
        f'border-radius: 10px; font-size: 11px; font-weight: 800; flex-shrink: 0; '
        f'margin-left: 8px;">{brk_text}</span>'
        if show_breakout
        else ""
    )

    html = (
        f'<div style="display: flex; justify-content: space-between; align-items: center; '
        f'background-color: #1e293b; border-left: 5px solid {stage_color}; padding: 9px 14px; '
        f'border-radius: 8px; margin-bottom: 6px;">'
        f'<div style="display: flex; align-items: center; flex-wrap: wrap;">'
        f'<span style="color: #f8fafc; font-weight: 700; font-size: 14px;">'
        f"[{safe_mkt} · vs {safe_bench}] {safe_name} ({item['code']})</span>"
        f"{tf_badge}{breakout_badge}</div>"
        f'<span style="background-color: {stage_color}; color: #ffffff; padding: 2px 10px; '
        f'border-radius: 12px; font-size: 12px; font-weight: 700; flex-shrink: 0; '
        f'margin-left: 8px;">{safe_stage}</span></div>'
    )
    st.markdown(html, unsafe_allow_html=True)


def _build_plotly_chart(item: dict, daily_payload: dict | None = None) -> go.Figure:
    """
    daily_payload가 None이면 주봉(30주선) 차트,
    daily_payload가 주어지면 일봉(200일선, 최근 1주일 내 돌파 시 시기 표기) 차트를 생성합니다.
    """
    is_daily = daily_payload is not None
    brk_dates_list: list[str] = []
    brk_dt_marker = None
    brk_px_marker = None
    brk_date_str = ""
    brk_type_str = ""

    if is_daily:
        s_close: pd.Series = daily_payload["close"]
        vol_s: pd.Series = daily_payload["vol"]
        vol_ma_s: pd.Series = daily_payload["vol_ma"]
        ma_line: pd.Series = daily_payload["ma"]
        mrs_trend: pd.Series = daily_payload["rs"]
        rs_1p: pd.Series = daily_payload["rs_1p"]
        bench_label: str = str(daily_payload["benchmark"])
        stage_series: pd.Series = daily_payload["stage_series"]
        stage_blocks: list[dict] = daily_payload["stage_blocks"]
        is_breakout: bool = bool(daily_payload.get("is_breakout", False))
        brk_dates_list = list(daily_payload.get("breakout_dates") or [])
        brk_date_str = str(daily_payload.get("latest_breakout_date_str") or "")
        brk_dt_marker = daily_payload.get("latest_breakout_date")
        brk_px_marker = daily_payload.get("latest_breakout_price")
        brk_type_str = str(daily_payload.get("latest_breakout_type") or "")
        ma_name = daily_payload["ma_label"]
        ma_short = daily_payload["ma_short_label"]
        vol_ma_name = daily_payload["vol_ma_label"]
        vol_ratio_lbl = daily_payload["vol_ratio_label"]
        rs_1p_lbl = daily_payload["rs_1p_label"]
        min_span = int(daily_payload.get("min_block_span", 15))
        curr_px = float(daily_payload["curr_price"])
        curr_ma = float(daily_payload["curr_ma"])
        curr_mrs = float(daily_payload["curr_rs"])
        curr_rs_1p = float(daily_payload["curr_rs_1p"])
        dist_pct = float(daily_payload["dist_pct"])
        vol_ratio = float(daily_payload.get("vol_ratio", 0.0))
        price_unit_lbl = "일봉 종가"
        vol_unit_lbl = "일봉 거래량"
        chart_title_suffix = " · 일봉 (200일선)"
    else:
        s_close = item["weekly_close"]
        vol_s = item.get("weekly_vol", pd.Series(0.0, index=s_close.index))
        vol_ma_s = item.get("weekly_vol_ma4", pd.Series(0.0, index=s_close.index))
        ma_line = item["ma30"]
        mrs_trend = item["rs"]
        rs_1p = item.get("rs_1w", pd.Series(1.0, index=s_close.index))
        bench_label = str(item.get("benchmark", "KOSPI"))
        stage_series = item.get("stage_series", pd.Series("데이터 부족", index=s_close.index))
        stage_blocks = item.get("stage_blocks", [])
        is_breakout = bool(item.get("is_breakout", False))
        ma_name = "30주 이동평균선"
        ma_short = "30주선"
        vol_ma_name = "4주 평균 거래량"
        vol_ratio_lbl = "거래량(4주평균비)"
        rs_1p_lbl = "1주 등락률 비율"
        min_span = 4
        curr_px = float(item["curr_price"])
        curr_ma = float(item["curr_ma30"])
        curr_mrs = float(item["curr_rs"])
        curr_rs_1p = float(item.get("curr_rs_1w", np.nan))
        dist_pct = float(item["dist_pct"])
        vol_ratio = float(item.get("vol_ratio_4w", 0.0))
        price_unit_lbl = "주봉 종가"
        vol_unit_lbl = "주봉 거래량"
        chart_title_suffix = ""
        if is_breakout and len(s_close) > 0:
            brk_dt_marker = s_close.index[-1]
            brk_px_marker = float(s_close.iloc[-1])
            brk_date_str = pd.Timestamp(brk_dt_marker).strftime("%Y-%m-%d")

    fig = make_subplots(
        rows=3,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.055,
        row_heights=[0.54, 0.20, 0.26],
    )

    for blk in stage_blocks:
        st_label = blk["stage"]
        style = STAGE_VISUAL_STYLE.get(st_label, STAGE_VISUAL_STYLE["데이터 부족"])
        x0 = blk["start_date"]
        x1 = blk["end_date"]
        span_len = blk["end_idx"] - blk["start_idx"] + 1

        fig.add_vrect(
            x0=x0,
            x1=x1,
            fillcolor=style["fill"],
            line_width=0,
            layer="below",
            row=1,
            col=1,
        )

        if span_len >= min_span:
            mid_dt = x0 + (x1 - x0) / 2
            fig.add_annotation(
                x=mid_dt,
                y=1.0,
                yref="y domain",
                text=style["short"],
                showarrow=False,
                yshift=8,
                font=dict(size=9.5, color=style["line"]),
            )

    seen_stages: set[str] = set()
    for blk in stage_blocks:
        s_idx = blk["start_idx"]
        e_idx = min(len(s_close) - 1, blk["end_idx"] + 1)
        seg_slice = s_close.iloc[s_idx : e_idx + 1]
        if seg_slice.empty:
            continue
        st_label = blk["stage"]
        style = STAGE_VISUAL_STYLE.get(st_label, STAGE_VISUAL_STYLE["데이터 부족"])
        show_leg = st_label not in seen_stages
        seen_stages.add(st_label)

        seg_stages = stage_series.iloc[s_idx : e_idx + 1].tolist()
        fig.add_trace(
            go.Scatter(
                x=seg_slice.index,
                y=seg_slice.values,
                mode="lines",
                name=st_label,
                legendgroup=st_label,
                showlegend=show_leg,
                line=dict(color=style["line"], width=2.2),
                customdata=seg_stages,
                hovertemplate=(
                    "날짜: %{x|%Y-%m-%d}<br>"
                    f"{price_unit_lbl}: " + "%{y:,.0f}원<br>"
                    "단계: %{customdata}<extra></extra>"
                ),
            ),
            row=1,
            col=1,
        )

    fig.add_trace(
        go.Scatter(
            x=ma_line.index,
            y=ma_line.values,
            mode="lines",
            name=ma_name,
            line=dict(color="#f97316", width=2.2, dash="dash"),
            hovertemplate=f"날짜: %{{x|%Y-%m-%d}}<br>{ma_short}: %{{y:,.0f}}원<extra></extra>",
        ),
        row=1,
        col=1,
    )

    if is_breakout and brk_dt_marker is not None and brk_px_marker is not None:
        marker_name = f"돌파 ({brk_date_str})" if brk_date_str else "돌파 (Breakout)"
        box_label = f"<b>돌파 · {brk_date_str}</b>" if (is_daily and brk_date_str) else "<b>돌파</b>"
        type_line = f"구분: {brk_type_str}<br>" if brk_type_str else ""
        fig.add_trace(
            go.Scatter(
                x=[brk_dt_marker],
                y=[float(brk_px_marker)],
                mode="markers",
                name=marker_name,
                marker=dict(symbol="triangle-up", size=13, color="#facc15", line=dict(color="#0f172a", width=1.2)),
                hovertemplate=(
                    "돌파 시기: %{x|%Y-%m-%d}<br>"
                    + type_line
                    + "돌파 종가: %{y:,.0f}원<br>"
                    f"평균 거래량 대비: {vol_ratio:.2f}배 ({ma_short} 기준)<extra></extra>"
                ),
            ),
            row=1,
            col=1,
        )
        fig.add_annotation(
            x=0.015,
            y=0.96,
            xref="x domain",
            yref="y domain",
            text=box_label,
            showarrow=False,
            xanchor="left",
            yanchor="top",
            bgcolor="#f59e0b",
            bordercolor="#fef08a",
            borderwidth=1.2,
            borderpad=4,
            font=dict(size=12, color="#0f172a"),
        )

    vol_arr = vol_s.to_numpy(dtype=float)
    close_arr = s_close.to_numpy(dtype=float)
    prev_close_arr = np.roll(close_arr, 1)
    prev_close_arr[0] = close_arr[0] if len(close_arr) > 0 else 0.0
    vol_colors = [
        "#22c55e" if c >= p else "#ef4444"
        for c, p in zip(close_arr, prev_close_arr)
    ]

    fig.add_trace(
        go.Bar(
            x=vol_s.index,
            y=vol_arr,
            name=vol_unit_lbl,
            marker=dict(color=vol_colors, opacity=0.75),
            hovertemplate="날짜: %{x|%Y-%m-%d}<br>거래량: %{y:,.0f}주<extra></extra>",
        ),
        row=2,
        col=1,
    )
    fig.add_trace(
        go.Scatter(
            x=vol_ma_s.index,
            y=vol_ma_s.to_numpy(dtype=float),
            mode="lines",
            name=vol_ma_name,
            line=dict(color="#38bdf8", width=1.5, dash="dot"),
            hovertemplate=f"날짜: %{{x|%Y-%m-%d}}<br>{vol_ma_name}: %{{y:,.0f}}주<extra></extra>",
        ),
        row=2,
        col=1,
    )

    mrs_arr = mrs_trend.to_numpy(dtype=float)
    mrs_finite = mrs_arr[np.isfinite(mrs_arr)]
    if mrs_finite.size > 0:
        min_v = float(np.min(mrs_finite))
        max_v = float(np.max(mrs_finite))
        abs_bound = max(abs(min_v), abs(max_v), 5.0)
        mrs_y_min = -abs_bound * 1.15
        mrs_y_max = abs_bound * 1.15

        fig.add_hrect(
            y0=0.0,
            y1=mrs_y_max,
            fillcolor="rgba(16, 185, 129, 0.08)",
            line_width=0,
            row=3,
            col=1,
        )
        fig.add_hrect(
            y0=mrs_y_min,
            y1=0.0,
            fillcolor="rgba(239, 68, 68, 0.08)",
            line_width=0,
            row=3,
            col=1,
        )
        fig.add_hline(
            y=0.0,
            line=dict(color="#38bdf8", width=1.2, dash="solid"),
            row=3,
            col=1,
        )
    else:
        mrs_y_min, mrs_y_max = -15.0, 15.0

    fig.add_trace(
        go.Scatter(
            x=mrs_trend.index,
            y=mrs_trend.values,
            mode="lines",
            name=f"Mansfield RS (vs {bench_label})",
            line=dict(color="#eab308", width=2.0),
            connectgaps=True,
            customdata=rs_1p.reindex(mrs_trend.index).to_numpy(dtype=float),
            hovertemplate=(
                "날짜: %{x|%Y-%m-%d}<br>"
                f"Mansfield RS (vs {bench_label}): " + "%{y:+.2f}%<br>"
                f"{rs_1p_lbl}: " + "%{customdata:.2f}<extra></extra>"
            ),
        ),
        row=3,
        col=1,
    )

    ma_str = f"{curr_ma:,.0f}" if pd.notna(curr_ma) else "-"
    mrs_str = f"{curr_mrs:+.2f}%" if pd.notna(curr_mrs) else "-"
    vol_ratio_str = f"{vol_ratio:.2f}배"
    brk_summary_part = ""
    if is_daily:
        if is_breakout and brk_dates_list:
            type_suffix = f" [{brk_type_str}]" if brk_type_str else ""
            brk_summary_part = f" | 최근 1주 돌파: {', '.join(brk_dates_list)}{type_suffix}"
        else:
            brk_summary_part = " | 최근 1주 돌파: 없음"

    footer_summary = (
        f"시장: {item['market']} (기준: {bench_label}) | 현재가: {curr_px:,.0f}원 | "
        f"{ma_short}: {ma_str}원 ({dist_pct:+.2f}%) | {vol_ratio_lbl}: {vol_ratio_str} | "
        f"Mansfield RS: {mrs_str}{brk_summary_part}"
    )

    fig.add_annotation(
        x=0.0,
        y=-0.28,
        xref="paper",
        yref="paper",
        text=footer_summary,
        showarrow=False,
        xanchor="left",
        yanchor="top",
        font=dict(size=11, color="#94a3b8"),
    )

    fig.update_layout(
        title=dict(
            text=f"<b>{item['name']}</b> ({item['code']}){chart_title_suffix}",
            font=dict(size=15, color="#f8fafc"),
            x=0.02,
            y=0.97,
        ),
        paper_bgcolor="#0f172a",
        plot_bgcolor="#0f172a",
        height=550,
        margin=dict(l=55, r=20, t=68, b=86),
        legend=dict(
            orientation="h",
            yanchor="bottom",
            y=1.01,
            xanchor="right",
            x=1.0,
            font=dict(size=10, color="#e2e8f0"),
        ),
        xaxis=dict(
            showgrid=True,
            gridcolor="#1e293b",
            tickfont=dict(color="#cbd5e1", size=10),
        ),
        xaxis2=dict(
            showgrid=True,
            gridcolor="#1e293b",
            tickfont=dict(color="#cbd5e1", size=10),
        ),
        xaxis3=dict(
            tickformat="%Y-%m-%d",
            tickangle=-30,
            showgrid=True,
            gridcolor="#1e293b",
            tickfont=dict(color="#cbd5e1", size=10),
        ),
        yaxis=dict(
            title=dict(text="가격 (원)", font=dict(size=10, color="#94a3b8")),
            showgrid=True,
            gridcolor="#1e293b",
            tickformat=",",
            tickfont=dict(color="#cbd5e1", size=10),
        ),
        yaxis2=dict(
            title=dict(text="거래량", font=dict(size=10, color="#94a3b8")),
            showgrid=True,
            gridcolor="#1e293b",
            tickformat=",",
            tickfont=dict(color="#cbd5e1", size=9.5),
        ),
        yaxis3=dict(
            title=dict(text="Mansfield RS (%)", font=dict(size=10, color="#facc15")),
            showgrid=True,
            gridcolor="#1e293b",
            ticksuffix="%",
            tickformat=".1f",
            autorange=False,
            range=[mrs_y_min, mrs_y_max],
            tickfont=dict(color="#facc15", size=9.5),
        ),
    )
    return fig


def _find_or_install_korean_font_path() -> str | None:
    """PDF 생성 시 한글이 깨지지 않도록 TTF/OTF 한글 폰트 경로를 탐색하거나 설치"""
    here = Path(__file__).resolve()
    candidate_paths = [
        here.parent / "fonts" / "NanumGothic.ttf",
        here.parent.parent / "fonts" / "NanumGothic.ttf",
        here.parent / "NanumGothic.ttf",
        here.parent.parent / "NanumGothic.ttf",
        here.parent / "fonts" / "NotoSansKR-Regular.ttf",
        here.parent.parent / "fonts" / "NotoSansKR-Regular.ttf",
        Path("C:/Windows/Fonts/malgun.ttf"),
        Path("C:/Windows/Fonts/NanumGothic.ttf"),
        Path("/System/Library/Fonts/AppleSDGothicNeo.ttc"),
        Path("/usr/share/fonts/truetype/nanum/NanumGothic.ttf"),
        Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
    ]

    for p in candidate_paths:
        if p.exists():
            return str(p)

    kr_keywords = (
        "nanum",
        "malgun",
        "noto sans cjk",
        "applegothic",
        "applesdgothic",
        "unbatang",
        "baekmuk",
    )
    for f in fm.fontManager.ttflist:
        low_name = (f.name or "").lower()
        if any(k in low_name for k in kr_keywords) and Path(f.fname).exists():
            return f.fname

    if sys.platform.startswith("linux"):
        try:
            subprocess.run(
                ["apt-get", "update", "-qq"],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=20,
            )
            subprocess.run(
                ["apt-get", "install", "-y", "-qq", "fonts-nanum"],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=40,
            )
            for p in fm.findSystemFonts(fontpaths=["/usr/share/fonts"], fontext="ttf"):
                if "nanum" in Path(p).name.lower():
                    return p
        except Exception:
            pass

    return None


@st.cache_data(ttl=1800, show_spinner=False)
def _generate_pdf_bytes(items_serializable: list[dict], run_date_str: str) -> bytes:
    """
    PDF 각 종목에 상단(주봉 종가 & 30주선), 중단(거래량 & 4주 평균 거래량),
    하단(Mansfield RS) 3단 차트와 겹치지 않는 크기의 제목 및 '돌파' 표시를 렌더링
    """
    font_path = _find_or_install_korean_font_path()
    kr_prop = fm.FontProperties(fname=font_path) if font_path else None

    if font_path:
        try:
            fm.fontManager.addfont(font_path)
            registered_name = fm.FontProperties(fname=font_path).get_name()
            plt.rcParams["font.family"] = registered_name
        except Exception:
            pass

    plt.rcParams["axes.unicode_minus"] = False
    buf = BytesIO()

    with PdfPages(buf) as pdf:
        per_page = 2
        total_pages = max(1, (len(items_serializable) + per_page - 1) // per_page)

        for page_idx in range(total_pages):
            batch = items_serializable[page_idx * per_page : (page_idx + 1) * per_page]
            fig = plt.figure(figsize=(11.69, 6.8))
            fig.patch.set_facecolor("#ffffff")
            outer_gs = fig.add_gridspec(1, 2, wspace=0.22, left=0.06, right=0.98, top=0.87, bottom=0.10)

            title_text = (
                f"기업별 주봉 4단계 · 거래량 & Mansfield RS 리포트  |  "
                f"기준일: {run_date_str}  ({page_idx + 1}/{total_pages})"
            )
            if kr_prop:
                fig.suptitle(title_text, fontsize=11, fontweight="bold", y=0.96, fontproperties=kr_prop)
            else:
                fig.suptitle(title_text, fontsize=11, fontweight="bold", y=0.96)

            for idx in range(2):
                sub_gs = outer_gs[0, idx].subgridspec(3, 1, height_ratios=[2.2, 0.9, 1.1], hspace=0.14)
                ax_top = fig.add_subplot(sub_gs[0, 0])
                ax_vol = fig.add_subplot(sub_gs[1, 0], sharex=ax_top)
                ax_bot = fig.add_subplot(sub_gs[2, 0], sharex=ax_top)

                if idx >= len(batch):
                    ax_top.axis("off")
                    ax_vol.axis("off")
                    ax_bot.axis("off")
                    continue

                item = batch[idx]
                bench_label = str(item.get("benchmark", "KOSPI"))
                dates = pd.to_datetime(item["dates"])
                closes = np.array(item["closes"], dtype=float)
                vols = np.array(item.get("vols", [0.0] * len(dates)), dtype=float)
                vol_ma4 = np.array(item.get("vol_ma4", [0.0] * len(dates)), dtype=float)
                ma30 = np.array(item["ma30"], dtype=float)
                stages = item.get("stages", ["데이터 부족"] * len(dates))
                mrs_vals = (
                    pd.Series(item.get("rs", [0.0] * len(dates)), dtype=float)
                    .interpolate(method="linear", limit_direction="both")
                    .to_numpy(dtype=float)
                )

                for i in range(len(dates) - 1):
                    st_lbl = stages[i]
                    style = STAGE_VISUAL_STYLE.get(st_lbl, STAGE_VISUAL_STYLE["데이터 부족"])
                    ax_top.axvspan(dates[i], dates[i + 1], color=style["pdf_fill"], alpha=0.12, lw=0)
                    ax_top.plot(
                        dates[i : i + 2],
                        closes[i : i + 2],
                        color=style["pdf_fill"],
                        linewidth=1.5,
                    )

                ax_top.plot(dates, ma30, color="#ea580c", linewidth=1.4, linestyle="--", label="30주선")

                if item.get("is_breakout") and len(dates) > 0:
                    ax_top.scatter([dates[-1]], [closes[-1]], color="#f59e0b", edgecolor="#111827", s=36, zorder=5)
                    brk_box = ax_top.text(
                        0.03,
                        0.84,
                        "돌파",
                        transform=ax_top.transAxes,
                        fontsize=8,
                        fontweight="bold",
                        color="#111827",
                        bbox=dict(boxstyle="round,pad=0.22", facecolor="#fbbf24", edgecolor="#b45309", lw=0.8),
                    )
                    if kr_prop and brk_box:
                        brk_box.set_fontproperties(kr_prop)

                ma30_str = f"{item['curr_ma30']:,.0f}" if pd.notna(item.get("curr_ma30", np.nan)) else "-"
                mrs_str = f"{item['curr_rs']:+.2f}%" if pd.notna(item.get("curr_rs", np.nan)) else "-"
                short_name = str(item["name"])[:14]
                sub_title = (
                    f"{short_name}({item['code']}) [{item['stage'][:4]}] "
                    f"{item['curr_price']:,.0f}원 | 30주 {item['dist_pct']:+.1f}% | RS {mrs_str}"
                )
                if kr_prop:
                    ax_top.set_title(sub_title, fontsize=7.6, fontweight="bold", pad=5, loc="left", fontproperties=kr_prop)
                else:
                    ax_top.set_title(sub_title, fontsize=7.6, fontweight="bold", pad=5, loc="left")

                ax_top.tick_params(axis="x", labelbottom=False)
                ax_top.tick_params(axis="y", labelsize=7)
                ax_top.grid(True, linestyle="--", alpha=0.3)

                leg = ax_top.legend(loc="upper right", fontsize=6.5, frameon=True)
                if kr_prop and leg:
                    for txt in leg.get_texts():
                        txt.set_fontproperties(kr_prop)

                prev_c = np.roll(closes, 1)
                prev_c[0] = closes[0] if len(closes) > 0 else 0.0
                bar_colors = ["#22c55e" if c >= p else "#ef4444" for c, p in zip(closes, prev_c)]
                ax_vol.bar(dates, vols, width=4.2, color=bar_colors, alpha=0.68)
                ax_vol.plot(dates, vol_ma4, color="#0284c7", linewidth=1.0, linestyle=":")
                vol_lbl = ax_vol.set_ylabel("거래량", fontsize=7, color="#334155")
                if kr_prop and vol_lbl:
                    vol_lbl.set_fontproperties(kr_prop)
                ax_vol.tick_params(axis="x", labelbottom=False)
                ax_vol.tick_params(axis="y", labelsize=6.5)
                ax_vol.grid(True, linestyle="--", alpha=0.25)

                ax_bot.axhline(0.0, color="#2563eb", linewidth=0.8, linestyle="-", alpha=0.8)
                ax_bot.plot(dates, mrs_vals, color="#b45309", linewidth=1.2, label=f"RS vs {bench_label}")
                mrs_finite = mrs_vals[np.isfinite(mrs_vals)]
                if mrs_finite.size > 0:
                    abs_b = max(abs(float(np.min(mrs_finite))), abs(float(np.max(mrs_finite))), 5.0)
                    ax_bot.set_ylim(-abs_b * 1.15, abs_b * 1.15)
                ax_bot.set_ylabel("RS (%)", fontsize=7, color="#92400e")
                ax_bot.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m"))
                ax_bot.xaxis.set_major_locator(mdates.MonthLocator(interval=5))
                ax_bot.tick_params(axis="x", labelsize=7, rotation=20)
                ax_bot.tick_params(axis="y", labelsize=6.5)
                ax_bot.grid(True, linestyle="--", alpha=0.25)

                foot_txt = (
                    f"{item['market']}(vs {bench_label}) | 30주선 {ma30_str}원 | "
                    f"거래량 {item.get('vol_ratio_4w', 0.0):.1f}배"
                )
                foot_obj = ax_bot.text(
                    0.0,
                    -0.46,
                    foot_txt,
                    transform=ax_bot.transAxes,
                    fontsize=6.8,
                    color="#475569",
                )
                if kr_prop and foot_obj:
                    foot_obj.set_fontproperties(kr_prop)

            pdf.savefig(fig, dpi=150)
            plt.close(fig)

    buf.seek(0)
    return buf.getvalue()


def render():
    now = datetime.now(KST)
    run_date_str = now.strftime("%Y-%m-%d")
    file_date_str = now.strftime("%Y%m%d")
    run_timestamp = now.strftime("%Y-%m-%d %H:%M:%S (KST)")

    col_head, col_refresh = st.columns([8, 2])
    with col_head:
        st.markdown("## 📈 기업별 Mansfield RS 및 4단계 주봉 분석")
        st.caption(
            f"KOSDAQ / KOSDAQ GLOBAL → KOSDAQ 지수 기준, KOSPI → KOSPI 지수 기준 Mansfield RS(52주) 산출 | 조회 시각: {run_timestamp}"
        )
    with col_refresh:
        if st.button("🔄 데이터 새로고침", use_container_width=True, key="refresh_company_rs"):
            st.cache_data.clear()
            st.rerun()

    listing_df = _load_krx_listing()

    col_in, col_sort = st.columns([7, 3])
    with col_in:
        raw_companies = st.text_area(
            "기업명 (또는 6자리 종목코드) — 쉼표(,) 또는 줄바꿈으로 여러 종목 입력",
            value="삼성전자, SK하이닉스, 알테오젠, 레인보우로보틱스",
            height=82,
            placeholder="예: 삼성전자, SK하이닉스, 알테오젠, 레인보우로보틱스",
            key="company_rs_multi_input",
        )
    with col_sort:
        sort_option = st.selectbox(
            "정렬 기준",
            [
                "입력 순서 유지",
                "Mansfield RS 높은 순",
                "주식 단계 오름차순 (1단계 → 4단계)",
                "30주선 대비 이격률 높은 순",
            ],
            index=0,
            key="company_rs_sort_option",
        )

    queries = _parse_company_queries(raw_companies)
    if not queries:
        st.info("차트를 확인할 한국 상장기업명을 입력해 주세요. (쉼표나 줄바꿈으로 여러 기업 입력 가능)")
        return

    resolved_list: list[tuple[str, str, str]] = []
    seen_codes: set[str] = set()
    not_found: list[str] = []

    for q in queries:
        res = _resolve_company(q, listing_df)
        if res is None:
            not_found.append(q)
        else:
            code, name, market = res
            if code not in seen_codes:
                seen_codes.add(code)
                resolved_list.append((code, name, market))

    if not_found:
        st.warning(f"다음 입력값에 해당하는 상장기업을 찾지 못했습니다: {', '.join(not_found)}")

    if not resolved_list:
        return

    needs_kosdaq = any(_is_kosdaq_market(mkt) for _, _, mkt in resolved_list)
    needs_kospi = any(not _is_kosdaq_market(mkt) for _, _, mkt in resolved_list)

    with st.spinner(f"총 {len(resolved_list)}개 기업 및 벤치마크(KOSPI/KOSDAQ) 데이터를 불러오는 중입니다..."):
        kospi_daily = _fetch_kospi_2y() if needs_kospi else pd.Series(dtype=float)
        kosdaq_daily = _fetch_kosdaq_2y() if needs_kosdaq else pd.Series(dtype=float)
        items: list[dict] = []
        failed_fetch: list[str] = []

        for code, name, market in resolved_list:
            ohlcv_df = _fetch_stock_ohlcv_2y(code, market)
            item = _prepare_company_item(code, name, market, ohlcv_df, kospi_daily, kosdaq_daily)
            if item is not None:
                items.append(item)
            else:
                failed_fetch.append(f"{name}({code})")

    if failed_fetch:
        st.warning(f"시세 데이터가 부족하거나 조회되지 않은 종목: {', '.join(failed_fetch)}")

    if not items:
        st.error("차트를 그릴 수 있는 유효한 주가 데이터가 없습니다.")
        return

    if sort_option == "Mansfield RS 높은 순":
        items.sort(key=lambda x: -(x["curr_rs"] if pd.notna(x["curr_rs"]) else -1e9))
    elif sort_option == "주식 단계 오름차순 (1단계 → 4단계)":
        items.sort(key=lambda x: (x["stage_order"], -x["dist_pct"], x["name"]))
    elif sort_option == "30주선 대비 이격률 높은 순":
        items.sort(key=lambda x: -x["dist_pct"])

    serializable_for_pdf = [
        {
            "code": it["code"],
            "name": it["name"],
            "market": it["market"],
            "benchmark": it["benchmark"],
            "stage": it["stage"],
            "stage_order": it["stage_order"],
            "curr_price": it["curr_price"],
            "curr_ma30": it["curr_ma30"],
            "curr_rs": it["curr_rs"],
            "dist_pct": it["dist_pct"],
            "is_breakout": it["is_breakout"],
            "vol_ratio_4w": it["vol_ratio_4w"],
            "dates": [d.strftime("%Y-%m-%d") for d in it["weekly_close"].index],
            "closes": it["weekly_close"].tolist(),
            "vols": it["weekly_vol"].tolist(),
            "vol_ma4": [float(v) if pd.notna(v) else 0.0 for v in it["weekly_vol_ma4"].tolist()],
            "ma30": it["ma30"].tolist(),
            "stages": it["stage_series"].tolist(),
            "rs": [float(v) if pd.notna(v) else 0.0 for v in it["rs"].tolist()],
        }
        for it in items
    ]

    pdf_filename = f"기업별_RS_{file_date_str}.pdf"
    col_info, col_pdf = st.columns([7, 3])
    with col_info:
        st.markdown(f"### 📋 조회 결과 요약 (총 {len(items)}개 기업)")
    with col_pdf:
        pdf_bytes = _generate_pdf_bytes(serializable_for_pdf, run_date_str)
        st.download_button(
            label=f"📥 PDF 다운로드 ({pdf_filename})",
            data=pdf_bytes,
            file_name=pdf_filename,
            mime="application/pdf",
            use_container_width=True,
            key="download_company_rs_pdf",
        )

    summary_df = pd.DataFrame([
        {
            "기업명": it["name"],
            "종목코드": it["code"],
            "소속 시장": it["market"],
            "RS 기준지수": it["benchmark"],
            "주식 단계": it["stage"],
            "돌파 여부": "돌파" if it.get("is_breakout") else "-",
            "현재가(원)": f"{it['curr_price']:,.0f}",
            "30주 이동평균(원)": f"{it['curr_ma30']:,.0f}" if pd.notna(it["curr_ma30"]) else "-",
            "30주선 대비(%)": f"{it['dist_pct']:+.2f}%",
            "거래량(4주평균비)": f"{it.get('vol_ratio_4w', 0.0):.2f}배",
            "Mansfield RS(%)": f"{it['curr_rs']:+.2f}%" if pd.notna(it["curr_rs"]) else "-",
            "1주 등락률 비율": f"{it['curr_rs_1w']:.2f}" if pd.notna(it["curr_rs_1w"]) else "-",
        }
        for it in items
    ])
    st.dataframe(summary_df, use_container_width=True, hide_index=True)

    st.markdown("---")

    # 한 행에 2개 기업 차트씩 나란히 배치 (각 기업 주봉 차트별 체크박스로 일봉 200일선 차트 추가 표시)
    for i in range(0, len(items), 2):
        cols = st.columns(2)
        for col_idx in range(2):
            item_idx = i + col_idx
            if item_idx >= len(items):
                break

            item = items[item_idx]
            with cols[col_idx]:
                _render_company_header(item)
                fig_weekly = _build_plotly_chart(item, daily_payload=None)
                st.plotly_chart(fig_weekly, use_container_width=True, key=f"company_rs_chart_{item['code']}_{item_idx}")

                show_item_daily = st.checkbox(
                    f"{item['name']} 일봉 차트 추가 (200일선)",
                    value=False,
                    key=f"company_rs_daily_chk_{item['code']}_{item_idx}",
                )

                if show_item_daily:
                    daily_payload = item.get("daily_200ma")
                    if daily_payload is not None:
                        _render_company_header(item, override_payload=daily_payload)
                        fig_daily = _build_plotly_chart(item, daily_payload=daily_payload)
                        st.plotly_chart(
                            fig_daily,
                            use_container_width=True,
                            key=f"company_rs_daily200_chart_{item['code']}_{item_idx}",
                        )
                    else:
                        st.info(f"{item['name']} ({item['code']}) 일봉 200일선 차트 데이터가 부족합니다.")
