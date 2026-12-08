# modules/주가_상대_비교.py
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
MENU_NAME = "주가 상대 비교"

KST = ZoneInfo("Asia/Seoul")
FNGUIDE_URL_TEMPLATE = "https://wcomp.fnguide.com/?c_id=AA&menu_type=01&cmp_cd={code}"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Referer": "https://m.stock.naver.com/",
}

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

    # 선택 구간(2년) 시작점 기준 정규화(100) 및 상대성과(%) 계산
    base_stock = float(s_view.iloc[0]) if len(s_view) > 0 and float(s_view.iloc[0]) != 0 else np.nan
    norm_stock = (s_view / base_stock * 100.0) if np.isfinite(base_stock) else pd.Series(100.0, index=s_view.index)

    valid_b = b_view.dropna()
    if not valid_b.empty and float(valid_b.iloc[0]) != 0:
        base_bench = float(valid_b.iloc[0])
        norm_bench = b_view / base_bench * 100.0
        stock_ret_pct = ((s_view / base_stock) - 1.0) * 100.0 if np.isfinite(base_stock) else pd.Series(0.0, index=s_view.index)
        bench_ret_pct = ((b_view / base_bench) - 1.0) * 100.0
        excess_ret_series = stock_ret_pct - bench_ret_pct
        curr_stock_ret = float(stock_ret_pct.iloc[-1])
        curr_bench_ret = float(bench_ret_pct.iloc[-1])
        curr_excess_ret = float(excess_ret_series.iloc[-1])
        curr_bench_px = float(valid_b.iloc[-1])
    else:
        norm_bench = pd.Series(100.0, index=s_view.index)
        excess_ret_series = pd.Series(0.0, index=s_view.index)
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
        "norm_stock": norm_stock,
        "norm_bench": norm_bench,
        "excess_ret_series": excess_ret_series,
        "series_vol": v_view,
        "series_vol_ma4": v_ma4_view,
        "series_ma": ma_view,
        "rs": mrs_view,
        "rs_1p": rs_1p_view,
        "stage_series": stage_view,
        "stage_blocks": stage_blocks,
    }


def _render_company_header(item: dict) -> None:
    safe_name = item["name"].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    safe_code = item["code"].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    safe_mkt = item["market"].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    safe_bench = item["benchmark"].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    safe_stage = item["stage"].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    safe_tf = item["timeframe"].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    fnguide_url = item.get("fnguide_url") or _build_fnguide_url(item["code"])
    stage_color = item["stage_color"]

    excess_str = (
        f"초과수익: {item['curr_excess_ret']:+.1f}%p"
        if pd.notna(item.get("curr_excess_ret", np.nan))
        else ""
    )
    excess_badge = ""
    if excess_str:
        is_pos = float(item["curr_excess_ret"]) >= 0
        bg_c = "rgba(16, 185, 129, 0.18)" if is_pos else "rgba(239, 68, 68, 0.18)"
        fg_c = "#34d399" if is_pos else "#f87171"
        bd_c = "rgba(16, 185, 129, 0.45)" if is_pos else "rgba(239, 68, 68, 0.45)"
        excess_badge = (
            f'<span style="background-color:{bg_c};color:{fg_c};border:1px solid {bd_c};'
            f'padding:1px 7px;border-radius:6px;font-size:11px;font-weight:700;line-height:1.4;">'
            f"{excess_str}</span>"
        )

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
        f"{excess_badge}"
        f'<a href="{fnguide_url}" target="_blank" rel="noopener noreferrer" style="'
        f"color:#38bdf8;background-color:rgba(56,189,248,0.14);border:1px solid rgba(56,189,248,0.45);"
        f'padding:1px 7px;border-radius:6px;font-size:11px;font-weight:700;text-decoration:none;line-height:1.4;">'
        f"FnGuide ↗</a>"
        f"{breakout_badge}</div>"
        f'<span style="background-color:{stage_color};color:#ffffff;padding:2px 10px;'
        f'border-radius:12px;font-size:12px;font-weight:700;flex-shrink:0;margin-left:8px;">'
        f"{safe_stage}</span></div>"
    )
    st.markdown(html, unsafe_allow_html=True)


def _build_comparison_plotly_chart(item: dict, view_mode: str = "지수 추이 비교 (100 기준)") -> go.Figure:
    s_close: pd.Series = item["series_close"]
    s_vol: pd.Series = item["series_vol"]
    s_vol_ma4: pd.Series = item["series_vol_ma4"]
    s_ma: pd.Series = item["series_ma"]
    norm_stock: pd.Series = item["norm_stock"]
    norm_bench: pd.Series = item["norm_bench"]
    excess_s: pd.Series = item["excess_ret_series"]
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

    is_norm_mode = view_mode == "지수 추이 비교 (100 기준)"

    if is_norm_mode:
        seen_stages: set[str] = set()
        for blk in stage_blocks:
            s_idx = blk["start_idx"]
            e_idx = min(len(norm_stock) - 1, blk["end_idx"] + 1)
            seg_slice = norm_stock.iloc[s_idx : e_idx + 1]
            if seg_slice.empty:
                continue
            st_label = blk["stage"]
            style = STAGE_VISUAL_STYLE.get(st_label, STAGE_VISUAL_STYLE["데이터 부족"])
            show_leg = st_label not in seen_stages
            seen_stages.add(st_label)
            seg_stages = stage_series.iloc[s_idx : e_idx + 1].tolist()
            seg_raw_px = s_close.iloc[s_idx : e_idx + 1].tolist()

            fig.add_trace(
                go.Scatter(
                    x=seg_slice.index,
                    y=seg_slice.values,
                    mode="lines",
                    name=f"{item['name']} (100 기준)",
                    legendgroup=st_label,
                    showlegend=show_leg,
                    line=dict(color=style["line"], width=2.3),
                    customdata=list(zip(seg_stages, seg_raw_px)),
                    hovertemplate=(
                        "날짜: %{x|%Y-%m-%d}<br>"
                        "상대지수(100): %{y:.1f}<br>"
                        "종가: %{customdata[1]:,.0f}원<br>"
                        "단계: %{customdata[0]}<extra></extra>"
                    ),
                ),
                row=1,
                col=1,
            )

        fig.add_trace(
            go.Scatter(
                x=norm_bench.index,
                y=norm_bench.values,
                mode="lines",
                name=f"{bench_label} 지수 (100 기준)",
                line=dict(color="#38bdf8", width=2.0, dash="dash"),
                customdata=item["series_bench"].reindex(norm_bench.index).to_numpy(dtype=float),
                hovertemplate=(
                    "날짜: %{x|%Y-%m-%d}<br>"
                    f"{bench_label} 상대지수(100): " + "%{y:.1f}<br>"
                    f"{bench_label} 지수: " + "%{customdata:,.2f}<extra></extra>"
                ),
            ),
            row=1,
            col=1,
        )
        y1_title = "상대지수 (시작=100)"
        y1_tick_fmt = ".1f"
    else:
        fig.add_trace(
            go.Scatter(
                x=excess_s.index,
                y=excess_s.values,
                mode="lines",
                name=f"초과수익률 (vs {bench_label})",
                line=dict(color="#22c55e", width=2.3),
                hovertemplate=(
                    "날짜: %{x|%Y-%m-%d}<br>"
                    f"지수 대비 초과수익률: " + "%{y:+.2f}%p<extra></extra>"
                ),
            ),
            row=1,
            col=1,
        )
        fig.add_hline(y=0.0, line=dict(color="#94a3b8", width=1.1, dash="dash"), row=1, col=1)
        y1_title = f"초과수익률 vs {bench_label} (%p)"
        y1_tick_fmt = "+.1f"

    if is_breakout and brk_dt_marker is not None and brk_px_marker is not None and is_norm_mode:
        brk_ts = pd.Timestamp(brk_dt_marker)
        brk_x_val = brk_ts.to_pydatetime()
        brk_y_val = float(norm_stock.get(brk_ts, norm_stock.iloc[-1]))
        box_label = f"<b>최근돌파 · {brk_date_str}</b>" if brk_date_str else "<b>돌파</b>"
        fig.add_trace(
            go.Scatter(
                x=[brk_x_val],
                y=[brk_y_val],
                mode="markers",
                name=f"최근 돌파 ({brk_date_str})" if brk_date_str else "돌파",
                marker=dict(symbol="triangle-up", size=13, color="#facc15", line=dict(color="#0f172a", width=1.3)),
                hovertemplate=(
                    "최근 돌파 시기: %{x|%Y-%m-%d}<br>"
                    f"돌파 시점 종가: {float(brk_px_marker):,.0f}원<br>"
                    f"{vol_ratio_label}: {item.get('vol_ratio_4p', 0.0):.2f}배 ({ma_label} 돌파)<extra></extra>"
                ),
            ),
            row=1,
            col=1,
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
                line=dict(color="#facc15", width=1.2, dash="dot"),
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
    bench_ret_str = f"{item['curr_bench_ret']:+.1f}%" if pd.notna(item.get("curr_bench_ret", np.nan)) else "-"
    excess_foot_str = f"{item['curr_excess_ret']:+.1f}%p" if pd.notna(item.get("curr_excess_ret", np.nan)) else "-"
    vol_ratio_str = f"{item.get('vol_ratio_4p', 0.0):.2f}배"

    footer_summary = (
        f"시장: {item['market']} (기준: {bench_label} {bench_ret_str}) | 종목수익: {item['curr_stock_ret']:+.1f}% | "
        f"초과수익: {excess_foot_str} | 현재가: {item['curr_price']:,.0f}원 ({ma_label} {ma_str}원, {item['dist_pct']:+.1f}%) | "
        f"Mansfield RS: {mrs_str} | 거래량: {vol_ratio_str}"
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
            text=f"<b>{item['name']}</b> ({item['code']}) vs <b>{bench_label}</b> · {timeframe}",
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
            title=dict(text=y1_title, font=dict(size=10, color="#94a3b8")),
            showgrid=True,
            gridcolor="#1e293b",
            tickformat=y1_tick_fmt,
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
            outer_gs = fig.add_gridspec(1, 2, wspace=0.22, left=0.06, right=0.98, top=0.87, bottom=0.10)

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
                dates = pd.to_datetime(item["dates"])
                closes = np.array(item["closes"], dtype=float)
                norm_s = np.array(item.get("norm_stock", [100.0] * len(dates)), dtype=float)
                norm_b = np.array(item.get("norm_bench", [100.0] * len(dates)), dtype=float)
                vols = np.array(item.get("vols", [0.0] * len(dates)), dtype=float)
                vol_ma4 = np.array(item.get("vol_ma4", [0.0] * len(dates)), dtype=float)
                mrs_vals = (
                    pd.Series(item.get("rs", [0.0] * len(dates)), dtype=float)
                    .interpolate(method="linear", limit_direction="both")
                    .to_numpy(dtype=float)
                )

                ax_top.plot(dates, norm_s, color="#16a34a", linewidth=1.6, label=f"{item['name']}(100)")
                ax_top.plot(dates, norm_b, color="#0284c7", linewidth=1.3, linestyle="--", label=f"{bench_label}(100)")

                excess_val = item.get("curr_excess_ret", np.nan)
                exc_str = f"{excess_val:+.1f}%p" if pd.notna(excess_val) else "-"
                mrs_str = f"{item['curr_rs']:+.2f}%" if pd.notna(item.get("curr_rs", np.nan)) else "-"
                short_name = str(item["name"])[:12]
                sub_title = f"{short_name}({item['code']}) vs {bench_label} | 초과 {exc_str} | RS {mrs_str}"
                if kr_prop:
                    ax_top.set_title(sub_title, fontsize=7.6, fontweight="bold", pad=5, loc="left", fontproperties=kr_prop)
                else:
                    ax_top.set_title(sub_title, fontsize=7.6, fontweight="bold", pad=5, loc="left")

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

                foot_txt = (
                    f"{item['market']}({timeframe} · vs {bench_label}) | 현재가 {item['curr_price']:,.0f}원 | "
                    f"종목 {item['curr_stock_ret']:+.1f}% vs 지수 {item['curr_bench_ret']:+.1f}%"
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
        st.markdown("## 📊 주가 상대 비교 (KOSPI / KOSDAQ 지수 대비)")
        st.caption(f"코스닥 기업은 KOSDAQ 지수, 코스피 기업은 KOSPI 지수와 비교 | 조회 시각: {run_timestamp}")
    with col_refresh:
        if st.button("🔄 데이터 새로고침", key="refresh_rel_price", use_container_width=True):
            st.cache_data.clear()
            st.rerun()

    col_tf, col_mode, col_query = st.columns([2.2, 3.3, 4.5])
    with col_tf:
        timeframe = st.radio(
            "차트 기준 선택",
            options=["일봉", "주봉"],
            index=0,
            horizontal=True,
            key="rel_timeframe_radio",
        )
    with col_mode:
        view_mode = st.radio(
            "비교 차트 표시",
            options=["지수 추이 비교 (100 기준)", "초과수익률 추이 (%p)"],
            index=0,
            horizontal=True,
            key="rel_view_mode_radio",
        )
    with col_query:
        raw_query = st.text_input(
            "기업명 또는 종목코드 입력 (쉼표/줄바꿈으로 여러 종목 가능)",
            value="삼성전자, 알테오젠",
            placeholder="예: 삼성전자, 알테오젠 또는 005930, 196170",
            key="rel_company_query_input",
        )

    col_sort, _ = st.columns([3.5, 6.5])
    with col_sort:
        sort_option = st.selectbox(
            "정렬 기준",
            [
                "입력 순서 유지",
                "지수 대비 초과수익률 높은 순",
                "Mansfield RS 높은 순",
                "주식 단계 오름차순 (1단계 → 4단계)",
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

    with st.spinner(f"{timeframe} 기준으로 종목 및 소속 시장 지수 비교 데이터를 계산하는 중입니다..."):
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

    if sort_option == "지수 대비 초과수익률 높은 순":
        items.sort(key=lambda x: -(x["curr_excess_ret"] if pd.notna(x["curr_excess_ret"]) else -1e9))
    elif sort_option == "Mansfield RS 높은 순":
        items.sort(key=lambda x: -(x["curr_rs"] if pd.notna(x["curr_rs"]) else -1e9))
    elif sort_option == "주식 단계 오름차순 (1단계 → 4단계)":
        items.sort(key=lambda x: (x["stage_order"], -x["dist_pct"], x["name"]))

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
            "curr_ma": it["curr_ma"],
            "curr_rs": it["curr_rs"],
            "curr_stock_ret": it["curr_stock_ret"],
            "curr_bench_ret": it["curr_bench_ret"],
            "curr_excess_ret": it["curr_excess_ret"],
            "dist_pct": it["dist_pct"],
            "dates": [d.strftime("%Y-%m-%d") for d in it["series_close"].index],
            "closes": it["series_close"].tolist(),
            "norm_stock": it["norm_stock"].tolist(),
            "norm_bench": it["norm_bench"].tolist(),
            "vols": it["series_vol"].tolist(),
            "vol_ma4": [float(v) if pd.notna(v) else 0.0 for v in it["series_vol_ma4"].tolist()],
            "rs": [float(v) if pd.notna(v) else 0.0 for v in it["rs"].tolist()],
        }
        for it in items
    ]

    col_info, col_pdf = st.columns([7, 3])
    with col_info:
        st.markdown(f"### 📋 지수 대비 상대 성과 요약 ({timeframe} · 2년 기준 · 총 {len(items)}개 기업)")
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

    summary_df = pd.DataFrame([
        {
            "기업명": it["name"],
            "종목코드": it["code"],
            "FnGuide": it["fnguide_url"],
            "소속 시장": it["market"],
            "비교 지수": it["benchmark"],
            "현재가(원)": f"{it['curr_price']:,.0f}",
            "종목 수익률": f"{it['curr_stock_ret']:+.1f}%",
            "지수 수익률": f"{it['curr_bench_ret']:+.1f}%" if pd.notna(it["curr_bench_ret"]) else "-",
            "초과수익률": f"{it['curr_excess_ret']:+.1f}%p" if pd.notna(it["curr_excess_ret"]) else "-",
            "Mansfield RS": f"{it['curr_rs']:+.2f}%" if pd.notna(it["curr_rs"]) else "-",
            "주식 단계": it["stage"],
        }
        for it in items
    ])
    st.dataframe(
        summary_df,
        use_container_width=True,
        hide_index=True,
        column_config={
            "FnGuide": st.column_config.LinkColumn("FnGuide", display_text="기업정보 ↗"),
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
                fig = _build_comparison_plotly_chart(item, view_mode=view_mode)
                st.plotly_chart(
                    fig,
                    use_container_width=True,
                    key=f"rel_price_chart_{timeframe}_{view_mode}_{item['code']}_{item_idx}",
                )
