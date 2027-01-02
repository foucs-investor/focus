# modules/주가_상대_비교.py
from datetime import datetime
from io import BytesIO
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import quote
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
MENU_NAME = "주가 상대 비교"

KST = ZoneInfo("Asia/Seoul")
FNGUIDE_URL_TEMPLATE = "https://wcomp.fnguide.com/?c_id=AA&menu_type=01&cmp_cd={code}"
GOOGLE_NEWS_URL_TEMPLATE = (
    "https://www.google.com/search?q={query}&newwindow=1&tbm=nws&source=lnt&tbs=qdr:w"
)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Referer": "https://m.stock.naver.com/",
}

COMPARE_PALETTE: list[str] = [
    "#38bdf8",  # sky
    "#f97316",  # orange
    "#22c55e",  # green
    "#e879f9",  # fuchsia
    "#facc15",  # yellow
    "#fb7185",  # rose
    "#2dd4bf",  # teal
    "#a78bfa",  # violet
]

STAGE_SORT_ORDER: dict[str, int] = {
    "1단계 (바닥/기초)": 1,
    "2단계 (상승 국면)": 2,
    "3단계 (천장/횡보)": 3,
    "4단계 (하락 국면)": 4,
    "데이터 부족": 99,
}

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


def _build_fnguide_url(code: str) -> str:
    clean_code = (code or "").strip().upper()
    return FNGUIDE_URL_TEMPLATE.format(code=clean_code)


def _build_google_news_url(name: str, code: str = "") -> str:
    keyword = (name or "").strip() or (code or "").strip()
    return GOOGLE_NEWS_URL_TEMPLATE.format(query=quote(keyword, safe=""))


def _normalize_market_label(raw_market: str) -> str:
    m = (raw_market or "").strip().upper()
    if "KOSDAQ" in m or m in {"KQ", "KOSDAQ GLOBAL"}:
        return "KOSDAQ GLOBAL" if "GLOBAL" in m else "KOSDAQ"
    if "KOSPI" in m or m in {"KS", "STK", "유가증권"}:
        return "KOSPI"
    return raw_market.strip() if raw_market else "KRX"


def _is_kosdaq_market(market: str) -> bool:
    m = (market or "").strip().upper()
    return "KOSDAQ" in m or m == "KQ"


@st.cache_data(ttl=86400, show_spinner=False)
def _load_krx_listing() -> pd.DataFrame:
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


def _search_naver_stock_code(query: str) -> tuple[str, str, str] | None:
    q = (query or "").strip()
    if not q:
        return None
    try:
        resp = requests.get(
            "https://ac.stock.naver.com/ac",
            params={"q": q, "target": "stock"},
            headers=HEADERS,
            timeout=4,
        )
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

        q_compact = re.sub(r"\s+", "", q).lower()
        compact_match = listing_df[
            listing_df["Name"].astype(str).apply(lambda x: re.sub(r"\s+", "", x).lower()) == q_compact
        ]
        if not compact_match.empty:
            row = compact_match.iloc[0]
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


@st.cache_data(ttl=1800, show_spinner=False)
def _fetch_index_history(fdr_symbol: str, yf_symbol: str) -> pd.Series:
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
def _fetch_stock_ohlcv_history(code: str, market: str) -> pd.DataFrame:
    df = pd.DataFrame()
    is_direct_ticker = "." in code or not code.isalnum()

    if not is_direct_ticker:
        try:
            import FinanceDataReader as fdr

            fdr_df = fdr.DataReader(code)
            if isinstance(fdr_df, pd.DataFrame) and not fdr_df.empty and "Close" in fdr_df.columns:
                df = fdr_df.copy()
        except Exception:
            pass

    if df.empty:
        if is_direct_ticker:
            yf_candidates = [code]
        else:
            suffixes = [".KS", ".KQ"]
            if _is_kosdaq_market(market):
                suffixes = [".KQ", ".KS"]
            yf_candidates = [f"{code}{sfx}" for sfx in suffixes]

        for sym in yf_candidates:
            try:
                yf_df = yf.download(sym, period="3y", auto_adjust=True, progress=False)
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
    return pd.DataFrame({"Close": close_s, "Volume": vol_s}).dropna(subset=["Close"])


def _compute_mansfield_rs(
    s_series: pd.Series,
    bench_aligned: pd.Series,
    timeframe: str,
) -> tuple[pd.Series, pd.Series]:
    s_clean = pd.to_numeric(s_series, errors="coerce").ffill().bfill()
    if bench_aligned is None or bench_aligned.empty:
        zeros = pd.Series(0.0, index=s_series.index, dtype=float)
        ones = pd.Series(1.0, index=s_series.index, dtype=float)
        return zeros, ones

    b_clean = pd.to_numeric(bench_aligned, errors="coerce").reindex(s_series.index).ffill().bfill()
    if timeframe == "주봉":
        rs_window = 52
        min_p = 12
    else:
        rs_window = 252
        min_p = 60

    rs_ratio = s_clean / b_clean.replace(0.0, np.nan)
    rs_ratio = rs_ratio.replace([np.inf, -np.inf], np.nan).ffill().bfill()

    rs_ma = rs_ratio.rolling(window=rs_window, min_periods=min_p).mean()
    mrs = ((rs_ratio / rs_ma.replace(0.0, np.nan)) - 1.0) * 100.0
    mrs = (
        mrs.replace([np.inf, -np.inf], np.nan)
        .interpolate(method="linear", limit_direction="both")
        .fillna(0.0)
    )

    t_ret = s_clean.pct_change(1)
    b_ret = b_clean.pct_change(1)
    denom = np.where(b_ret.abs() >= 1e-5, b_ret, np.where(b_ret >= 0, 1e-5, -1e-5))
    rs_1p_ratio = pd.Series(t_ret.to_numpy(dtype=float) / denom, index=s_series.index, dtype=float)
    rs_1p_ratio = (
        rs_1p_ratio.replace([np.inf, -np.inf], np.nan)
        .interpolate(method="linear", limit_direction="both")
        .fillna(1.0)
    )
    return mrs, rs_1p_ratio


def _classify_stage_sequence(price_s: pd.Series, ma_s: pd.Series, slope_lookback: int) -> list[str]:
    stages: list[str] = []
    closes = price_s.to_numpy(dtype=float)
    mas = ma_s.to_numpy(dtype=float)
    prev_trend: str | None = None

    for i in range(len(price_s)):
        c_val = closes[i]
        m_val = mas[i]
        prev_idx = max(0, i - slope_lookback)
        prev_m = mas[prev_idx]

        if not (np.isfinite(c_val) and np.isfinite(m_val) and np.isfinite(prev_m)) or m_val <= 0:
            stages.append("데이터 부족")
            continue

        ma_slope_pct = ((m_val - prev_m) / prev_m * 100.0) if prev_m > 0 else 0.0

        if c_val >= m_val and ma_slope_pct > 0.15:
            stage = "2단계 (상승 국면)"
            prev_trend = "2단계"
        elif c_val < m_val and ma_slope_pct < -0.15:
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


def _build_stage_blocks(price_s: pd.Series, stages: list[str]) -> list[dict]:
    blocks: list[dict] = []
    if len(price_s) == 0 or not stages:
        return blocks

    start_idx = 0
    cur_stage = stages[0]
    for i in range(1, len(stages)):
        if stages[i] != cur_stage:
            blocks.append({
                "stage": cur_stage,
                "start_idx": start_idx,
                "end_idx": i - 1,
                "start_date": price_s.index[start_idx],
                "end_date": price_s.index[i - 1],
            })
            start_idx = i
            cur_stage = stages[i]

    blocks.append({
        "stage": cur_stage,
        "start_idx": start_idx,
        "end_idx": len(stages) - 1,
        "start_date": price_s.index[start_idx],
        "end_date": price_s.index[len(stages) - 1],
    })
    return blocks


def _find_most_recent_breakout(
    price_s: pd.Series,
    ma_s: pd.Series,
    vol_s: pd.Series,
    vol_lookback: int = 4,
    vol_mult: float = 2.0,
) -> dict:
    n = len(price_s)
    curr_vol_last = float(vol_s.iloc[-1]) if n > 0 and not vol_s.empty else 0.0
    prior_vol_last = vol_s.iloc[-(vol_lookback + 1) : -1] if n >= (vol_lookback + 1) else vol_s.iloc[:-1]
    avg_prior_last = float(prior_vol_last.mean()) if not prior_vol_last.empty else 0.0
    last_ratio = (curr_vol_last / avg_prior_last) if avg_prior_last > 0 else 0.0

    if n < 2 or vol_s.empty:
        return {
            "has_recent_breakout": False,
            "latest_breakout_date": None,
            "latest_breakout_date_str": None,
            "latest_breakout_price": None,
            "vol_ratio_4w": float(last_ratio),
        }

    for pos in range(n - 1, 0, -1):
        curr_close = float(price_s.iloc[pos])
        prev_close = float(price_s.iloc[pos - 1])
        curr_ma = float(ma_s.iloc[pos]) if pd.notna(ma_s.iloc[pos]) else np.nan
        prev_ma = float(ma_s.iloc[pos - 1]) if pd.notna(ma_s.iloc[pos - 1]) else np.nan

        crossed = bool(
            np.isfinite(curr_ma)
            and np.isfinite(prev_ma)
            and prev_close <= prev_ma
            and curr_close >= curr_ma
        )
        if not crossed:
            continue

        curr_vol = float(vol_s.iloc[pos])
        prior_start = max(0, pos - vol_lookback)
        prior_vol = vol_s.iloc[prior_start:pos]
        avg_prior_vol = float(prior_vol.mean()) if not prior_vol.empty else 0.0
        vol_ratio = (curr_vol / avg_prior_vol) if avg_prior_vol > 0 else 0.0

        if vol_ratio >= vol_mult:
            dt_obj = pd.Timestamp(price_s.index[pos])
            return {
                "has_recent_breakout": True,
                "latest_breakout_date": dt_obj,
                "latest_breakout_date_str": dt_obj.strftime("%Y-%m-%d"),
                "latest_breakout_price": curr_close,
                "vol_ratio_4w": float(vol_ratio),
            }

    return {
        "has_recent_breakout": False,
        "latest_breakout_date": None,
        "latest_breakout_date_str": None,
        "latest_breakout_price": None,
        "vol_ratio_4w": float(last_ratio),
    }


def _prepare_comparison_item(
    code: str,
    name: str,
    market: str,
    ohlcv_df: pd.DataFrame,
    kospi_daily: pd.Series,
    kosdaq_daily: pd.Series,
    timeframe: str,
) -> dict | None:
    if ohlcv_df.empty or len(ohlcv_df) < 30 or "Close" not in ohlcv_df.columns:
        return None

    s_daily = pd.to_numeric(ohlcv_df["Close"], errors="coerce").dropna()
    if len(s_daily) < 30:
        return None

    v_daily = (
        pd.to_numeric(ohlcv_df["Volume"], errors="coerce").reindex(s_daily.index).fillna(0.0)
        if "Volume" in ohlcv_df.columns
        else pd.Series(0.0, index=s_daily.index)
    )

    norm_market = _normalize_market_label(market)
    use_kosdaq = _is_kosdaq_market(norm_market)
    bench_label = "KOSDAQ" if use_kosdaq else "KOSPI"
    raw_bench_daily = kosdaq_daily if use_kosdaq else kospi_daily

    if timeframe == "주봉":
        s_full = s_daily.resample("W-FRI").last().dropna()
        v_full = v_daily.resample("W-FRI").sum().reindex(s_full.index).fillna(0.0)
        b_full = (
            pd.to_numeric(raw_bench_daily, errors="coerce")
            .ffill()
            .bfill()
            .resample("W-FRI")
            .last()
            .reindex(s_full.index)
            .ffill()
            .bfill()
            if raw_bench_daily is not None and not raw_bench_daily.empty
            else pd.Series(np.nan, index=s_full.index, dtype=float)
        )
        ma_win = 30
        ma_min = 10
        slope_lb = 4
        ma_label = "30주선"
        vol_ma_label = "4주 평균 거래량"
        vol_ratio_label = "4주평균비"
    else:
        s_full = s_daily
        v_full = v_daily
        b_full = (
            pd.to_numeric(raw_bench_daily, errors="coerce")
            .ffill()
            .bfill()
            .reindex(s_full.index)
            .ffill()
            .bfill()
            if raw_bench_daily is not None and not raw_bench_daily.empty
            else pd.Series(np.nan, index=s_full.index, dtype=float)
        )
        ma_win = 150
        ma_min = 30
        slope_lb = 20
        ma_label = "150일선"
        vol_ma_label = "4일 평균 거래량"
        vol_ratio_label = "4일평균비"

    if len(s_full) < 10:
        return None

    v_ma4_full = v_full.shift(1).rolling(window=4, min_periods=1).mean()
    ma_full = s_full.rolling(window=ma_win, min_periods=ma_min).mean()
    mrs_full, rs_1p_full = _compute_mansfield_rs(s_full, b_full, timeframe)
    stages_full = _classify_stage_sequence(s_full, ma_full, slope_lookback=slope_lb)
    stage_full_s = pd.Series(stages_full, index=s_full.index, dtype=str)

    chart_cutoff = s_full.index.max() - pd.DateOffset(years=2)
    mask_2y = s_full.index >= chart_cutoff
    if mask_2y.sum() < 8:
        mask_2y = pd.Series(True, index=s_full.index)

    s_view = s_full.loc[mask_2y]
    b_view = b_full.loc[mask_2y]
    v_view = v_full.loc[mask_2y]
    v_ma4_view = v_ma4_full.loc[mask_2y]
    ma_view = ma_full.loc[mask_2y]
    mrs_view = mrs_full.loc[mask_2y]
    rs_1p_view = rs_1p_full.loc[mask_2y]
    stage_view = stage_full_s.loc[mask_2y]
    stage_blocks = _build_stage_blocks(s_view, stage_view.tolist())

    base_stock = float(s_view.iloc[0]) if len(s_view) > 0 and float(s_view.iloc[0]) != 0 else np.nan
    valid_b = b_view.dropna()
    if not valid_b.empty and float(valid_b.iloc[0]) != 0:
        base_bench = float(valid_b.iloc[0])
        stock_ret_pct = ((s_view / base_stock) - 1.0) * 100.0 if np.isfinite(base_stock) else pd.Series(0.0, index=s_view.index)
        bench_ret_pct = ((b_view / base_bench) - 1.0) * 100.0
        curr_stock_ret = float(stock_ret_pct.iloc[-1])
        curr_bench_ret = float(bench_ret_pct.iloc[-1])
        curr_excess_ret = curr_stock_ret - curr_bench_ret
        curr_bench_px = float(valid_b.iloc[-1])
    else:
        curr_stock_ret = ((float(s_view.iloc[-1]) / base_stock) - 1.0) * 100.0 if np.isfinite(base_stock) else 0.0
        curr_bench_ret = np.nan
        curr_excess_ret = np.nan
        curr_bench_px = np.nan

    curr_stage = str(stage_view.iloc[-1]) if not stage_view.empty else "데이터 부족"
    stage_order = STAGE_SORT_ORDER.get(curr_stage, 99)
    stage_color = STAGE_VISUAL_STYLE.get(curr_stage, STAGE_VISUAL_STYLE["데이터 부족"])["line"]

    curr_price = float(s_view.iloc[-1])
    curr_ma = float(ma_view.dropna().iloc[-1]) if not ma_view.dropna().empty else np.nan
    curr_mrs = float(mrs_view.iloc[-1]) if not mrs_view.empty else np.nan
    curr_rs_1p = float(rs_1p_view.iloc[-1]) if not rs_1p_view.empty else np.nan
    dist_pct = ((curr_price - curr_ma) / curr_ma * 100.0) if (np.isfinite(curr_ma) and curr_ma > 0) else 0.0

    recent_brk = _find_most_recent_breakout(s_view, ma_view, v_view, vol_lookback=4, vol_mult=2.0)

    return {
        "timeframe": timeframe,
        "ma_label": ma_label,
        "vol_ma_label": vol_ma_label,
        "vol_ratio_label": vol_ratio_label,
        "code": code,
        "name": name,
        "market": norm_market,
        "benchmark": bench_label,
        "fnguide_url": _build_fnguide_url(code),
        "google_news_url": _build_google_news_url(name, code),
        "stage": curr_stage,
        "stage_order": stage_order,
        "stage_color": stage_color,
        "curr_price": curr_price,
        "curr_bench_px": curr_bench_px,
        "curr_ma": curr_ma,
        "curr_rs": curr_mrs,
        "curr_rs_1p": curr_rs_1p,
        "curr_stock_ret": curr_stock_ret,
        "curr_bench_ret": curr_bench_ret,
        "curr_excess_ret": curr_excess_ret,
        "dist_pct": dist_pct,
        "is_breakout": bool(recent_brk["has_recent_breakout"]),
        "latest_breakout_date": recent_brk["latest_breakout_date"],
        "latest_breakout_date_str": recent_brk.get("latest_breakout_date_str"),
        "latest_breakout_price": recent_brk["latest_breakout_price"],
        "vol_ratio_4p": float(recent_brk["vol_ratio_4w"]),
        "series_close": s_view,
        "series_bench": b_view,
        "series_vol": v_view,
        "series_vol_ma4": v_ma4_view,
        "series_ma": ma_view,
        "rs": mrs_view,
        "rs_1p": rs_1p_view,
        "stage_series": stage_view,
        "stage_blocks": stage_blocks,
    }


def _describe_correlation_strength(corr: float) -> tuple[str, str]:
    if not np.isfinite(corr):
        return "산출 불가", "#94a3b8"
    if corr >= 0.7:
        return f"강한 양(+)의 상관관계 (r = {corr:+.2f})", "#22c55e"
    if corr >= 0.4:
        return f"뚜렷한 양(+)의 상관관계 (r = {corr:+.2f})", "#38bdf8"
    if corr >= 0.2:
        return f"약한 양(+)의 상관관계 (r = {corr:+.2f})", "#facc15"
    if corr > -0.2:
        return f"상관관계 거의 없음 (r = {corr:+.2f})", "#94a3b8"
    if corr > -0.5:
        return f"약한 음(-)의 역상관관계 (r = {corr:+.2f})", "#fb923c"
    return f"뚜렷한 음(-)의 역상관관계 (r = {corr:+.2f})", "#ef4444"


def _render_inter_company_comparison(items: list[dict], timeframe: str) -> None:
    st.markdown(f"### ⚖️ 입력 기업 간 주가 상대 비교 및 상관관계 분석 ({timeframe} 기준)")

    if len(items) < 2:
        st.info("2개 이상의 기업을 입력하면 기업 간 상대 수익률 비교, 상관관계 및 키맞추기(덜 상승/더 하락) 분석이 표시됩니다.")
        return

    col_period, col_hint = st.columns([3.2, 6.8])
    with col_period:
        period_choice = st.radio(
            "상대 비교 기준 기간",
            options=["최근 6개월", "최근 1년", "최근 2년(전체)"],
            index=1,
            horizontal=True,
            key=f"rel_inter_period_{timeframe}",
        )

    # 공통 날짜 인덱스 정렬
    series_map: dict[str, pd.Series] = {}
    label_to_item: dict[str, dict] = {}
    for it in items:
        lbl = f"{it['name']}({it['code']})"
        s = it["series_close"].copy()
        s = s[~s.index.duplicated(keep="last")].sort_index()
        series_map[lbl] = s
        label_to_item[lbl] = it

    aligned_df = pd.DataFrame(series_map).dropna(how="any")
    if aligned_df.empty or len(aligned_df) < 5:
        st.warning("선택한 종목들의 공통 거래일 데이터가 부족하여 상대 비교를 산출할 수 없습니다.")
        return

    end_dt = aligned_df.index.max()
    if period_choice == "최근 6개월":
        start_cut = end_dt - pd.DateOffset(months=6)
    elif period_choice == "최근 1년":
        start_cut = end_dt - pd.DateOffset(years=1)
    else:
        start_cut = aligned_df.index.min()

    sub_df = aligned_df.loc[aligned_df.index >= start_cut].copy()
    if len(sub_df) < 5:
        sub_df = aligned_df.copy()

    actual_start_str = sub_df.index.min().strftime("%Y-%m-%d")
    actual_end_str = sub_df.index.max().strftime("%Y-%m-%d")

    with col_hint:
        st.caption(
            f"비교 구간: **{actual_start_str} ~ {actual_end_str}** (공통 {len(sub_df)}개 {timeframe}) · "
            "시작일=0% 기준 누적 수익률 및 동조화(상관계수) 대비 괴리 진단"
        )

    # 기준일 대비 누적 수익률(%) 및 기간 수익률(%)
    base_prices = sub_df.iloc[0]
    norm_ret_df = ((sub_df / base_prices) - 1.0) * 100.0
    period_rets = norm_ret_df.iloc[-1]  # Series: label -> return(%)
    bar_rets = sub_df.pct_change().dropna()

    ret_corr_mat = bar_rets.corr() if len(bar_rets) >= 3 else pd.DataFrame(np.nan, index=sub_df.columns, columns=sub_df.columns)
    price_corr_mat = norm_ret_df.corr() if len(norm_ret_df) >= 3 else pd.DataFrame(np.nan, index=sub_df.columns, columns=sub_df.columns)

    labels = list(sub_df.columns)
    n_firms = len(labels)

    # 전체 페어 평균 수익률 상관계수 & 주가 추이 상관계수
    upper_idx = np.triu_indices(n_firms, k=1)
    ret_corrs = ret_corr_mat.to_numpy(dtype=float)[upper_idx]
    price_corrs = price_corr_mat.to_numpy(dtype=float)[upper_idx]
    finite_ret_corrs = ret_corrs[np.isfinite(ret_corrs)]
    finite_price_corrs = price_corrs[np.isfinite(price_corrs)]

    avg_ret_corr = float(np.mean(finite_ret_corrs)) if finite_ret_corrs.size > 0 else np.nan
    avg_price_corr = float(np.mean(finite_price_corrs)) if finite_price_corrs.size > 0 else np.nan
    has_meaningful_corr = bool(
        (np.isfinite(avg_ret_corr) and avg_ret_corr >= 0.25)
        or (np.isfinite(avg_price_corr) and avg_price_corr >= 0.40)
    )

    corr_label, corr_color = _describe_correlation_strength(avg_ret_corr)
    price_corr_label, _ = _describe_correlation_strength(avg_price_corr)

    # 상대적 덜 상승 / 더 하락 분석
    # 1) 동일가중 바스켓 평균 대비 초과/부진 수익률
    group_mean_ret = float(period_rets.mean())
    rel_vs_group = period_rets - group_mean_ret

    # 2) 선형 회귀 기반 기대 수익률 대비 잔차(Residual): 나머지 종목들 평균 추세에 비례해 얼마나 덜 올랐는지
    expected_ret_map: dict[str, float] = {}
    residual_map: dict[str, float] = {}
    best_pair_corr_map: dict[str, tuple[str, float]] = {}

    for lbl in labels:
        others = [c for c in labels if c != lbl]
        # 가장 상관관계가 높은 상대 종목 찾기
        best_other = max(
            others,
            key=lambda o: float(ret_corr_mat.loc[lbl, o]) if pd.notna(ret_corr_mat.loc[lbl, o]) else -9.0,
        )
        best_r = float(ret_corr_mat.loc[lbl, best_other]) if pd.notna(ret_corr_mat.loc[lbl, best_other]) else np.nan
        best_pair_corr_map[lbl] = (best_other, best_r)

        # 누적 수익률 곡선 회귀로 기대 수준 산출
        other_mean_curve = norm_ret_df[others].mean(axis=1).to_numpy(dtype=float)
        target_curve = norm_ret_df[lbl].to_numpy(dtype=float)
        if len(target_curve) >= 5 and np.std(other_mean_curve) > 1e-8:
            slope, intercept = np.polyfit(other_mean_curve, target_curve, 1)
            exp_now = float(slope * other_mean_curve[-1] + intercept)
        else:
            exp_now = group_mean_ret
        expected_ret_map[lbl] = exp_now
        residual_map[lbl] = float(period_rets[lbl]) - exp_now

    # 가장 부진(덜 상승/더 하락)한 기업과 가장 강세인 기업 식별
    laggard_lbl = min(labels, key=lambda c: float(period_rets[c]))
    leader_lbl = max(labels, key=lambda c: float(period_rets[c]))
    laggard_ret = float(period_rets[laggard_lbl])
    leader_ret = float(period_rets[leader_lbl])
    spread_pp = leader_ret - laggard_ret

    if laggard_ret < 0 and leader_ret >= 0:
        laggard_phrase = f"**{laggard_lbl}**이(가) **{laggard_ret:+.2f}%**로 하락한 반면 **{leader_lbl}**은(는) **{leader_ret:+.2f}%**로 상승하여 격차가 **{spread_pp:.2f}%p** 벌어졌습니다."
    elif laggard_ret < 0 and leader_ret < 0:
        laggard_phrase = f"비교 기업 모두 하락한 가운데 **{laggard_lbl}**이(가) **{laggard_ret:+.2f}%**로 **{leader_lbl}**({leader_ret:+.2f}%)보다 **{spread_pp:.2f}%p 더 하락**했습니다."
    else:
        laggard_phrase = f"비교 기업 모두 상승한 가운데 **{laggard_lbl}**이(가) **{laggard_ret:+.2f}%**로 **{leader_lbl}**({leader_ret:+.2f}%) 대비 **{spread_pp:.2f}%p 덜 상승**했습니다."

    if has_meaningful_corr:
        corr_verdict = (
            f"✅ **상관관계 있음** — 등락률 상관계수 **{avg_ret_corr:+.2f}** ({corr_label}), "
            f"주가 추이 상관계수 **{avg_price_corr:+.2f}** ({price_corr_label}). "
            f"동조화 흐름 대비 현재 {laggard_phrase}"
        )
    else:
        corr_verdict = (
            f"ℹ️ **상관관계 낮음/독립적** — 등락률 상관계수 **{avg_ret_corr:+.2f}** ({corr_label}), "
            f"주가 추이 상관계수 **{avg_price_corr:+.2f}** ({price_corr_label}). "
            f"뚜렷한 동조화는 약하지만, 단순 상대 수익률 기준으로는 {laggard_phrase}"
        )

    # 진단 배너 출력
    st.markdown(
        f'<div style="background-color:#1e293b;border-left:5px solid {corr_color};'
        f'padding:12px 16px;border-radius:8px;margin-bottom:10px;color:#f1f5f9;font-size:13.5px;line-height:1.6;">'
        f"{corr_verdict}</div>",
        unsafe_allow_html=True,
    )

    # 종목별 상대 비교 진단 테이블
    comp_rows = []
    for lbl in labels:
        it = label_to_item[lbl]
        p_ret = float(period_rets[lbl])
        diff_grp = float(rel_vs_group[lbl])
        exp_r = expected_ret_map[lbl]
        res_r = residual_map[lbl]
        best_other, best_r = best_pair_corr_map[lbl]

        if n_firms == 2:
            other_lbl = [c for c in labels if c != lbl][0]
            other_ret = float(period_rets[other_lbl])
            diff_vs_peer = p_ret - other_ret
            if diff_vs_peer < -0.5:
                status_tag = f"🔻 상대 부진 ({other_lbl} 대비 {diff_vs_peer:+.2f}%p · {'더 하락' if p_ret < 0 else '덜 상승'})"
            elif diff_vs_peer > 0.5:
                status_tag = f"🔺 상대 강세 ({other_lbl} 대비 {diff_vs_peer:+.2f}%p)"
            else:
                status_tag = "⚖️ 유사 흐름"
        else:
            if diff_grp <= -2.0:
                status_tag = f"🔻 상대 부진 (평균 대비 {diff_grp:+.2f}%p · {'더 하락' if p_ret < 0 else '덜 상승'})"
            elif diff_grp >= 2.0:
                status_tag = f"🔺 상대 강세 (평균 대비 {diff_grp:+.2f}%p)"
            else:
                status_tag = "⚖️ 평균 수준"

        comp_rows.append({
            "기업명(코드)": lbl,
            "시작일 주가(원)": f"{float(sub_df[lbl].iloc[0]):,.0f}",
            "현재 주가(원)": f"{float(sub_df[lbl].iloc[-1]):,.0f}",
            f"기간 수익률({period_choice})": f"{p_ret:+.2f}%",
            "비교군 평균 대비": f"{diff_grp:+.2f}%p",
            "동조화 기대치 대비 괴리": f"{res_r:+.2f}%p" if has_meaningful_corr else f"{res_r:+.2f}%p (참고)",
            "최고 상관 종목(등락률 r)": f"{best_other} ({best_r:+.2f})" if np.isfinite(best_r) else "-",
            "상대 위치 진단": status_tag,
        })

    st.dataframe(pd.DataFrame(comp_rows), use_container_width=True, hide_index=True)

    # 차트 시각화: 좌측(누적 수익률 상대 비교 + 2종목 시 스프레드) / 우측(상관계수 히트맵 or 2종목 주가비율/산점도)
    col_left, col_right = st.columns([6.3, 3.7])

    with col_left:
        if n_firms == 2:
            fig_rel = make_subplots(
                rows=2,
                cols=1,
                shared_xaxes=True,
                vertical_spacing=0.08,
                row_heights=[0.66, 0.34],
            )
        else:
            fig_rel = make_subplots(rows=1, cols=1)

        for idx, lbl in enumerate(labels):
            color = COMPARE_PALETTE[idx % len(COMPARE_PALETTE)]
            fig_rel.add_trace(
                go.Scatter(
                    x=norm_ret_df.index,
                    y=norm_ret_df[lbl].values,
                    mode="lines",
                    name=f"{lbl} ({period_rets[lbl]:+.1f}%)",
                    line=dict(color=color, width=2.3),
                    hovertemplate=(
                        f"<b>{lbl}</b><br>"
                        "날짜: %{x|%Y-%m-%d}<br>"
                        "누적 수익률: %{y:+.2f}%<extra></extra>"
                    ),
                ),
                row=1,
                col=1,
            )

        fig_rel.add_hline(y=0.0, line=dict(color="#64748b", width=1.0, dash="dash"), row=1, col=1)

        if n_firms == 2:
            l0, l1 = labels[0], labels[1]
            spread_series = norm_ret_df[l0] - norm_ret_df[l1]
            fig_rel.add_trace(
                go.Scatter(
                    x=spread_series.index,
                    y=spread_series.values,
                    mode="lines",
                    name=f"수익률 격차 ({l0} - {l1})",
                    line=dict(color="#facc15", width=1.8),
                    fill="tozeroy",
                    fillcolor="rgba(250, 204, 21, 0.12)",
                    hovertemplate=(
                        "날짜: %{x|%Y-%m-%d}<br>"
                        f"격차 ({l0} - {l1}): " + "%{y:+.2f}%p<extra></extra>"
                    ),
                ),
                row=2,
                col=1,
            )
            fig_rel.add_hline(y=0.0, line=dict(color="#64748b", width=1.0, dash="dot"), row=2, col=1)
            fig_rel.update_yaxes(title_text="격차 (%p)", gridcolor="#1e293b", tickfont=dict(color="#cbd5e1", size=9.5), row=2, col=1)
            fig_rel.update_xaxes(tickformat="%Y-%m-%d", gridcolor="#1e293b", tickfont=dict(color="#cbd5e1", size=10), row=2, col=1)
        else:
            fig_rel.update_xaxes(tickformat="%Y-%m-%d", gridcolor="#1e293b", tickfont=dict(color="#cbd5e1", size=10), row=1, col=1)

        fig_rel.update_yaxes(
            title_text="누적 수익률 (%)",
            ticksuffix="%",
            gridcolor="#1e293b",
            tickfont=dict(color="#cbd5e1", size=10),
            row=1,
            col=1,
        )
        fig_rel.update_layout(
            title=dict(
                text=f"<b>기업 간 누적 수익률 상대 비교</b> ({period_choice} · 시작일=0%)",
                font=dict(size=14, color="#f8fafc"),
                x=0.02,
                y=0.96,
            ),
            paper_bgcolor="#0f172a",
            plot_bgcolor="#0f172a",
            height=430,
            margin=dict(l=52, r=24, t=56, b=42),
            legend=dict(
                orientation="h",
                yanchor="bottom",
                y=1.01,
                xanchor="right",
                x=1.0,
                font=dict(size=10.5, color="#e2e8f0"),
            ),
            hovermode="x unified",
        )
        st.plotly_chart(fig_rel, use_container_width=True, key=f"rel_inter_cumret_{timeframe}_{period_choice}")

    with col_right:
        if n_firms == 2:
            # 2개 기업일 때는 주가 비율(Price Ratio = A / B) 및 20봉 이동평균 밴드 표시
            l0, l1 = labels[0], labels[1]
            ratio_s = (sub_df[l0] / sub_df[l1].replace(0.0, np.nan)).dropna()
            ratio_ma = ratio_s.rolling(window=min(20, max(5, len(ratio_s) // 4)), min_periods=2).mean()
            ratio_mean = float(ratio_s.mean())
            curr_ratio = float(ratio_s.iloc[-1])
            ratio_vs_mean_pct = ((curr_ratio / ratio_mean) - 1.0) * 100.0 if ratio_mean != 0 else 0.0

            fig_side = go.Figure()
            fig_side.add_trace(
                go.Scatter(
                    x=ratio_s.index,
                    y=ratio_s.values,
                    mode="lines",
                    name=f"주가 비율 ({l0}/{l1})",
                    line=dict(color="#38bdf8", width=2.2),
                    hovertemplate="날짜: %{x|%Y-%m-%d}<br>상대 비율: %{y:.4f}<extra></extra>",
                )
            )
            fig_side.add_trace(
                go.Scatter(
                    x=ratio_ma.index,
                    y=ratio_ma.values,
                    mode="lines",
                    name="비율 이동평균",
                    line=dict(color="#f97316", width=1.6, dash="dash"),
                    hovertemplate="날짜: %{x|%Y-%m-%d}<br>이동평균: %{y:.4f}<extra></extra>",
                )
            )
            fig_side.add_hline(
                y=ratio_mean,
                line=dict(color="#22c55e", width=1.1, dash="dot"),
                annotation_text=f"기간 평균 ({ratio_vs_mean_pct:+.1f}%)",
                annotation_font=dict(color="#86efac", size=10),
            )
            fig_side.update_layout(
                title=dict(
                    text=f"<b>상대 주가 비율 ({l0} ÷ {l1})</b>",
                    font=dict(size=13.5, color="#f8fafc"),
                    x=0.03,
                    y=0.96,
                ),
                paper_bgcolor="#0f172a",
                plot_bgcolor="#0f172a",
                height=430,
                margin=dict(l=52, r=20, t=56, b=42),
                legend=dict(
                    orientation="h",
                    yanchor="bottom",
                    y=1.01,
                    xanchor="right",
                    x=1.0,
                    font=dict(size=10, color="#e2e8f0"),
                ),
                xaxis=dict(tickformat="%Y-%m-%d", gridcolor="#1e293b", tickfont=dict(color="#cbd5e1", size=9.5)),
                yaxis=dict(title=dict(text="주가 비율", font=dict(size=10, color="#94a3b8")), gridcolor="#1e293b", tickfont=dict(color="#cbd5e1", size=9.5)),
            )
            st.plotly_chart(fig_side, use_container_width=True, key=f"rel_inter_ratio_{timeframe}_{period_choice}")
        else:
            # 3개 이상일 때는 수익률 상관계수 히트맵 표시
            z_vals = ret_corr_mat.to_numpy(dtype=float)
            text_vals = [[f"{v:+.2f}" if np.isfinite(v) else "-" for v in row] for row in z_vals]
            fig_hm = go.Figure(
                data=go.Heatmap(
                    z=z_vals,
                    x=labels,
                    y=labels,
                    zmin=-1.0,
                    zmax=1.0,
                    colorscale="RdBu",
                    reversescale=False,
                    text=text_vals,
                    texttemplate="%{text}",
                    textfont=dict(size=11, color="#0f172a"),
                    hovertemplate="%{y} vs %{x}<br>등락률 상관계수: %{z:+.2f}<extra></extra>",
                )
            )
            fig_hm.update_layout(
                title=dict(
                    text="<b>기업 간 등락률 상관계수 행렬</b>",
                    font=dict(size=13.5, color="#f8fafc"),
                    x=0.03,
                    y=0.96,
                ),
                paper_bgcolor="#0f172a",
                plot_bgcolor="#0f172a",
                height=430,
                margin=dict(l=20, r=20, t=56, b=42),
                xaxis=dict(tickfont=dict(color="#cbd5e1", size=9.5), tickangle=-25),
                yaxis=dict(tickfont=dict(color="#cbd5e1", size=9.5), autorange="reversed"),
            )
            st.plotly_chart(fig_hm, use_container_width=True, key=f"rel_inter_heatmap_{timeframe}_{period_choice}")

    st.markdown("---")


def _render_company_header(item: dict) -> None:
    safe_name = item["name"].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    safe_code = item["code"].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    safe_mkt = item["market"].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    safe_bench = item["benchmark"].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    safe_stage = item["stage"].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    safe_tf = item["timeframe"].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    fnguide_url = item.get("fnguide_url") or _build_fnguide_url(item["code"])
    google_news_url = item.get("google_news_url") or _build_google_news_url(item["name"], item["code"])
    stage_color = item["stage_color"]

    breakout_badge = ""
    if item.get("is_breakout"):
        brk_d_str = str(item.get("latest_breakout_date_str") or "").strip()
        brk_txt = f"최근돌파: {brk_d_str}" if brk_d_str else "돌파"
        breakout_badge = (
            f'<span style="background-color:#f59e0b;color:#0f172a;padding:2px 8px;'
            f'border-radius:10px;font-size:11px;font-weight:800;flex-shrink:0;margin-left:6px;">'
            f"{brk_txt}</span>"
        )

    html = (
        f'<div style="display:flex;justify-content:space-between;align-items:center;'
        f'background-color:#1e293b;border-left:5px solid {stage_color};padding:9px 14px;'
        f'border-radius:8px;margin-bottom:6px;">'
        f'<div style="display:flex;align-items:center;flex-wrap:wrap;gap:6px;">'
        f'<span style="color:#f8fafc;font-weight:700;font-size:14px;">'
        f"[{safe_mkt} · {safe_tf} · vs {safe_bench}] {safe_name} ({safe_code})</span>"
        f'<a href="{fnguide_url}" target="_blank" rel="noopener noreferrer" style="'
        f"color:#38bdf8;background-color:rgba(56,189,248,0.14);border:1px solid rgba(56,189,248,0.45);"
        f'padding:1px 7px;border-radius:6px;font-size:11px;font-weight:700;text-decoration:none;line-height:1.4;">'
        f"FnGuide ↗</a>"
        f'<a href="{google_news_url}" target="_blank" rel="noopener noreferrer" style="'
        f"color:#fbbf24;background-color:rgba(251,191,36,0.14);border:1px solid rgba(251,191,36,0.45);"
        f'padding:1px 7px;border-radius:6px;font-size:11px;font-weight:700;text-decoration:none;line-height:1.4;">'
        f"구글뉴스 ↗</a>"
        f"{breakout_badge}</div>"
        f'<span style="background-color:{stage_color};color:#ffffff;padding:2px 10px;'
        f'border-radius:12px;font-size:12px;font-weight:700;flex-shrink:0;margin-left:8px;">'
        f"{safe_stage}</span></div>"
    )
    st.markdown(html, unsafe_allow_html=True)


def _build_plotly_chart(item: dict) -> go.Figure:
    s_close: pd.Series = item["series_close"]
    s_bench: pd.Series = item["series_bench"]
    s_vol: pd.Series = item["series_vol"]
    s_vol_ma4: pd.Series = item["series_vol_ma4"]
    s_ma: pd.Series = item["series_ma"]
    mrs_trend: pd.Series = item["rs"]
    rs_1p: pd.Series = item["rs_1p"]
    bench_label: str = str(item["benchmark"])
    ma_label: str = str(item["ma_label"])
    vol_ma_label: str = str(item["vol_ma_label"])
    vol_ratio_label: str = str(item["vol_ratio_label"])
    timeframe: str = str(item["timeframe"])
    stage_series: pd.Series = item["stage_series"]
    stage_blocks: list[dict] = item["stage_blocks"]
    is_breakout: bool = bool(item.get("is_breakout", False))
    brk_date_str: str = str(item.get("latest_breakout_date_str") or "")
    brk_dt_marker = item.get("latest_breakout_date")
    brk_px_marker = item.get("latest_breakout_price")

    fig = make_subplots(
        rows=3,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.055,
        row_heights=[0.54, 0.20, 0.26],
        specs=[[{"secondary_y": True}], [{"secondary_y": False}], [{"secondary_y": False}]],
    )

    for blk in stage_blocks:
        st_label = blk["stage"]
        style = STAGE_VISUAL_STYLE.get(st_label, STAGE_VISUAL_STYLE["데이터 부족"])
        x0 = blk["start_date"]
        x1 = blk["end_date"]
        span_bars = blk["end_idx"] - blk["start_idx"] + 1
        min_span = 4 if timeframe == "주봉" else 15

        fig.add_vrect(
            x0=x0,
            x1=x1,
            fillcolor=style["fill"],
            line_width=0,
            layer="below",
            row=1,
            col=1,
            secondary_y=False,
        )
        if span_bars >= min_span:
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
                    f"{timeframe} 종가: " + "%{y:,.0f}원<br>"
                    "단계: %{customdata}<extra></extra>"
                ),
            ),
            row=1,
            col=1,
            secondary_y=False,
        )

    fig.add_trace(
        go.Scatter(
            x=s_ma.index,
            y=s_ma.values,
            mode="lines",
            name=ma_label,
            line=dict(color="#f97316", width=2.2, dash="dash"),
            hovertemplate=f"날짜: %{{x|%Y-%m-%d}}<br>{ma_label}: %{{y:,.0f}}원<extra></extra>",
        ),
        row=1,
        col=1,
        secondary_y=False,
    )

    if s_bench is not None and not s_bench.empty and s_bench.notna().any():
        bench_aligned = s_bench.reindex(s_close.index).ffill().bfill()
        fig.add_trace(
            go.Scatter(
                x=bench_aligned.index,
                y=bench_aligned.values,
                mode="lines",
                name=f"{bench_label} 지수 (보조축)",
                line=dict(color="#38bdf8", width=1.8, dash="dot"),
                hovertemplate=(
                    "날짜: %{x|%Y-%m-%d}<br>"
                    f"{bench_label} 지수: " + "%{y:,.2f}pt<extra></extra>"
                ),
            ),
            row=1,
            col=1,
            secondary_y=True,
        )

    if is_breakout and brk_dt_marker is not None and brk_px_marker is not None:
        brk_ts = pd.Timestamp(brk_dt_marker)
        brk_x_val = brk_ts.to_pydatetime()
        marker_name = f"최근 돌파 ({brk_date_str})" if brk_date_str else "돌파 (Breakout)"
        box_label = f"<b>최근돌파 · {brk_date_str}</b>" if brk_date_str else "<b>돌파</b>"
        fig.add_trace(
            go.Scatter(
                x=[brk_x_val],
                y=[float(brk_px_marker)],
                mode="markers",
                name=marker_name,
                marker=dict(symbol="triangle-up", size=14, color="#facc15", line=dict(color="#0f172a", width=1.3)),
                hovertemplate=(
                    "최근 돌파 시기: %{x|%Y-%m-%d}<br>"
                    "돌파 시점 종가: %{y:,.0f}원<br>"
                    f"{vol_ratio_label}: {item.get('vol_ratio_4p', 0.0):.2f}배 ({ma_label} 돌파)<extra></extra>"
                ),
            ),
            row=1,
            col=1,
            secondary_y=False,
        )
        for xref_name, yref_name in [("x", "y domain"), ("x2", "y2 domain"), ("x3", "y3 domain")]:
            fig.add_shape(
                type="line",
                x0=brk_x_val,
                x1=brk_x_val,
                y0=0,
                y1=1,
                xref=xref_name,
                yref=yref_name,
                line=dict(color="#facc15", width=1.3, dash="dot"),
                opacity=0.85,
                layer="above",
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

    vol_arr = s_vol.to_numpy(dtype=float)
    close_arr = s_close.to_numpy(dtype=float)
    prev_close_arr = np.roll(close_arr, 1)
    prev_close_arr[0] = close_arr[0] if len(close_arr) > 0 else 0.0
    vol_colors = ["#22c55e" if c >= p else "#ef4444" for c, p in zip(close_arr, prev_close_arr)]

    fig.add_trace(
        go.Bar(
            x=s_vol.index,
            y=vol_arr,
            name=f"{timeframe} 거래량",
            marker=dict(color=vol_colors, opacity=0.75),
            hovertemplate="날짜: %{x|%Y-%m-%d}<br>거래량: %{y:,.0f}주<extra></extra>",
        ),
        row=2,
        col=1,
    )
    fig.add_trace(
        go.Scatter(
            x=s_vol_ma4.index,
            y=s_vol_ma4.to_numpy(dtype=float),
            mode="lines",
            name=vol_ma_label,
            line=dict(color="#38bdf8", width=1.5, dash="dot"),
            hovertemplate=f"날짜: %{{x|%Y-%m-%d}}<br>{vol_ma_label}: %{{y:,.0f}}주<extra></extra>",
        ),
        row=2,
        col=1,
    )

    mrs_arr = mrs_trend.to_numpy(dtype=float)
    mrs_finite = mrs_arr[np.isfinite(mrs_arr)]
    if mrs_finite.size > 0:
        abs_bound = max(abs(float(np.min(mrs_finite))), abs(float(np.max(mrs_finite))), 5.0)
        mrs_y_min = -abs_bound * 1.15
        mrs_y_max = abs_bound * 1.15
        fig.add_hrect(y0=0.0, y1=mrs_y_max, fillcolor="rgba(16, 185, 129, 0.08)", line_width=0, row=3, col=1)
        fig.add_hrect(y0=mrs_y_min, y1=0.0, fillcolor="rgba(239, 68, 68, 0.08)", line_width=0, row=3, col=1)
        fig.add_hline(y=0.0, line=dict(color="#38bdf8", width=1.2, dash="solid"), row=3, col=1)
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
                "1봉 등락률 비율: %{customdata:.2f}<extra></extra>"
            ),
        ),
        row=3,
        col=1,
    )

    ma_str = f"{item['curr_ma']:,.0f}" if pd.notna(item["curr_ma"]) else "-"
    mrs_str = f"{item['curr_rs']:+.2f}%" if pd.notna(item["curr_rs"]) else "-"
    bench_px_str = f"{item['curr_bench_px']:,.2f}pt" if pd.notna(item.get("curr_bench_px", np.nan)) else "-"
    vol_ratio_str = f"{item.get('vol_ratio_4p', 0.0):.2f}배"
    brk_part = f" | 최근 돌파일: {brk_date_str} (거래량 {vol_ratio_str})" if (is_breakout and brk_date_str) else ""

    footer_summary = (
        f"시장: {item['market']} ({timeframe} · 보조축 {bench_label}: {bench_px_str}) | 현재가: {item['curr_price']:,.0f}원 | "
        f"{ma_label}: {ma_str}원 ({item['dist_pct']:+.2f}%) | 거래량({vol_ratio_label}): {vol_ratio_str} | "
        f"Mansfield RS: {mrs_str}{brk_part}"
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
        font=dict(size=10.5, color="#94a3b8"),
    )

    fig.update_layout(
        title=dict(
            text=f"<b>{item['name']}</b> ({item['code']}) · {timeframe} (vs {bench_label})",
            font=dict(size=15, color="#f8fafc"),
            x=0.02,
            y=0.97,
        ),
        paper_bgcolor="#0f172a",
        plot_bgcolor="#0f172a",
        height=550,
        margin=dict(l=55, r=60, t=68, b=86),
        legend=dict(
            orientation="h",
            yanchor="bottom",
            y=1.01,
            xanchor="right",
            x=1.0,
            font=dict(size=10, color="#e2e8f0"),
        ),
        xaxis=dict(showgrid=True, gridcolor="#1e293b", tickfont=dict(color="#cbd5e1", size=10)),
        xaxis2=dict(showgrid=True, gridcolor="#1e293b", tickfont=dict(color="#cbd5e1", size=10)),
        xaxis3=dict(
            tickformat="%Y-%m-%d",
            tickangle=-30,
            showgrid=True,
            gridcolor="#1e293b",
            tickfont=dict(color="#cbd5e1", size=10),
        ),
        yaxis=dict(
            title=dict(text="주가 (원)", font=dict(size=10, color="#94a3b8")),
            showgrid=True,
            gridcolor="#1e293b",
            tickformat=",",
            tickfont=dict(color="#cbd5e1", size=10),
        ),
        yaxis2=dict(
            title=dict(text=f"{bench_label} (pt)", font=dict(size=10, color="#38bdf8")),
            showgrid=False,
            tickformat=",.0f",
            tickfont=dict(color="#38bdf8", size=9.5),
            overlaying="y",
            side="right",
        ),
        yaxis3=dict(
            title=dict(text="거래량", font=dict(size=10, color="#94a3b8")),
            showgrid=True,
            gridcolor="#1e293b",
            tickformat=",",
            tickfont=dict(color="#cbd5e1", size=9.5),
        ),
        yaxis4=dict(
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

    kr_keywords = ("nanum", "malgun", "noto sans cjk", "applegothic", "applesdgothic", "unbatang", "baekmuk")
    for f in fm.fontManager.ttflist:
        low_name = (f.name or "").lower()
        if any(k in low_name for k in kr_keywords) and Path(f.fname).exists():
            return f.fname

    if sys.platform.startswith("linux"):
        try:
            subprocess.run(["apt-get", "update", "-qq"], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)
            subprocess.run(["apt-get", "install", "-y", "-qq", "fonts-nanum"], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=40)
            for p in fm.findSystemFonts(fontpaths=["/usr/share/fonts"], fontext="ttf"):
                if "nanum" in Path(p).name.lower():
                    return p
        except Exception:
            pass

    return None


@st.cache_data(ttl=1800, show_spinner=False)
def _generate_pdf_bytes(items_serializable: list[dict], run_date_str: str, timeframe: str) -> bytes:
    font_path = _find_or_install_korean_font_path()
    kr_prop = fm.FontProperties(fname=font_path) if font_path else None

    if font_path:
        try:
            fm.fontManager.addfont(font_path)
            plt.rcParams["font.family"] = fm.FontProperties(fname=font_path).get_name()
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
            outer_gs = fig.add_gridspec(1, 2, wspace=0.28, left=0.06, right=0.97, top=0.87, bottom=0.10)

            title_text = f"주가 상대 비교 리포트 ({timeframe})  |  기준일: {run_date_str}  ({page_idx + 1}/{total_pages})"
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
                ma_label = str(item.get("ma_label", "30주선" if timeframe == "주봉" else "150일선"))
                dates = pd.to_datetime(item["dates"])
                closes = np.array(item["closes"], dtype=float)
                bench_vals = np.array(item.get("bench", [np.nan] * len(dates)), dtype=float)
                vols = np.array(item.get("vols", [0.0] * len(dates)), dtype=float)
                vol_ma4 = np.array(item.get("vol_ma4", [0.0] * len(dates)), dtype=float)
                ma_vals = np.array(item["ma"], dtype=float)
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
                    ax_top.plot(dates[i : i + 2], closes[i : i + 2], color=style["pdf_fill"], linewidth=1.5)

                ax_top.plot(dates, ma_vals, color="#ea580c", linewidth=1.3, linestyle="--", label=ma_label)

                ax_twin = ax_top.twinx()
                if np.isfinite(bench_vals).any():
                    ax_twin.plot(dates, bench_vals, color="#0284c7", linewidth=1.1, linestyle=":", label=bench_label)
                    ax_twin.tick_params(axis="y", labelsize=6.5, colors="#0284c7")

                ma_str = f"{item['curr_ma']:,.0f}" if pd.notna(item.get("curr_ma", np.nan)) else "-"
                mrs_str = f"{item['curr_rs']:+.2f}%" if pd.notna(item.get("curr_rs", np.nan)) else "-"
                short_name = str(item["name"])[:12]
                sub_title = (
                    f"{short_name}({item['code']}) [{item['stage'][:4]}] "
                    f"{item['curr_price']:,.0f}원 | {ma_label} {item['dist_pct']:+.1f}% | RS {mrs_str}"
                )
                if kr_prop:
                    ax_top.set_title(sub_title, fontsize=7.5, fontweight="bold", pad=5, loc="left", fontproperties=kr_prop)
                else:
                    ax_top.set_title(sub_title, fontsize=7.5, fontweight="bold", pad=5, loc="left")

                ax_top.tick_params(axis="x", labelbottom=False)
                ax_top.tick_params(axis="y", labelsize=7)
                ax_top.grid(True, linestyle="--", alpha=0.3)

                leg = ax_top.legend(loc="upper left", fontsize=6.5, frameon=True)
                if kr_prop and leg:
                    for txt in leg.get_texts():
                        txt.set_fontproperties(kr_prop)

                prev_c = np.roll(closes, 1)
                prev_c[0] = closes[0] if len(closes) > 0 else 0.0
                bar_colors = ["#22c55e" if c >= p else "#ef4444" for c, p in zip(closes, prev_c)]
                ax_vol.bar(dates, vols, width=1.2 if timeframe == "일봉" else 4.2, color=bar_colors, alpha=0.68)
                ax_vol.plot(dates, vol_ma4, color="#0284c7", linewidth=1.0, linestyle=":")
                ax_vol.tick_params(axis="x", labelbottom=False)
                ax_vol.tick_params(axis="y", labelsize=6.5)
                ax_vol.grid(True, linestyle="--", alpha=0.25)

                ax_bot.axhline(0.0, color="#2563eb", linewidth=0.8, linestyle="-", alpha=0.8)
                ax_bot.plot(dates, mrs_vals, color="#b45309", linewidth=1.2)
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

                bench_px_str = f"{item['curr_bench_px']:,.2f}pt" if pd.notna(item.get("curr_bench_px", np.nan)) else "-"
                foot_txt = (
                    f"{item['market']}({timeframe}) | {bench_label} {bench_px_str} | "
                    f"{ma_label} {ma_str}원 | 거래량 {item.get('vol_ratio_4p', 0.0):.1f}배"
                )
                foot_obj = ax_bot.text(0.0, -0.46, foot_txt, transform=ax_bot.transAxes, fontsize=6.8, color="#475569")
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
        st.markdown("## 📊 주가 상대 비교 (실제 주가 & 보조축 KOSPI/KOSDAQ)")
        st.caption(f"코스닥 기업은 코스닥 지수, 코스피 기업은 코스피 지수를 보조축에 배치 | 조회 시각: {run_timestamp}")
    with col_refresh:
        if st.button("🔄 데이터 새로고침", key="refresh_rel_price", use_container_width=True):
            st.cache_data.clear()
            st.rerun()

    col_tf, col_query, col_sort = st.columns([2.2, 4.8, 3.0])
    with col_tf:
        timeframe = st.radio(
            "차트 기준 선택",
            options=["일봉", "주봉"],
            index=0,
            horizontal=True,
            key="rel_timeframe_radio",
        )
    with col_query:
        raw_query = st.text_input(
            "기업명 또는 종목코드 입력 (쉼표/줄바꿈으로 여러 종목 가능)",
            value="삼성전자, 알테오젠",
            placeholder="예: 삼성전자, 알테오젠 또는 005930, 196170",
            key="rel_company_query_input",
        )
    with col_sort:
        sort_option = st.selectbox(
            "정렬 기준",
            [
                "입력 순서 유지",
                "Mansfield RS 높은 순",
                "주식 단계 오름차순 (1단계 → 4단계)",
                "이동평균선 대비 이격률 높은 순",
            ],
            index=0,
            key="rel_company_sort_option",
        )

    queries = [q.strip() for q in re.split(r"[,\n]+", raw_query or "") if q.strip()]
    if not queries:
        st.info("비교할 기업명 또는 종목코드를 입력해 주세요.")
        return

    listing_df = _load_krx_listing()
    kospi_daily = _fetch_index_history("KS11", "^KS11")
    kosdaq_daily = _fetch_index_history("KQ11", "^KQ11")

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
        st.warning(f"찾을 수 없는 기업/코드: {', '.join(not_found)}")

    if not resolved_list:
        return

    items: list[dict] = []
    failed_fetch: list[str] = []

    with st.spinner(f"{timeframe} 기준으로 주가 및 지수 데이터를 계산하는 중입니다..."):
        for code, name, market in resolved_list:
            ohlcv_df = _fetch_stock_ohlcv_history(code, market)
            item = _prepare_comparison_item(code, name, market, ohlcv_df, kospi_daily, kosdaq_daily, timeframe)
            if item is not None:
                items.append(item)
            else:
                failed_fetch.append(f"{name}({code})")

    if failed_fetch:
        st.warning(f"시세 데이터가 부족하거나 조회되지 않은 종목: {', '.join(failed_fetch)}")

    if not items:
        st.error("조회된 종목의 주가 데이터를 불러오지 못했습니다.")
        return

    # 1. 입력 기업 간 주가 상대 비교 및 상관관계 분석 (상단 먼저 배치)
    _render_inter_company_comparison(items, timeframe)

    # 2. 기존 프로그램 결과 (정렬, 종목 요약 테이블, PDF 다운로드, 2열 개별 차트)
    if sort_option == "Mansfield RS 높은 순":
        items.sort(key=lambda x: -(x["curr_rs"] if pd.notna(x["curr_rs"]) else -1e9))
    elif sort_option == "주식 단계 오름차순 (1단계 → 4단계)":
        items.sort(key=lambda x: (x["stage_order"], -x["dist_pct"], x["name"]))
    elif sort_option == "이동평균선 대비 이격률 높은 순":
        items.sort(key=lambda x: -x["dist_pct"])

    pdf_filename = f"주가_상대_비교_{timeframe}_{file_date_str}.pdf"
    serializable_for_pdf = [
        {
            "timeframe": it["timeframe"],
            "ma_label": it["ma_label"],
            "code": it["code"],
            "name": it["name"],
            "market": it["market"],
            "benchmark": it["benchmark"],
            "stage": it["stage"],
            "curr_price": it["curr_price"],
            "curr_bench_px": it["curr_bench_px"],
            "curr_ma": it["curr_ma"],
            "curr_rs": it["curr_rs"],
            "dist_pct": it["dist_pct"],
            "vol_ratio_4p": it["vol_ratio_4p"],
            "dates": [d.strftime("%Y-%m-%d") for d in it["series_close"].index],
            "closes": it["series_close"].tolist(),
            "bench": [float(v) if pd.notna(v) else np.nan for v in it["series_bench"].reindex(it["series_close"].index).tolist()],
            "vols": it["series_vol"].tolist(),
            "vol_ma4": [float(v) if pd.notna(v) else 0.0 for v in it["series_vol_ma4"].tolist()],
            "ma": it["series_ma"].tolist(),
            "stages": it["stage_series"].tolist(),
            "rs": [float(v) if pd.notna(v) else 0.0 for v in it["rs"].tolist()],
        }
        for it in items
    ]

    col_info, col_pdf = st.columns([7, 3])
    with col_info:
        st.markdown(f"### 📋 종목 요약 ({timeframe} 기준 · 총 {len(items)}개 기업)")
    with col_pdf:
        pdf_bytes = _generate_pdf_bytes(serializable_for_pdf, run_date_str, timeframe)
        st.download_button(
            label=f"📥 PDF 다운로드 ({pdf_filename})",
            data=pdf_bytes,
            file_name=pdf_filename,
            mime="application/pdf",
            use_container_width=True,
            key=f"download_rel_price_pdf_{timeframe}",
        )

    ma_col_name = items[0]["ma_label"]
    vol_col_name = f"거래량({items[0]['vol_ratio_label']})"

    summary_df = pd.DataFrame([
        {
            "기업명": it["name"],
            "종목코드": it["code"],
            "FnGuide": it["fnguide_url"],
            "구글뉴스": it["google_news_url"],
            "소속 시장": it["market"],
            "보조축 지수": it["benchmark"],
            "주식 단계": it["stage"],
            "현재가(원)": f"{it['curr_price']:,.0f}",
            f"{ma_col_name}(원)": f"{it['curr_ma']:,.0f}" if pd.notna(it["curr_ma"]) else "-",
            f"{ma_col_name} 대비(%)": f"{it['dist_pct']:+.2f}%",
            vol_col_name: f"{it.get('vol_ratio_4p', 0.0):.2f}배",
            "Mansfield RS(%)": f"{it['curr_rs']:+.2f}%" if pd.notna(it["curr_rs"]) else "-",
        }
        for it in items
    ])
    st.dataframe(
        summary_df,
        use_container_width=True,
        hide_index=True,
        column_config={
            "FnGuide": st.column_config.LinkColumn("FnGuide", display_text="기업정보 ↗"),
            "구글뉴스": st.column_config.LinkColumn("구글뉴스", display_text="뉴스검색 ↗"),
        },
    )

    st.markdown("---")

    for i in range(0, len(items), 2):
        cols = st.columns(2)
        for col_idx in range(2):
            item_idx = i + col_idx
            if item_idx >= len(items):
                break
            item = items[item_idx]
            with cols[col_idx]:
                _render_company_header(item)
                fig = _build_plotly_chart(item)
                st.plotly_chart(
                    fig,
                    use_container_width=True,
                    key=f"rel_price_chart_{timeframe}_{item['code']}_{item_idx}",
                )
