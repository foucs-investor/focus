# 13_RS.py
from datetime import datetime, timedelta
from io import BytesIO
from pathlib import Path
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
import streamlit as st
import yfinance as yf

MENU_NAME = "기업별 RS"
KST = ZoneInfo("Asia/Seoul")

STAGE_1 = "1단계 (바닥/기초)"
STAGE_2 = "2단계 (상승 국면)"
STAGE_3 = "3단계 (천장/횡보)"
STAGE_4 = "4단계 (하락 국면)"
STAGE_NA = "데이터 부족"

STAGE_VISUAL_STYLE: dict[str, dict[str, str]] = {
    STAGE_1: {
        "line": "#10b981",
        "fill": "rgba(16, 185, 129, 0.10)",
        "pdf_fill": "#10b981",
        "short": "1단계 (S1)",
    },
    STAGE_2: {
        "line": "#22c55e",
        "fill": "rgba(34, 197, 94, 0.14)",
        "pdf_fill": "#22c55e",
        "short": "2단계 (S2)",
    },
    STAGE_3: {
        "line": "#f59e0b",
        "fill": "rgba(245, 158, 11, 0.12)",
        "pdf_fill": "#f59e0b",
        "short": "3단계 (S3)",
    },
    STAGE_4: {
        "line": "#ef4444",
        "fill": "rgba(239, 68, 68, 0.12)",
        "pdf_fill": "#ef4444",
        "short": "4단계 (S4)",
    },
    STAGE_NA: {
        "line": "#94a3b8",
        "fill": "rgba(148, 163, 184, 0.08)",
        "pdf_fill": "#94a3b8",
        "short": "N/A",
    },
}


def _normalize_market_label(raw_market: str) -> str:
    m = (raw_market or "").strip().upper()
    if "KOSDAQ GLOBAL" in m:
        return "KOSDAQ GLOBAL"
    if "KOSDAQ" in m or m in {"KQ", "코스닥"}:
        return "KOSDAQ"
    if "KOSPI" in m or m in {"KS", "STK", "코스피", "유가증권"}:
        return "KOSPI"
    return "KOSPI"


def _is_kosdaq_market(market: str) -> bool:
    m = (market or "").strip().upper()
    return "KOSDAQ" in m or m in {"KQ", "코스닥"}


@st.cache_data(ttl=3600, show_spinner=False)
def _load_krx_listing() -> pd.DataFrame:
    """KRX 전체 상장종목(종목코드, 종목명, 시장구분) 조회"""
    try:
        import FinanceDataReader as fdr

        df = fdr.StockListing("KRX")
        if isinstance(df, pd.DataFrame) and not df.empty:
            cols = {str(c).strip().lower(): c for c in df.columns}
            code_col = cols.get("code") or cols.get("symbol") or cols.get("종목코드")
            name_col = cols.get("name") or cols.get("종목명")
            mkt_col = cols.get("market") or cols.get("시장구분") or cols.get("시장")

            if code_col and name_col:
                out = pd.DataFrame({
                    "code": df[code_col].astype(str).str.strip().str.zfill(6),
                    "name": df[name_col].astype(str).str.strip(),
                    "market": (
                        df[mkt_col].astype(str).map(_normalize_market_label)
                        if mkt_col
                        else "KOSPI"
                    ),
                })
                out = out[out["code"].str.len() == 6].drop_duplicates(subset=["code"], keep="first")
                if not out.empty:
                    return out.reset_index(drop=True)
    except Exception:
        pass

    try:
        from pykrx import stock as pykrx_stock

        today_str = datetime.now(KST).strftime("%Y%m%d")
        rows: list[dict] = []
        for mkt_code, mkt_label in [("KOSPI", "KOSPI"), ("KOSDAQ", "KOSDAQ")]:
            tickers = pykrx_stock.get_market_ticker_list(today_str, market=mkt_code)
            for t in tickers:
                t_str = str(t).strip().zfill(6)
                t_name = str(pykrx_stock.get_market_ticker_name(t_str) or "").strip()
                if t_str and t_name:
                    rows.append({"code": t_str, "name": t_name, "market": mkt_label})
        if rows:
            return pd.DataFrame(rows).drop_duplicates(subset=["code"], keep="first").reset_index(drop=True)
    except Exception:
        pass

    return pd.DataFrame(columns=["code", "name", "market"])


def _resolve_target_entry(raw_part: str, listing_df: pd.DataFrame) -> tuple[str, str, str] | None:
    """
    입력 토큰을 (종목코드, 종목명, 시장구분)으로 변환
    지원 형식:
      - 종목명만 입력: "삼성전자", "SK하이닉스"
      - 종목코드만 입력: "005930", "000660"
      - 기존 콜론 형식: "005930:삼성전자:KOSPI" 또는 "삼성전자:KOSDAQ"
    """
    part = (raw_part or "").strip()
    if not part:
        return None

    segs = [s.strip() for s in part.split(":")]

    if len(segs) >= 2:
        first_clean = "".join(ch for ch in segs[0] if ch.isalnum())
        if first_clean.isdigit() or len(first_clean) == 6:
            code = first_clean.zfill(6) if first_clean.isdigit() else first_clean.upper()
            name = segs[1] if segs[1] else code
            market = _normalize_market_label(segs[2]) if len(segs) >= 3 and segs[2] else "KOSPI"
            if not listing_df.empty:
                matched = listing_df[listing_df["code"] == code]
                if not matched.empty:
                    if not segs[1]:
                        name = str(matched.iloc[0]["name"])
                    if not (len(segs) >= 3 and segs[2]):
                        market = str(matched.iloc[0]["market"])
            return code, name, market

        name_token = segs[0]
        if not listing_df.empty and name_token:
            exact = listing_df[listing_df["name"].str.lower() == name_token.lower()]
            if not exact.empty:
                row = exact.iloc[0]
                return str(row["code"]), str(row["name"]), _normalize_market_label(segs[1] or str(row["market"]))

    alnum_only = "".join(ch for ch in part if ch.isalnum())
    if (part.isdigit() and len(part) <= 6) or (len(alnum_only) == 6 and alnum_only.isalnum()):
        code = alnum_only.zfill(6) if alnum_only.isdigit() else alnum_only.upper()
        name = code
        market = "KOSPI"
        if not listing_df.empty:
            matched = listing_df[listing_df["code"] == code]
            if not matched.empty:
                name = str(matched.iloc[0]["name"])
                market = str(matched.iloc[0]["market"])
        return code, name, market

    if not listing_df.empty:
        q_low = part.lower().strip()
        q_nospace = q_low.replace(" ", "")

        exact = listing_df[listing_df["name"].str.lower().str.strip() == q_low]
        if exact.empty:
            exact = listing_df[listing_df["name"].str.lower().str.replace(" ", "", regex=False) == q_nospace]
        if not exact.empty:
            row = exact.iloc[0]
            return str(row["code"]), str(row["name"]), str(row["market"])

        contains = listing_df[listing_df["name"].str.lower().str.contains(q_low, regex=False, na=False)]
        if not contains.empty:
            contains_sorted = contains.assign(_len=contains["name"].str.len()).sort_values("_len")
            row = contains_sorted.iloc[0]
            return str(row["code"]), str(row["name"]), str(row["market"])

    return None


def _extract_close_and_volume(df: pd.DataFrame) -> tuple[pd.Series, pd.Series]:
    if df is None or df.empty:
        return pd.Series(dtype=float), pd.Series(dtype=float)

    work = df.copy()
    if isinstance(work.columns, pd.MultiIndex):
        work.columns = work.columns.get_level_values(0)
    work.index = pd.to_datetime(work.index)
    work = work.loc[~work.index.duplicated(keep="last")].sort_index()

    col_map = {str(c).strip().lower(): c for c in work.columns}
    close_col = col_map.get("close") or col_map.get("adj close")
    vol_col = col_map.get("volume") or col_map.get("vol")

    if close_col is None:
        return pd.Series(dtype=float), pd.Series(dtype=float)

    close_s = pd.to_numeric(work[close_col], errors="coerce").dropna()
    if close_s.empty:
        return pd.Series(dtype=float), pd.Series(dtype=float)

    if vol_col is not None:
        vol_s = pd.to_numeric(work[vol_col], errors="coerce").reindex(close_s.index).fillna(0.0)
    else:
        vol_s = pd.Series(0.0, index=close_s.index, dtype=float)

    return close_s, vol_s


@st.cache_data(ttl=1800, show_spinner=False)
def _fetch_benchmarks_daily() -> tuple[pd.Series, pd.Series]:
    end_dt = datetime.now(KST).replace(tzinfo=None)
    start_dt = end_dt - timedelta(days=365 * 4 + 200)

    def _load_one(fdr_sym: str, yf_sym: str) -> pd.Series:
        try:
            import FinanceDataReader as fdr

            df_f = fdr.DataReader(fdr_sym, start_dt.strftime("%Y-%m-%d"))
            if isinstance(df_f, pd.DataFrame) and not df_f.empty and "Close" in df_f.columns:
                df_f.index = pd.to_datetime(df_f.index)
                s = pd.to_numeric(df_f["Close"], errors="coerce").dropna()
                if len(s) >= 30:
                    return s.loc[~s.index.duplicated(keep="last")].sort_index()
        except Exception:
            pass

        try:
            df_y = yf.download(
                yf_sym,
                start=start_dt,
                end=end_dt + timedelta(days=1),
                auto_adjust=True,
                progress=False,
            )
            if isinstance(df_y, pd.DataFrame) and not df_y.empty:
                if isinstance(df_y.columns, pd.MultiIndex):
                    df_y.columns = df_y.columns.get_level_values(0)
                if "Close" in df_y.columns:
                    s = pd.to_numeric(df_y["Close"], errors="coerce").dropna()
                    if not s.empty:
                        return s.loc[~s.index.duplicated(keep="last")].sort_index()
        except Exception:
            pass

        return pd.Series(dtype=float)

    return _load_one("KS11", "^KS11"), _load_one("KQ11", "^KQ11")


@st.cache_data(ttl=1800, show_spinner=False)
def _fetch_stock_daily_ohlcv(code: str, market: str) -> pd.DataFrame:
    end_dt = datetime.now(KST).replace(tzinfo=None)
    start_dt = end_dt - timedelta(days=365 * 4 + 200)

    close_s = pd.Series(dtype=float)
    vol_s = pd.Series(dtype=float)

    try:
        import FinanceDataReader as fdr

        fdr_df = fdr.DataReader(code, start_dt.strftime("%Y-%m-%d"))
        close_s, vol_s = _extract_close_and_volume(fdr_df)
    except Exception:
        pass

    has_valid_vol = (not vol_s.empty) and (float(vol_s.fillna(0.0).sum()) > 0.0)
    has_enough_daily = len(close_s) >= 240

    if not has_enough_daily or not has_valid_vol:
        suffixes = [".KQ", ".KS"] if _is_kosdaq_market(market) else [".KS", ".KQ"]
        for sfx in suffixes:
            try:
                yf_df = yf.download(
                    f"{code}{sfx}",
                    start=start_dt,
                    end=end_dt + timedelta(days=1),
                    auto_adjust=True,
                    progress=False,
                )
                yf_c, yf_v = _extract_close_and_volume(yf_df)
                if not yf_c.empty:
                    if len(yf_c) > len(close_s):
                        close_s = yf_c
                    if not has_valid_vol and not yf_v.empty and float(yf_v.fillna(0.0).sum()) > 0.0:
                        vol_s = yf_v.reindex(close_s.index).fillna(0.0)
                        has_valid_vol = True
                    if len(close_s) >= 240 and has_valid_vol:
                        break
            except Exception:
                continue

    if close_s.empty:
        return pd.DataFrame(columns=["Close", "Volume"])

    vol_s = (
        pd.Series(0.0, index=close_s.index, dtype=float)
        if vol_s.empty
        else vol_s.reindex(close_s.index).fillna(0.0)
    )
    return pd.DataFrame({"Close": close_s, "Volume": vol_s})


def _compute_mansfield_rs(s_weekly: pd.Series, bench_daily: pd.Series) -> tuple[pd.Series, pd.Series]:
    s_clean = pd.to_numeric(s_weekly, errors="coerce").ffill().bfill()
    if bench_daily is None or bench_daily.empty:
        return (
            pd.Series(0.0, index=s_weekly.index, dtype=float),
            pd.Series(1.0, index=s_weekly.index, dtype=float),
        )

    b_clean = pd.to_numeric(bench_daily, errors="coerce").ffill().bfill()
    bench_weekly = b_clean.resample("W-FRI").last().ffill().bfill().reindex(s_weekly.index).ffill().bfill()

    rs_ratio = (s_clean / bench_weekly.replace(0.0, np.nan)).replace([np.inf, -np.inf], np.nan).ffill().bfill()
    rs_ma52 = rs_ratio.rolling(window=52, min_periods=12).mean()
    mrs = ((rs_ratio / rs_ma52.replace(0.0, np.nan)) - 1.0) * 100.0
    mrs = mrs.replace([np.inf, -np.inf], np.nan).interpolate(method="linear", limit_direction="both").fillna(0.0)

    t_1w = s_clean.pct_change(1)
    b_1w = bench_weekly.pct_change(1)
    denom = np.where(b_1w.abs() >= 1e-5, b_1w, np.where(b_1w >= 0, 1e-5, -1e-5))
    rs_1w_ratio = pd.Series(t_1w.to_numpy(dtype=float) / denom, index=s_weekly.index, dtype=float)
    rs_1w_ratio = rs_1w_ratio.replace([np.inf, -np.inf], np.nan).interpolate(method="linear", limit_direction="both").fillna(1.0)
    return mrs, rs_1w_ratio


def _compute_daily_mansfield_rs(s_daily: pd.Series, bench_daily: pd.Series) -> tuple[pd.Series, pd.Series]:
    s_clean = pd.to_numeric(s_daily, errors="coerce").ffill().bfill()
    if bench_daily is None or bench_daily.empty:
        return (
            pd.Series(0.0, index=s_daily.index, dtype=float),
            pd.Series(1.0, index=s_daily.index, dtype=float),
        )

    b_clean = pd.to_numeric(bench_daily, errors="coerce").ffill().bfill()
    b_aligned = b_clean.reindex(s_clean.index).ffill().bfill()

    rs_ratio = (s_clean / b_aligned.replace(0.0, np.nan)).replace([np.inf, -np.inf], np.nan).ffill().bfill()
    min_p = min(200, max(20, len(s_clean) // 2))
    rs_ma200 = rs_ratio.rolling(window=200, min_periods=min_p).mean()
    mrs = ((rs_ratio / rs_ma200.replace(0.0, np.nan)) - 1.0) * 100.0
    mrs = mrs.replace([np.inf, -np.inf], np.nan).interpolate(method="linear", limit_direction="both").fillna(0.0)

    t_1d = s_clean.pct_change(1)
    b_1d = b_aligned.pct_change(1)
    denom = np.where(b_1d.abs() >= 1e-5, b_1d, np.where(b_1d >= 0, 1e-5, -1e-5))
    rs_1d_ratio = pd.Series(t_1d.to_numpy(dtype=float) / denom, index=s_clean.index, dtype=float)
    rs_1d_ratio = rs_1d_ratio.replace([np.inf, -np.inf], np.nan).interpolate(method="linear", limit_direction="both").fillna(1.0)
    return mrs, rs_1d_ratio


def _classify_stage_sequence(
    series_close: pd.Series, ma_line: pd.Series, slope_lookback: int = 4, slope_threshold: float = 0.15
) -> list[str]:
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
            stages.append(STAGE_NA)
            continue

        ma_slope_pct = ((m_val - prev_m) / prev_m * 100.0) if prev_m > 0 else 0.0
        if c_val >= m_val and ma_slope_pct > slope_threshold:
            stage = STAGE_2
            prev_trend = "2단계"
        elif c_val < m_val and ma_slope_pct < -slope_threshold:
            stage = STAGE_4
            prev_trend = "4단계"
        else:
            if prev_trend == "2단계":
                stage = STAGE_3
            elif prev_trend == "4단계":
                stage = STAGE_1
            else:
                stage = STAGE_3 if c_val >= m_val else STAGE_1
        stages.append(stage)
    return stages


def _build_stage_blocks(series_close: pd.Series, stages: list[str]) -> list[dict]:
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


def _find_most_recent_breakout(
    s_series: pd.Series,
    ma_line: pd.Series,
    vol_series: pd.Series,
    vol_lookback: int = 20,
    vol_mult: float = 2.0,
) -> dict:
    n = len(s_series)
    curr_vol_last = float(vol_series.iloc[-1]) if n > 0 and not vol_series.empty else 0.0
    prior_vol_last = vol_series.iloc[-(vol_lookback + 1) : -1] if n >= (vol_lookback + 1) else vol_series.iloc[:-1]
    avg_prior_last = float(prior_vol_last.mean()) if not prior_vol_last.empty else 0.0
    last_ratio = (curr_vol_last / avg_prior_last) if avg_prior_last > 0 else 0.0

    if n < 2 or vol_series.empty:
        return {
            "has_recent_breakout": False,
            "latest_breakout_date": None,
            "latest_breakout_date_str": None,
            "latest_breakout_price": None,
            "latest_breakout_vol_ratio": float(last_ratio),
        }

    for pos in range(n - 1, 0, -1):
        curr_close = float(s_series.iloc[pos])
        prev_close = float(s_series.iloc[pos - 1])
        curr_ma = float(ma_line.iloc[pos]) if pd.notna(ma_line.iloc[pos]) else np.nan
        prev_ma = float(ma_line.iloc[pos - 1]) if pd.notna(ma_line.iloc[pos - 1]) else np.nan

        crossed_ma = bool(np.isfinite(curr_ma) and np.isfinite(prev_ma) and prev_close <= prev_ma and curr_close >= curr_ma)
        if not crossed_ma:
            continue

        curr_vol = float(vol_series.iloc[pos])
        prior_start = max(0, pos - vol_lookback)
        prior_vol = vol_series.iloc[prior_start:pos]
        avg_prior_vol = float(prior_vol.mean()) if not prior_vol.empty else 0.0
        vol_ratio = (curr_vol / avg_prior_vol) if avg_prior_vol > 0 else 0.0

        if vol_ratio >= vol_mult:
            dt_obj = pd.Timestamp(s_series.index[pos])
            return {
                "has_recent_breakout": True,
                "latest_breakout_date": dt_obj,
                "latest_breakout_date_str": dt_obj.strftime("%Y-%m-%d"),
                "latest_breakout_price": curr_close,
                "latest_breakout_vol_ratio": float(vol_ratio),
            }

    return {
        "has_recent_breakout": False,
        "latest_breakout_date": None,
        "latest_breakout_date_str": None,
        "latest_breakout_price": None,
        "latest_breakout_vol_ratio": float(last_ratio),
    }


def _prepare_daily_200ma_payload(
    s_daily_full: pd.Series, v_daily_full: pd.Series, bench_daily_full: pd.Series, bench_label: str
) -> dict | None:
    if s_daily_full is None or len(s_daily_full) < 20:
        return None

    v_aligned_full = pd.to_numeric(v_daily_full, errors="coerce").reindex(s_daily_full.index).fillna(0.0)
    d_vol_ma20_full = v_aligned_full.shift(1).rolling(window=20, min_periods=1).mean().fillna(0.0)

    min_ma200_periods = min(200, max(20, len(s_daily_full) // 2))
    ma200_full = s_daily_full.rolling(window=200, min_periods=min_ma200_periods).mean()
    mrs_full, rs_1d_full = _compute_daily_mansfield_rs(s_daily_full, bench_daily_full)
    stage_full = pd.Series(
        _classify_stage_sequence(s_daily_full, ma200_full, slope_lookback=20, slope_threshold=0.25),
        index=s_daily_full.index,
        dtype=str,
    )

    chart_cutoff = s_daily_full.index.max() - pd.DateOffset(years=2)
    mask_2y = s_daily_full.index >= chart_cutoff
    if mask_2y.sum() < 20:
        mask_2y = pd.Series(True, index=s_daily_full.index)

    s_daily = s_daily_full.loc[mask_2y]
    d_vol = v_aligned_full.loc[mask_2y]
    d_vol_ma20 = d_vol_ma20_full.loc[mask_2y]
    ma200 = ma200_full.loc[mask_2y]
    mrs = mrs_full.loc[mask_2y]
    rs_1d = rs_1d_full.loc[mask_2y]
    stage_series = stage_full.loc[mask_2y]
    stage_blocks = _build_stage_blocks(s_daily, stage_series.tolist())

    curr_stage = str(stage_series.iloc[-1]) if not stage_series.empty else STAGE_NA
    stage_color = STAGE_VISUAL_STYLE.get(curr_stage, STAGE_VISUAL_STYLE[STAGE_NA])["line"]
    curr_price = float(s_daily.iloc[-1])
    curr_ma200 = float(ma200.dropna().iloc[-1]) if not ma200.dropna().empty else np.nan
    curr_mrs = float(mrs.iloc[-1]) if not mrs.empty else np.nan
    curr_rs_1d = float(rs_1d.iloc[-1]) if not rs_1d.empty else np.nan
    dist_pct = ((curr_price - curr_ma200) / curr_ma200 * 100.0) if (np.isfinite(curr_ma200) and curr_ma200 > 0) else 0.0

    recent_brk = _find_most_recent_breakout(s_daily, ma200, d_vol, vol_lookback=20, vol_mult=2.0)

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
        "is_breakout": bool(recent_brk["has_recent_breakout"]),
        "latest_breakout_date": recent_brk["latest_breakout_date"],
        "latest_breakout_date_str": recent_brk.get("latest_breakout_date_str"),
        "latest_breakout_price": recent_brk["latest_breakout_price"],
        "vol_ratio": float(recent_brk["latest_breakout_vol_ratio"]),
        "close": s_daily,
        "vol": d_vol,
        "vol_ma": d_vol_ma20,
        "ma": ma200,
        "rs": mrs,
        "rs_1p": rs_1d,
        "stage_series": stage_series,
        "stage_blocks": stage_blocks,
    }


def _build_stock_payload(code: str, name: str, market: str, ohlcv_df: pd.DataFrame, kospi_daily: pd.Series, kosdaq_daily: pd.Series) -> dict | None:
    s_daily_full, v_daily_full = _extract_close_and_volume(ohlcv_df)
    if s_daily_full.empty or len(s_daily_full) < 20:
        return None

    s_weekly_full = s_daily_full.resample("W-FRI").last().dropna()
    if len(s_weekly_full) < 8:
        return None

    w_vol_full = v_daily_full.resample("W-FRI").sum().reindex(s_weekly_full.index).fillna(0.0)
    w_vol_ma4_full = w_vol_full.shift(1).rolling(window=4, min_periods=1).mean().fillna(0.0)

    use_kosdaq = _is_kosdaq_market(market)
    bench_daily = kosdaq_daily if use_kosdaq else kospi_daily
    bench_label = "KOSDAQ" if use_kosdaq else "KOSPI"

    ma30_full = s_weekly_full.rolling(window=30, min_periods=10).mean()
    mrs_full, rs_1w_full = _compute_mansfield_rs(s_weekly_full, bench_daily)
    stage_full = pd.Series(_classify_stage_sequence(s_weekly_full, ma30_full, slope_lookback=4, slope_threshold=0.15), index=s_weekly_full.index, dtype=str)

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

    curr_stage = str(stage_series.iloc[-1])
    curr_price = float(s_weekly.iloc[-1])
    curr_ma30 = float(ma30.dropna().iloc[-1]) if not ma30.dropna().empty else np.nan
    curr_mrs = float(mrs.iloc[-1]) if not mrs.empty else 0.0
    dist_ma30_pct = ((curr_price - curr_ma30) / curr_ma30 * 100.0) if (np.isfinite(curr_ma30) and curr_ma30 > 0) else 0.0

    recent_w_brk = _find_most_recent_breakout(s_weekly, ma30, w_vol, vol_lookback=4, vol_mult=2.0)
    daily_200ma = _prepare_daily_200ma_payload(s_daily_full, v_daily_full, bench_daily, bench_label)

    return {
        "code": code,
        "name": name,
        "market": market,
        "benchmark": bench_label,
        "stage": curr_stage,
        "curr_price": curr_price,
        "curr_ma30": curr_ma30,
        "curr_mrs": curr_mrs,
        "dist_ma30_pct": dist_ma30_pct,
        "is_breakout": bool(recent_w_brk["has_recent_breakout"]),
        "latest_breakout_date": recent_w_brk["latest_breakout_date"],
        "latest_breakout_date_str": recent_w_brk.get("latest_breakout_date_str"),
        "latest_breakout_price": recent_w_brk["latest_breakout_price"],
        "vol_ratio_4w": float(recent_w_brk["latest_breakout_vol_ratio"]),
        "weekly_close": s_weekly,
        "weekly_vol": w_vol,
        "weekly_vol_ma4": w_vol_ma4,
        "ma30": ma30,
        "mrs": mrs,
        "rs_1w": rs_1w,
        "stage_series": stage_series,
        "stage_blocks": stage_blocks,
        "daily_200ma": daily_200ma,
    }


def _render_company_header(item: dict, override_payload: dict | None = None) -> None:
    safe_name = item["name"].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    safe_mkt = item["market"].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    safe_bench = item["benchmark"].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    if override_payload is not None:
        safe_stage = str(override_payload["stage"]).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        stage_color = override_payload["stage_color"]
        show_breakout = bool(override_payload.get("is_breakout", False))
        brk_date_str = str(override_payload.get("latest_breakout_date_str") or "").strip()
        brk_text = f"최근돌파: {brk_date_str}" if brk_date_str else "최근돌파"
        tf_badge = (
            '<span style="background-color: #0284c7; color: #ffffff; padding: 2px 7px; '
            'border-radius: 10px; font-size: 11px; font-weight: 700; flex-shrink: 0; '
            'margin-left: 6px;">일봉 · 200일선</span>'
        )
    else:
        safe_stage = item["stage"].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        stage_color = STAGE_VISUAL_STYLE.get(item["stage"], STAGE_VISUAL_STYLE[STAGE_NA])["line"]
        show_breakout = bool(item.get("is_breakout", False))
        brk_date_str = str(item.get("latest_breakout_date_str") or "").strip()
        brk_text = f"최근돌파: {brk_date_str}" if brk_date_str else "최근돌파"
        tf_badge = (
            '<span style="background-color: #475569; color: #ffffff; padding: 2px 7px; '
            'border-radius: 10px; font-size: 11px; font-weight: 700; flex-shrink: 0; '
            'margin-left: 6px;">주봉 · 30주선</span>'
        )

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
    is_daily = daily_payload is not None

    if is_daily:
        s_close: pd.Series = daily_payload["close"]
        vol_s: pd.Series = pd.to_numeric(daily_payload["vol"], errors="coerce").reindex(s_close.index).fillna(0.0)
        vol_ma_s: pd.Series = pd.to_numeric(daily_payload["vol_ma"], errors="coerce").reindex(s_close.index).fillna(0.0)
        ma_line: pd.Series = daily_payload["ma"]
        mrs_trend: pd.Series = daily_payload["rs"]
        rs_1p: pd.Series = daily_payload["rs_1p"]
        bench_label: str = str(daily_payload["benchmark"])
        stage_series: pd.Series = daily_payload["stage_series"]
        stage_blocks: list[dict] = daily_payload["stage_blocks"]
        is_breakout: bool = bool(daily_payload.get("is_breakout", False))
        brk_date_str: str = str(daily_payload.get("latest_breakout_date_str") or "")
        brk_dt_marker = daily_payload.get("latest_breakout_date")
        brk_px_marker = daily_payload.get("latest_breakout_price")
        ma_name = daily_payload["ma_label"]
        ma_short = daily_payload["ma_short_label"]
        vol_ma_name = daily_payload["vol_ma_label"]
        vol_ratio_lbl = daily_payload["vol_ratio_label"]
        vol_prior_desc = "직전 20일평균비"
        rs_1p_lbl = daily_payload["rs_1p_label"]
        min_span = int(daily_payload.get("min_block_span", 15))
        curr_px = float(daily_payload["curr_price"])
        curr_ma = float(daily_payload["curr_ma"])
        curr_mrs = float(daily_payload["curr_rs"])
        dist_pct = float(daily_payload["dist_pct"])
        vol_ratio = float(daily_payload.get("vol_ratio", 0.0))
        price_unit_lbl = "일봉 종가"
        vol_unit_lbl = "일봉 거래량"
        chart_title_suffix = " · 일봉 (200일선)"
    else:
        s_close = item["weekly_close"]
        vol_s = pd.to_numeric(item.get("weekly_vol", pd.Series(0.0, index=s_close.index)), errors="coerce").reindex(s_close.index).fillna(0.0)
        vol_ma_s = pd.to_numeric(item.get("weekly_vol_ma4", pd.Series(0.0, index=s_close.index)), errors="coerce").reindex(s_close.index).fillna(0.0)
        ma_line = item["ma30"]
        mrs_trend = item["mrs"]
        rs_1p = item.get("rs_1w", pd.Series(1.0, index=s_close.index))
        bench_label = str(item.get("benchmark", "KOSPI"))
        stage_series = item.get("stage_series", pd.Series(STAGE_NA, index=s_close.index))
        stage_blocks = item.get("stage_blocks", [])
        is_breakout = bool(item.get("is_breakout", False))
        brk_date_str = str(item.get("latest_breakout_date_str") or "")
        brk_dt_marker = item.get("latest_breakout_date")
        brk_px_marker = item.get("latest_breakout_price")
        if is_breakout and brk_dt_marker is None and len(s_close) > 0:
            brk_dt_marker = s_close.index[-1]
            brk_px_marker = float(s_close.iloc[-1])
            brk_date_str = pd.Timestamp(brk_dt_marker).strftime("%Y-%m-%d")
        ma_name = "30주 이동평균선"
        ma_short = "30주선"
        vol_ma_name = "4주 평균 거래량"
        vol_ratio_lbl = "거래량(4주평균비)"
        vol_prior_desc = "직전 4주평균비"
        rs_1p_lbl = "1주 등락률 비율"
        min_span = 4
        curr_px = float(item["curr_price"])
        curr_ma = float(item["curr_ma30"])
        curr_mrs = float(item["curr_mrs"])
        dist_pct = float(item["dist_ma30_pct"])
        vol_ratio = float(item.get("vol_ratio_4w", 0.0))
        price_unit_lbl = "주봉 종가"
        vol_unit_lbl = "주봉 거래량"
        chart_title_suffix = " · 주봉 (30주선)"

    fig = make_subplots(
        rows=3,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.055,
        row_heights=[0.54, 0.20, 0.26],
    )

    for blk in stage_blocks:
        st_label = blk["stage"]
        style = STAGE_VISUAL_STYLE.get(st_label, STAGE_VISUAL_STYLE[STAGE_NA])
        x0, x1 = blk["start_date"], blk["end_date"]
        span_len = blk["end_idx"] - blk["start_idx"] + 1
        fig.add_vrect(x0=x0, x1=x1, fillcolor=style["fill"], line_width=0, layer="below", row=1, col=1)
        if span_len >= min_span:
            fig.add_annotation(
                x=x0 + (x1 - x0) / 2,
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
        style = STAGE_VISUAL_STYLE.get(st_label, STAGE_VISUAL_STYLE[STAGE_NA])
        show_leg = st_label not in seen_stages
        seen_stages.add(st_label)
        fig.add_trace(
            go.Scatter(
                x=seg_slice.index,
                y=seg_slice.values,
                mode="lines",
                name=st_label,
                legendgroup=st_label,
                showlegend=show_leg,
                line=dict(color=style["line"], width=2.2),
                customdata=stage_series.iloc[s_idx : e_idx + 1].tolist(),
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
        brk_ts = pd.Timestamp(brk_dt_marker)
        brk_x_val = brk_ts.to_pydatetime()
        marker_name = f"최근 돌파 ({brk_date_str})" if brk_date_str else "최근 돌파 (Breakout)"
        box_label = f"<b>최근돌파 · {brk_date_str}</b>" if brk_date_str else "<b>최근돌파</b>"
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
                    f"돌파 거래량({vol_prior_desc}): {vol_ratio:.2f}배 ({ma_short} 상향돌파)<extra></extra>"
                ),
            ),
            row=1,
            col=1,
        )
        # 1단(가격), 2단(거래량), 3단(Mansfield RS) 전체에 세로 점선 표시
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

    vol_arr = vol_s.to_numpy(dtype=float)
    close_arr = s_close.to_numpy(dtype=float)
    prev_close_arr = np.roll(close_arr, 1)
    prev_close_arr[0] = close_arr[0] if len(close_arr) > 0 else 0.0
    vol_colors = ["#22c55e" if c >= p else "#ef4444" for c, p in zip(close_arr, prev_close_arr)]

    fig.add_trace(
        go.Bar(
            x=vol_s.index,
            y=vol_arr,
            name=vol_unit_lbl,
            marker=dict(color=vol_colors, opacity=0.82),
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
            line=dict(color="#38bdf8", width=1.6, dash="dot"),
            hovertemplate=f"날짜: %{{x|%Y-%m-%d}}<br>{vol_ma_name}: %{{y:,.0f}}주<extra></extra>",
        ),
        row=2,
        col=1,
    )

    mrs_arr = mrs_trend.to_numpy(dtype=float)
    mrs_finite = mrs_arr[np.isfinite(mrs_arr)]
    if mrs_finite.size > 0:
        abs_bound = max(abs(float(np.min(mrs_finite))), abs(float(np.max(mrs_finite))), 5.0)
        mrs_y_min, mrs_y_max = -abs_bound * 1.15, abs_bound * 1.15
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
                f"{rs_1p_lbl}: " + "%{customdata:.2f}<extra></extra>"
            ),
        ),
        row=3,
        col=1,
    )

    ma_str = f"{curr_ma:,.0f}" if pd.notna(curr_ma) else "-"
    mrs_str = f"{curr_mrs:+.2f}%" if pd.notna(curr_mrs) else "-"
    brk_summary_part = (
        f" | 최근 돌파일: {brk_date_str} (거래량 {vol_ratio:.2f}배)"
        if (is_breakout and brk_date_str)
        else f" | 최근 {ma_short} 돌파 이력: 없음"
    )

    footer_summary = (
        f"시장: {item['market']} (기준: {bench_label}) | 현재가: {curr_px:,.0f}원 | "
        f"{ma_short}: {ma_str}원 ({dist_pct:+.2f}%) | {vol_ratio_lbl}: {vol_ratio:.2f}배 | "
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
        height=540,
        margin=dict(l=55, r=20, t=68, b=86),
        legend=dict(orientation="h", yanchor="bottom", y=1.01, xanchor="right", x=1.0, font=dict(size=10, color="#e2e8f0")),
        xaxis=dict(showgrid=True, gridcolor="#1e293b", tickfont=dict(color="#cbd5e1", size=10)),
        xaxis2=dict(showgrid=True, gridcolor="#1e293b", tickfont=dict(color="#cbd5e1", size=10)),
        xaxis3=dict(tickformat="%Y-%m-%d", tickangle=-30, showgrid=True, gridcolor="#1e293b", tickfont=dict(color="#cbd5e1", size=10)),
        yaxis=dict(title=dict(text="가격 (원)", font=dict(size=10, color="#94a3b8")), showgrid=True, gridcolor="#1e293b", tickformat=",", tickfont=dict(color="#cbd5e1", size=10)),
        yaxis2=dict(title=dict(text="거래량", font=dict(size=10, color="#94a3b8")), showgrid=True, gridcolor="#1e293b", tickformat=",", rangemode="tozero", tickfont=dict(color="#cbd5e1", size=9.5)),
        yaxis3=dict(title=dict(text="Mansfield RS (%)", font=dict(size=10, color="#facc15")), showgrid=True, gridcolor="#1e293b", ticksuffix="%", tickformat=".1f", autorange=False, range=[mrs_y_min, mrs_y_max], tickfont=dict(color="#facc15", size=9.5)),
    )
    return fig


def _find_korean_font_path() -> str | None:
    here = Path(__file__).resolve()
    candidate_paths = [
        here.parent / "fonts" / "NanumGothic.ttf",
        here.parent.parent / "fonts" / "NanumGothic.ttf",
        here.parent / "NanumGothic.ttf",
        here.parent.parent / "NanumGothic.ttf",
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
def _generate_pdf_bytes(items_serializable: list[dict], run_date_str: str, report_title: str) -> bytes:
    font_path = _find_korean_font_path()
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

            title_text = f"{report_title}  |  기준일: {run_date_str}  ({page_idx + 1}/{total_pages})"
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
                stages = item.get("stages", [STAGE_NA] * len(dates))
                mrs_vals = (
                    pd.Series(item.get("rs", [0.0] * len(dates)), dtype=float)
                    .interpolate(method="linear", limit_direction="both")
                    .to_numpy(dtype=float)
                )

                for i in range(len(dates) - 1):
                    st_lbl = stages[i]
                    style = STAGE_VISUAL_STYLE.get(st_lbl, STAGE_VISUAL_STYLE[STAGE_NA])
                    ax_top.axvspan(dates[i], dates[i + 1], color=style["pdf_fill"], alpha=0.12, lw=0)
                    ax_top.plot(dates[i : i + 2], closes[i : i + 2], color=style["pdf_fill"], linewidth=1.5)

                ax_top.plot(dates, ma30, color="#ea580c", linewidth=1.4, linestyle="--", label="30주선")

                if item.get("is_breakout") and len(dates) > 0:
                    brk_d_str = str(item.get("latest_breakout_date_str") or "").strip()
                    brk_px = item.get("latest_breakout_price")
                    if brk_d_str:
                        brk_dt = pd.to_datetime(brk_d_str)
                        if brk_px is None:
                            brk_px = float(closes[-1])
                    else:
                        brk_dt = dates[-1]
                        brk_px = float(closes[-1])
                        brk_d_str = pd.Timestamp(brk_dt).strftime("%Y-%m-%d")

                    ax_top.scatter([brk_dt], [float(brk_px)], marker="^", color="#ef4444", edgecolor="#111827", s=44, zorder=5)
                    for ax_sub in (ax_top, ax_vol, ax_bot):
                        ax_sub.axvline(brk_dt, color="#ef4444", linewidth=1.0, linestyle=":", alpha=0.85)
                    brk_box = ax_top.text(
                        0.03,
                        0.84,
                        f"최근돌파: {brk_d_str}",
                        transform=ax_top.transAxes,
                        fontsize=7.5,
                        fontweight="bold",
                        color="#ffffff",
                        bbox=dict(boxstyle="round,pad=0.22", facecolor="#ef4444", edgecolor="#991b1b", lw=0.8),
                    )
                    if kr_prop and brk_box:
                        brk_box.set_fontproperties(kr_prop)

                ma30_str = f"{item['curr_ma30']:,.0f}" if pd.notna(item.get("curr_ma30", np.nan)) else "-"
                mrs_str = f"{item['curr_rs']:+.2f}%" if pd.notna(item.get("curr_rs", np.nan)) else "-"
                short_name = str(item["name"])[:14]
                sub_title = (
                    f"{short_name}({item['code']}) [{item['stage'][:4]}] "
                    f"{item['curr_price']:,.0f}원 | 30주 {item['dist_ma30_pct']:+.1f}% | RS {mrs_str}"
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

                brk_foot = f" | 최근돌파 {item['latest_breakout_date_str']}" if item.get("is_breakout") and item.get("latest_breakout_date_str") else ""
                foot_txt = (
                    f"{item['market']}(vs {bench_label}) | 30주선 {ma30_str}원 | "
                    f"거래량 {item.get('vol_ratio_4w', 0.0):.1f}배{brk_foot}"
                )
                foot_obj = ax_bot.text(0.0, -0.46, foot_txt, transform=ax_bot.transAxes, fontsize=6.8, color="#475569")
                if kr_prop and foot_obj:
                    foot_obj.set_fontproperties(kr_prop)

            pdf.savefig(fig, dpi=150)
            plt.close(fig)

    buf.seek(0)
    return buf.getvalue()


def _serialize_items_for_pdf(stock_items: list[dict]) -> list[dict]:
    return [
        {
            "code": it["code"],
            "name": it["name"],
            "market": it["market"],
            "benchmark": it["benchmark"],
            "stage": it["stage"],
            "curr_price": it["curr_price"],
            "curr_ma30": it["curr_ma30"],
            "curr_rs": it["curr_mrs"],
            "dist_ma30_pct": it["dist_ma30_pct"],
            "is_breakout": it.get("is_breakout", False),
            "latest_breakout_date_str": it.get("latest_breakout_date_str"),
            "latest_breakout_price": it.get("latest_breakout_price"),
            "vol_ratio_4w": it.get("vol_ratio_4w", 0.0),
            "dates": [d.strftime("%Y-%m-%d") for d in it["weekly_close"].index],
            "closes": it["weekly_close"].tolist(),
            "vols": pd.to_numeric(it.get("weekly_vol", pd.Series(0.0, index=it["weekly_close"].index)), errors="coerce").reindex(it["weekly_close"].index).fillna(0.0).tolist(),
            "vol_ma4": [float(v) if pd.notna(v) else 0.0 for v in pd.to_numeric(it.get("weekly_vol_ma4", pd.Series(0.0, index=it["weekly_close"].index)), errors="coerce").reindex(it["weekly_close"].index).fillna(0.0).tolist()],
            "ma30": it["ma30"].tolist(),
            "stages": it["stage_series"].tolist(),
            "rs": [float(v) if pd.notna(v) else 0.0 for v in it["mrs"].tolist()],
        }
        for it in stock_items
    ]


def render():
    now = datetime.now(KST)
    run_date_str = now.strftime("%Y-%m-%d")
    file_date_str = now.strftime("%Y%m%d")

    st.markdown("## 📈 30주선 & Mansfield RS 차트")
    raw_input = st.text_input(
        "종목명 입력 (쉼표/줄바꿈 구분 — 종목코드도 지원)",
        value="삼성전자, SK하이닉스",
        key="rs13_ticker_input",
    )

    listing_df = _load_krx_listing()

    targets: list[tuple[str, str, str]] = []
    unmatched: list[str] = []
    seen_codes: set[str] = set()

    for token in raw_input.replace("\n", ",").split(","):
        part = token.strip()
        if not part:
            continue
        resolved = _resolve_target_entry(part, listing_df)
        if resolved is None:
            unmatched.append(part)
            continue
        code, name, market = resolved
        if code not in seen_codes:
            seen_codes.add(code)
            targets.append((code, name, market))

    if unmatched:
        st.warning(f"종목명을 찾지 못한 항목: {', '.join(unmatched)}")

    if not targets:
        st.info("조회할 종목명을 입력해 주세요. (예: 삼성전자, SK하이닉스)")
        return

    kospi_daily, kosdaq_daily = _fetch_benchmarks_daily()
    items: list[dict] = []
    for code, name, market in targets:
        ohlcv_df = _fetch_stock_daily_ohlcv(code, market)
        payload = _build_stock_payload(code, name, market, ohlcv_df, kospi_daily, kosdaq_daily)
        if payload is not None:
            items.append(payload)

    if not items:
        st.warning("조회 가능한 차트 데이터가 없습니다.")
        return

    pdf_bytes = _generate_pdf_bytes(_serialize_items_for_pdf(items), run_date_str, MENU_NAME)
    st.download_button(
        label=f"📥 PDF 다운로드 ({MENU_NAME}_{file_date_str}.PDF)",
        data=pdf_bytes,
        file_name=f"{MENU_NAME}_{file_date_str}.PDF",
        mime="application/pdf",
        key="rs13_pdf_download",
    )

    for i in range(0, len(items), 2):
        cols = st.columns(2)
        for col_idx in range(2):
            idx = i + col_idx
            if idx >= len(items):
                break
            it = items[idx]
            with cols[col_idx]:
                _render_company_header(it)
                st.plotly_chart(_build_plotly_chart(it, daily_payload=None), use_container_width=True, key=f"rs13_wk_{it['code']}_{idx}")
                if st.checkbox(f"{it['name']} 일봉 차트 추가 (200일선)", value=False, key=f"rs13_dchk_{it['code']}_{idx}"):
                    d_pay = it.get("daily_200ma")
                    if d_pay and len(d_pay.get("close", [])) >= 20:
                        _render_company_header(it, override_payload=d_pay)
                        st.plotly_chart(_build_plotly_chart(it, daily_payload=d_pay), use_container_width=True, key=f"rs13_dy_{it['code']}_{idx}")
