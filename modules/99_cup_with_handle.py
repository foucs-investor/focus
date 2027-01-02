# 06_cup_with_handle_3.py
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
import hashlib
from io import BytesIO
from pathlib import Path
import subprocess
import sys
from urllib.parse import quote
from zoneinfo import ZoneInfo

import FinanceDataReader as fdr
import matplotlib.dates as mdates
import matplotlib.font_manager as fm
from matplotlib.backends.backend_pdf import PdfPages
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import plotly.graph_objects as go
import plotly.io as pio
from plotly.subplots import make_subplots
import streamlit as st
import yfinance as yf

MENU_NAME = "cup_with_handle"
KST = ZoneInfo("Asia/Seoul")

STAGE_1 = "1단계 (바닥/기초)"
STAGE_2 = "2단계 (상승 국면)"
STAGE_3 = "3단계 (천장/횡보)"
STAGE_4 = "4단계 (하락 국면)"
STAGE_NA = "데이터 부족"

STAGE_SORT_ORDER: dict[str, int] = {
    STAGE_2: 1,
    STAGE_1: 2,
    STAGE_3: 3,
    STAGE_4: 4,
    STAGE_NA: 99,
}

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


def _build_fnguide_url(code: str) -> str:
    """종목코드 기반 FnGuide 기업 상세 URL 생성"""
    clean_code = "".join(ch for ch in str(code or "").strip().split(".")[0] if ch.isalnum())
    if clean_code.isdigit():
        clean_code = clean_code.zfill(6)
    return f"https://wcomp.fnguide.com/?c_id=AA&menu_type=01&cmp_cd={clean_code}"


def _build_google_news_url(name: str, code: str = "") -> str:
    """기업명 기반 구글 최신 뉴스 검색(최근 1개월) URL 생성"""
    query_str = str(name or "").strip() or str(code or "").strip()
    encoded_q = quote(query_str, safe="")
    return f"https://www.google.com/search?q={encoded_q}&newwindow=1&tbs=qdr%3Am&tbm=nws"


def _normalize_market_label(raw_market: str) -> str:
    m = (raw_market or "").strip().upper()
    if "KOSDAQ" in m or m in {"KQ", "코스닥"}:
        return "KOSDAQ"
    return "KOSPI"


def _is_kosdaq_market(market: str) -> bool:
    return "KOSDAQ" in (market or "").strip().upper() or (market or "").strip().upper() == "KQ"


@st.cache_data(ttl=86400, show_spinner=False)
def _fetch_krx_sector_map() -> tuple[dict[str, str], dict[str, str]]:
    """KRX 종목코드 -> 업종(섹터) 및 시장구분 보완용 매핑 조회"""
    sector_map: dict[str, str] = {}
    market_map: dict[str, str] = {}
    try:
        krx_df = fdr.StockListing("KRX")
        if krx_df is not None and not krx_df.empty:
            cols_map = {str(c).strip().lower(): c for c in krx_df.columns}
            code_c = next((cols_map[k] for k in ["code", "symbol", "종목코드"] if k in cols_map), None)
            sec_c = next((cols_map[k] for k in ["sector", "industry", "업종", "섹터"] if k in cols_map), None)
            mkt_c = next((cols_map[k] for k in ["market", "시장", "시장구분"] if k in cols_map), None)
            if code_c is not None:
                for _, row in krx_df.iterrows():
                    raw_c = str(row[code_c]).strip().split(".")[0]
                    code = raw_c.zfill(6) if raw_c.isdigit() else raw_c.upper()
                    if not code:
                        continue
                    if sec_c is not None:
                        s_val = str(row[sec_c]).strip()
                        if s_val and s_val.lower() not in {"nan", "none", ""}:
                            sector_map[code] = s_val
                    if mkt_c is not None:
                        m_val = str(row[mkt_c]).strip()
                        if m_val and m_val.lower() not in {"nan", "none", ""}:
                            market_map[code] = _normalize_market_label(m_val)
    except Exception:
        pass
    return sector_map, market_map


def _parse_uploaded_excel(file_bytes: bytes) -> tuple[pd.DataFrame, str | None]:
    """엑셀 파일(.xlsx / .xls)에서 종목코드, 종목명, market, 섹터 추출"""
    try:
        raw_df = pd.read_excel(BytesIO(file_bytes), dtype=str)
    except Exception as exc:
        return pd.DataFrame(), f"엑셀 파일을 읽는 중 오류가 발생했습니다: {exc}"

    if raw_df is None or raw_df.empty:
        return pd.DataFrame(), "업로드된 엑셀 파일에 데이터가 없습니다."

    cols_map = {str(c).strip().lower(): c for c in raw_df.columns}
    code_col = next(
        (cols_map[k] for k in ["종목코드", "코드", "code", "symbol", "ticker", "종목번호"] if k in cols_map),
        None,
    )
    name_col = next(
        (cols_map[k] for k in ["종목명", "기업명", "이름", "name", "company", "종목"] if k in cols_map),
        None,
    )
    market_col = next(
        (cols_map[k] for k in ["시장구분", "시장", "market", "소속시장", "거래소"] if k in cols_map),
        None,
    )
    sector_col = next(
        (
            cols_map[k]
            for k in ["섹터", "업종", "업종명", "sector", "industry", "wics", "세부업종", "테마"]
            if k in cols_map
        ),
        None,
    )

    krx_sector_map, krx_market_map = _fetch_krx_sector_map()

    records: list[dict] = []
    seen_codes: set[str] = set()

    if code_col is not None or name_col is not None:
        for _, row in raw_df.iterrows():
            raw_code = str(row[code_col]).strip() if code_col is not None else ""
            raw_name = str(row[name_col]).strip() if name_col is not None else ""
            if raw_code.lower() in {"", "nan", "none"} and raw_name.lower() in {"", "nan", "none"}:
                continue

            digits = "".join(ch for ch in raw_code.split(".")[0] if ch.isalnum())
            if digits.isdigit():
                code = digits.zfill(6)
            elif len(digits) == 6:
                code = digits.upper()
            else:
                continue

            if code in seen_codes:
                continue
            seen_codes.add(code)

            name = raw_name if raw_name and raw_name.lower() not in {"", "nan", "none"} else code

            if market_col is not None:
                raw_m = str(row[market_col]).strip()
                if raw_m and raw_m.lower() not in {"", "nan", "none"}:
                    market = _normalize_market_label(raw_m)
                else:
                    market = krx_market_map.get(code, "KOSPI")
            else:
                market = krx_market_map.get(code, "KOSPI")

            sector_val = ""
            if sector_col is not None:
                raw_s = str(row[sector_col]).strip()
                if raw_s and raw_s.lower() not in {"", "nan", "none"}:
                    sector_val = raw_s
            if not sector_val:
                sector_val = krx_sector_map.get(code, "기타")

            records.append({"code": code, "name": name, "market": market, "섹터": sector_val})

    if not records:
        try:
            df_no_hdr = pd.read_excel(BytesIO(file_bytes), header=None, dtype=str)
            for idx_r in range(len(df_no_hdr)):
                row = df_no_hdr.iloc[idx_r]
                if len(row) < 1:
                    continue
                raw_c = str(row.iloc[0]).strip()
                digits = "".join(ch for ch in raw_c.split(".")[0] if ch.isalnum())
                if not digits or not digits.isdigit():
                    continue
                code = digits.zfill(6)
                if code in seen_codes:
                    continue
                seen_codes.add(code)
                raw_n = str(row.iloc[1]).strip() if len(row) >= 2 else ""
                name = raw_n if raw_n and raw_n.lower() not in {"", "nan", "none"} else code
                market = krx_market_map.get(code, "KOSPI")
                raw_s = str(row.iloc[2]).strip() if len(row) >= 3 else ""
                sector_val = (
                    raw_s
                    if raw_s and raw_s.lower() not in {"", "nan", "none", "kospi", "kosdaq"}
                    else krx_sector_map.get(code, "기타")
                )
                records.append({"code": code, "name": name, "market": market, "섹터": sector_val})
        except Exception as exc:
            return pd.DataFrame(), f"엑셀 컬럼 파싱 실패: {exc}"

    if not records:
        return pd.DataFrame(), "유효한 6자리 종목코드를 찾지 못했습니다. (A열: 종목코드, B열: 종목명 확인)"

    return pd.DataFrame(records)[["code", "name", "market", "섹터"]], None


def _extract_ohlcv(df: pd.DataFrame) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame(columns=["Close", "Volume"])
    work = df.copy()
    if isinstance(work.columns, pd.MultiIndex):
        work.columns = work.columns.get_level_values(0)
    work.index = pd.to_datetime(work.index)
    work = work.loc[~work.index.duplicated(keep="last")].sort_index()

    col_map = {str(c).strip().lower(): c for c in work.columns}
    close_col = col_map.get("close") or col_map.get("adj close")
    vol_col = col_map.get("volume") or col_map.get("vol")
    if close_col is None:
        return pd.DataFrame(columns=["Close", "Volume"])

    close_s = pd.to_numeric(work[close_col], errors="coerce").dropna()
    if close_s.empty:
        return pd.DataFrame(columns=["Close", "Volume"])

    if vol_col is not None:
        vol_s = pd.to_numeric(work[vol_col], errors="coerce").reindex(close_s.index).fillna(0.0)
    else:
        vol_s = pd.Series(0.0, index=close_s.index, dtype=float)

    return pd.DataFrame({"Close": close_s, "Volume": vol_s})


@st.cache_data(ttl=1800, show_spinner=False)
def _fetch_benchmarks_daily() -> tuple[pd.Series, pd.Series]:
    end_dt = datetime.now(KST).replace(tzinfo=None)
    start_dt = end_dt - timedelta(days=365 * 3 + 60)

    def _load_one(fdr_sym: str, yf_sym: str) -> pd.Series:
        try:
            df_f = fdr.DataReader(fdr_sym, start_dt.strftime("%Y-%m-%d"), end_dt.strftime("%Y-%m-%d"))
            df_c = _extract_ohlcv(df_f)
            if not df_c.empty:
                return df_c["Close"]
        except Exception:
            pass
        try:
            df_y = yf.download(
                yf_sym, start=start_dt, end=end_dt + timedelta(days=1), auto_adjust=True, progress=False
            )
            df_c = _extract_ohlcv(df_y)
            if not df_c.empty:
                return df_c["Close"]
        except Exception:
            pass
        return pd.Series(dtype=float)

    return _load_one("KS11", "^KS11"), _load_one("KQ11", "^KQ11")


@st.cache_data(ttl=1800, show_spinner=False)
def _fetch_stock_daily_ohlcv(code: str, market: str) -> pd.DataFrame:
    end_dt = datetime.now(KST).replace(tzinfo=None)
    start_dt = end_dt - timedelta(days=365 * 3 + 60)

    df_out = pd.DataFrame(columns=["Close", "Volume"])
    try:
        raw_f = fdr.DataReader(code, start_dt.strftime("%Y-%m-%d"), end_dt.strftime("%Y-%m-%d"))
        df_out = _extract_ohlcv(raw_f)
    except Exception:
        pass

    has_vol = (not df_out.empty) and (float(df_out["Volume"].sum()) > 0.0)
    if len(df_out) < 120 or not has_vol:
        suffixes = [".KQ", ".KS"] if _is_kosdaq_market(market) else [".KS", ".KQ"]
        for sfx in suffixes:
            try:
                raw_y = yf.download(
                    f"{code}{sfx}",
                    start=start_dt,
                    end=end_dt + timedelta(days=1),
                    auto_adjust=True,
                    progress=False,
                )
                df_y = _extract_ohlcv(raw_y)
                if not df_y.empty:
                    if len(df_y) > len(df_out):
                        df_out = df_y
                    elif not has_vol and float(df_y["Volume"].sum()) > 0.0:
                        df_out["Volume"] = df_y["Volume"].reindex(df_out.index).fillna(0.0)
                        has_vol = True
                    if len(df_out) >= 120 and has_vol:
                        break
            except Exception:
                continue

    return df_out


def _compute_daily_mansfield_rs(s_daily: pd.Series, bench_daily: pd.Series) -> tuple[pd.Series, pd.Series]:
    s_clean = pd.to_numeric(s_daily, errors="coerce").ffill().bfill()
    if bench_daily is None or bench_daily.empty:
        zeros = pd.Series(0.0, index=s_clean.index, dtype=float)
        ones = pd.Series(1.0, index=s_clean.index, dtype=float)
        return zeros, ones

    b_aligned = pd.to_numeric(bench_daily, errors="coerce").ffill().bfill().reindex(s_clean.index).ffill().bfill()
    rs_ratio = (s_clean / b_aligned.replace(0.0, np.nan)).replace([np.inf, -np.inf], np.nan).ffill().bfill()
    min_p = min(200, max(20, len(s_clean) // 2))
    rs_ma200 = rs_ratio.rolling(window=200, min_periods=min_p).mean()
    mrs = ((rs_ratio / rs_ma200.replace(0.0, np.nan)) - 1.0) * 100.0
    mrs = mrs.replace([np.inf, -np.inf], np.nan).interpolate(method="linear", limit_direction="both").fillna(0.0)

    t_1d = s_clean.pct_change(1)
    b_1d = b_aligned.pct_change(1)
    denom = np.where(b_1d.abs() >= 1e-5, b_1d, np.where(b_1d >= 0, 1e-5, -1e-5))
    rs_1d = pd.Series(t_1d.to_numpy(dtype=float) / denom, index=s_clean.index, dtype=float)
    rs_1d = rs_1d.replace([np.inf, -np.inf], np.nan).interpolate(method="linear", limit_direction="both").fillna(1.0)
    return mrs, rs_1d


def _classify_stage_sequence(
    series_close: pd.Series, ma_line: pd.Series, slope_lookback: int = 20, slope_threshold: float = 0.25
) -> list[str]:
    stages: list[str] = []
    closes = series_close.to_numpy(dtype=float)
    mas = ma_line.to_numpy(dtype=float)
    prev_trend: str | None = None

    for i in range(len(series_close)):
        c_val = closes[i]
        m_val = mas[i]
        prev_m = mas[max(0, i - slope_lookback)]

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
                "start_date": series_close.index[start_idx].strftime("%Y-%m-%d"),
                "end_date": series_close.index[i - 1].strftime("%Y-%m-%d"),
            })
            start_idx = i
            cur_stage = stages[i]
    blocks.append({
        "stage": cur_stage,
        "start_idx": start_idx,
        "end_idx": len(series_close) - 1,
        "start_date": series_close.index[start_idx].strftime("%Y-%m-%d"),
        "end_date": series_close.index[len(series_close) - 1].strftime("%Y-%m-%d"),
    })
    return blocks


def _find_most_recent_breakout(
    s_series: pd.Series, ma_line: pd.Series, vol_series: pd.Series, vol_lookback: int = 20, vol_mult: float = 2.0
) -> dict:
    n = len(s_series)
    curr_vol_last = float(vol_series.iloc[-1]) if n > 0 and not vol_series.empty else 0.0
    prior_vol_last = vol_series.iloc[-(vol_lookback + 1) : -1] if n >= (vol_lookback + 1) else vol_series.iloc[:-1]
    avg_prior_last = float(prior_vol_last.mean()) if not prior_vol_last.empty else 0.0
    last_ratio = (curr_vol_last / avg_prior_last) if avg_prior_last > 0 else 0.0

    for pos in range(n - 1, 0, -1):
        curr_close = float(s_series.iloc[pos])
        prev_close = float(s_series.iloc[pos - 1])
        curr_ma = float(ma_line.iloc[pos]) if pd.notna(ma_line.iloc[pos]) else np.nan
        prev_ma = float(ma_line.iloc[pos - 1]) if pd.notna(ma_line.iloc[pos - 1]) else np.nan

        if np.isfinite(curr_ma) and np.isfinite(prev_ma) and prev_close <= prev_ma and curr_close >= curr_ma:
            prior_vol = vol_series.iloc[max(0, pos - vol_lookback) : pos]
            avg_prior_vol = float(prior_vol.mean()) if not prior_vol.empty else 0.0
            vol_ratio = (float(vol_series.iloc[pos]) / avg_prior_vol) if avg_prior_vol > 0 else 0.0
            if vol_ratio >= vol_mult:
                dt_obj = pd.Timestamp(s_series.index[pos])
                return {
                    "has_recent_breakout": True,
                    "latest_breakout_date": dt_obj.strftime("%Y-%m-%d"),
                    "latest_breakout_price": curr_close,
                    "vol_ratio": float(vol_ratio),
                }

    return {
        "has_recent_breakout": False,
        "latest_breakout_date": None,
        "latest_breakout_price": None,
        "vol_ratio": float(last_ratio),
    }


def detect_cup_with_handle_geometry(s_daily_full: pd.Series, strict_mode: bool = False) -> dict | None:
    """컵 위드 핸들(Cup with Handle) 패턴 감지 및 Cup 곡선 / Handle 하락 채널 좌표 산출"""
    if s_daily_full is None or len(s_daily_full) < 80:
        return None

    lookback = min(220, len(s_daily_full))
    df = s_daily_full.iloc[-lookback:].copy()
    ma200_s = s_daily_full.rolling(window=200, min_periods=min(50, len(s_daily_full) // 2)).mean().reindex(df.index)
    curr_px = float(df.iloc[-1])
    curr_ma200 = float(ma200_s.iloc[-1]) if pd.notna(ma200_s.iloc[-1]) else np.nan

    if np.isfinite(curr_ma200) and curr_ma200 > 0:
        min_ratio = 1.00 if strict_mode else 0.95
        if curr_px < curr_ma200 * min_ratio:
            return None

    n = len(df)
    first_part = df.iloc[: int(n * 0.65)]
    if len(first_part) < 10:
        return None

    left_rim_idx = first_part.idxmax()
    left_rim_px = float(first_part.loc[left_rim_idx])

    after_left = df.loc[left_rim_idx:]
    if len(after_left) < 20:
        return None

    handle_len = min(25, max(7, len(after_left) // 5))
    cup_search_area = after_left.iloc[:-handle_len] if len(after_left) > handle_len + 10 else after_left.iloc[:-5]
    if len(cup_search_area) < 10:
        return None

    cup_bottom_idx = cup_search_area.idxmin()
    cup_bottom_px = float(cup_search_area.loc[cup_bottom_idx])
    cup_depth = (left_rim_px - cup_bottom_px) / left_rim_px if left_rim_px > 0 else 0.0

    min_depth, max_depth = (0.10, 0.45) if strict_mode else (0.06, 0.55)
    if not (min_depth <= cup_depth <= max_depth):
        return None

    after_bottom = cup_search_area.loc[cup_bottom_idx:]
    if len(after_bottom) < 5:
        return None

    right_rim_idx = after_bottom.idxmax()
    right_rim_px = float(after_bottom.loc[right_rim_idx])

    low_rim_mult, high_rim_mult = (0.85, 1.08) if strict_mode else (0.78, 1.15)
    if not (low_rim_mult * left_rim_px <= right_rim_px <= high_rim_mult * left_rim_px):
        return None

    handle_df = df.loc[right_rim_idx:]
    if len(handle_df) < 4:
        handle_df = df.iloc[-handle_len:]
    if len(handle_df) < 4:
        return None

    handle_start_idx = handle_df.index[0]
    handle_end_idx = handle_df.index[-1]
    handle_high = float(handle_df.max())
    handle_low = float(handle_df.min())
    handle_drop = (handle_high - handle_low) / handle_high if handle_high > 0 else 0.0

    min_h_drop, max_h_drop = (0.02, 0.16) if strict_mode else (0.005, 0.25)
    if not (min_h_drop <= handle_drop <= max_h_drop):
        return None

    if curr_px < handle_low * 0.94:
        return None

    cup_sub = df.loc[left_rim_idx:right_rim_idx]
    if len(cup_sub) >= 5:
        t_cup = np.linspace(-1.0, 1.0, len(cup_sub))
        a_quad = 0.5 * (left_rim_px + right_rim_px) - cup_bottom_px
        b_lin = 0.5 * (right_rim_px - left_rim_px)
        c_const = cup_bottom_px
        cup_curve_y = a_quad * (t_cup ** 2) + b_lin * t_cup + c_const
        cup_curve_dates = [d.strftime("%Y-%m-%d") for d in cup_sub.index]
        cup_curve_prices = [float(v) for v in cup_curve_y]
    else:
        cup_curve_dates = [
            left_rim_idx.strftime("%Y-%m-%d"),
            cup_bottom_idx.strftime("%Y-%m-%d"),
            right_rim_idx.strftime("%Y-%m-%d"),
        ]
        cup_curve_prices = [left_rim_px, cup_bottom_px, right_rim_px]

    h_vals = handle_df.to_numpy(dtype=float)
    x_num = np.arange(len(h_vals), dtype=float)
    slope_raw = float(np.polyfit(x_num, h_vals, 1)[0]) if len(h_vals) >= 2 else 0.0
    channel_slope = min(slope_raw, -abs(handle_high - handle_low) / max(1.0, float(len(h_vals) - 1)) * 0.65)
    if abs(channel_slope) < 1e-6:
        channel_slope = -(handle_high * 0.0025)

    upper_offset = max(float(np.max(h_vals - (h_vals[0] + channel_slope * x_num))), handle_high * 0.012)
    lower_offset = max(float(np.max((h_vals[0] + channel_slope * x_num) - h_vals)), handle_high * 0.015)

    h_start_str = pd.Timestamp(handle_start_idx).strftime("%Y-%m-%d")
    h_end_str = pd.Timestamp(handle_end_idx).strftime("%Y-%m-%d")

    return {
        "is_cwh_match": True,
        "left_rim_date": pd.Timestamp(left_rim_idx).strftime("%Y-%m-%d"),
        "left_rim_price": left_rim_px,
        "cup_bottom_date": pd.Timestamp(cup_bottom_idx).strftime("%Y-%m-%d"),
        "cup_bottom_price": cup_bottom_px,
        "right_rim_date": pd.Timestamp(right_rim_idx).strftime("%Y-%m-%d"),
        "right_rim_price": right_rim_px,
        "pivot_price": right_rim_px,
        "cup_depth_pct": round(cup_depth * 100.0, 1),
        "handle_drop_pct": round(handle_drop * 100.0, 1),
        "cup_curve_dates": cup_curve_dates,
        "cup_curve_prices": cup_curve_prices,
        "handle_start_date": h_start_str,
        "handle_end_date": h_end_str,
        "handle_upper_dates": [h_start_str, h_end_str],
        "handle_upper_prices": [
            float(h_vals[0] + upper_offset),
            float(h_vals[0] + channel_slope * x_num[-1] + upper_offset),
        ],
        "handle_lower_dates": [h_start_str, h_end_str],
        "handle_lower_prices": [
            float(h_vals[0] - lower_offset),
            float(h_vals[0] + channel_slope * x_num[-1] - lower_offset),
        ],
    }


def _analyze_stock_item(
    code: str,
    name: str,
    market: str,
    sector: str,
    ohlcv_df: pd.DataFrame,
    kospi_daily: pd.Series,
    kosdaq_daily: pd.Series,
    strict_mode: bool = False,
) -> dict | None:
    if ohlcv_df is None or len(ohlcv_df) < 60:
        return None

    s_full = pd.to_numeric(ohlcv_df["Close"], errors="coerce").dropna()
    v_full = pd.to_numeric(ohlcv_df["Volume"], errors="coerce").reindex(s_full.index).fillna(0.0)
    if len(s_full) < 60:
        return None

    cwh_info = detect_cup_with_handle_geometry(s_full, strict_mode=strict_mode)

    use_kosdaq = _is_kosdaq_market(market)
    bench_daily = kosdaq_daily if use_kosdaq else kospi_daily
    bench_label = "KOSDAQ" if use_kosdaq else "KOSPI"

    min_ma200 = min(200, max(20, len(s_full) // 2))
    ma200_full = s_full.rolling(window=200, min_periods=min_ma200).mean()
    vol_ma20_full = v_full.shift(1).rolling(window=20, min_periods=1).mean().fillna(0.0)
    mrs_full, rs_1d_full = _compute_daily_mansfield_rs(s_full, bench_daily)
    stage_full = pd.Series(_classify_stage_sequence(s_full, ma200_full), index=s_full.index, dtype=str)

    cutoff = s_full.index.max() - pd.DateOffset(years=2)
    mask_2y = s_full.index >= cutoff
    if mask_2y.sum() < 40:
        mask_2y = pd.Series(True, index=s_full.index)

    s_view = s_full.loc[mask_2y]
    v_view = v_full.loc[mask_2y]
    vma_view = vol_ma20_full.loc[mask_2y]
    ma_view = ma200_full.loc[mask_2y]
    mrs_view = mrs_full.loc[mask_2y]
    rs1d_view = rs_1d_full.loc[mask_2y]
    st_view = stage_full.loc[mask_2y]
    blocks = _build_stage_blocks(s_view, st_view.tolist())

    curr_stage = str(st_view.iloc[-1])
    curr_price = float(s_view.iloc[-1])
    curr_ma200 = float(ma_view.dropna().iloc[-1]) if not ma_view.dropna().empty else np.nan
    curr_mrs = float(mrs_view.iloc[-1]) if not mrs_view.empty else 0.0
    dist_pct = ((curr_price - curr_ma200) / curr_ma200 * 100.0) if (np.isfinite(curr_ma200) and curr_ma200 > 0) else 0.0

    brk = _find_most_recent_breakout(s_view, ma_view, v_view, vol_lookback=20, vol_mult=2.0)

    return {
        "code": code,
        "name": name,
        "market": market,
        "sector": sector or "기타",
        "fnguide_url": _build_fnguide_url(code),
        "google_news_url": _build_google_news_url(name, code),
        "benchmark": bench_label,
        "is_cwh_match": bool(cwh_info is not None),
        "stage": curr_stage,
        "stage_order": STAGE_SORT_ORDER.get(curr_stage, 99),
        "stage_color": STAGE_VISUAL_STYLE.get(curr_stage, STAGE_VISUAL_STYLE[STAGE_NA])["line"],
        "curr_price": curr_price,
        "curr_ma": curr_ma200,
        "curr_rs": curr_mrs,
        "dist_pct": dist_pct,
        "is_breakout": bool(brk["has_recent_breakout"]),
        "latest_breakout_date_str": brk["latest_breakout_date"],
        "latest_breakout_price": brk["latest_breakout_price"],
        "vol_ratio": float(brk["vol_ratio"]),
        "cwh_info": cwh_info or {},
        "dates": [d.strftime("%Y-%m-%d") for d in s_view.index],
        "closes": s_view.tolist(),
        "vols": v_view.tolist(),
        "vol_ma": [float(x) if pd.notna(x) else 0.0 for x in vma_view.tolist()],
        "ma": [float(x) if pd.notna(x) else np.nan for x in ma_view.tolist()],
        "stages": st_view.tolist(),
        "stage_blocks": blocks,
        "rs": [float(x) if pd.notna(x) else 0.0 for x in mrs_view.tolist()],
        "rs_1p": [float(x) if pd.notna(x) else 1.0 for x in rs1d_view.tolist()],
    }


@st.cache_data(ttl=1800, show_spinner=False)
def _build_plotly_chart_json_13rs_cwh(item: dict) -> str:
    """13_RS 스타일 3단 차트 + 단계 왼쪽(Google 검색 · FnGuide) 링크 + 최근 돌파 표기 Plotly JSON 생성"""
    dates = pd.to_datetime(item["dates"])
    s_close = pd.Series(item["closes"], index=dates, dtype=float)
    vol_s = pd.Series(item["vols"], index=dates, dtype=float)
    vol_ma_s = pd.Series(item["vol_ma"], index=dates, dtype=float)
    ma_line = pd.Series(item["ma"], index=dates, dtype=float)
    mrs_trend = pd.Series(item["rs"], index=dates, dtype=float)
    rs_1p = pd.Series(item["rs_1p"], index=dates, dtype=float)
    stage_series = pd.Series(item["stages"], index=dates, dtype=str)

    stage_blocks = [
        {
            "stage": b["stage"],
            "start_idx": int(b["start_idx"]),
            "end_idx": int(b["end_idx"]),
            "start_date": pd.Timestamp(b["start_date"]),
            "end_date": pd.Timestamp(b["end_date"]),
        }
        for b in item.get("stage_blocks", [])
    ]
    ordered_blocks = sorted(stage_blocks, key=lambda b: 0 if b["stage"] == STAGE_2 else 1)

    bench_label = str(item.get("benchmark", "KOSPI"))
    cwh = item.get("cwh_info") or {}
    is_breakout = bool(item.get("is_breakout", False))
    brk_date_str = str(item.get("latest_breakout_date_str") or "")
    brk_px = item.get("latest_breakout_price")
    vol_ratio = float(item.get("vol_ratio", 0.0))
    fnguide_url = str(item.get("fnguide_url") or _build_fnguide_url(item.get("code", "")))
    google_news_url = str(
        item.get("google_news_url") or _build_google_news_url(item.get("name", ""), item.get("code", ""))
    )
    curr_stage_short = STAGE_VISUAL_STYLE.get(str(item.get("stage") or STAGE_NA), STAGE_VISUAL_STYLE[STAGE_NA])["short"]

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
        if span_len >= 15:
            fig.add_annotation(
                x=x0 + (x1 - x0) / 2,
                y=1.0,
                yref="y domain",
                text=style["short"],
                showarrow=False,
                yshift=8,
                font=dict(size=9.5, color=style["line"]),
            )

    # 단계 왼쪽에 Google 검색(좌) -> FnGuide(우) 링크 배치
    fig.add_annotation(
        x=0.72,
        y=1.0,
        xref="paper",
        yref="y domain",
        text=(
            f"<a href='{google_news_url}' target='_blank' style='color:#facc15;text-decoration:none;font-weight:bold;'>🔎 Google 검색</a>"
            f" · <a href='{fnguide_url}' target='_blank' style='color:#38bdf8;text-decoration:none;font-weight:bold;'>🔗 FnGuide</a>"
            f" · {curr_stage_short}"
        ),
        showarrow=False,
        xanchor="right",
        yanchor="bottom",
        yshift=4,
        font=dict(size=10, color="#38bdf8"),
    )

    seen_stages: set[str] = set()
    for blk in ordered_blocks:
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
                hovertemplate="날짜: %{x|%Y-%m-%d}<br>일봉 종가: %{y:,.0f}원<br>단계: %{customdata}<extra></extra>",
            ),
            row=1,
            col=1,
        )

    fig.add_trace(
        go.Scatter(
            x=ma_line.index,
            y=ma_line.values,
            mode="lines",
            name="200일 이동평균선",
            showlegend=False,
            line=dict(color="#f97316", width=2.1, dash="dash"),
            hovertemplate="날짜: %{x|%Y-%m-%d}<br>200일선: %{y:,.0f}원<extra></extra>",
        ),
        row=1,
        col=1,
    )

    if cwh.get("cup_curve_dates") and cwh.get("cup_curve_prices"):
        cup_x = pd.to_datetime(cwh["cup_curve_dates"])
        cup_y = cwh["cup_curve_prices"]
        fig.add_trace(
            go.Scatter(
                x=cup_x,
                y=cup_y,
                mode="lines",
                name="Cup",
                showlegend=False,
                line=dict(color="#2563eb", width=3.2),
                hovertemplate="Cup 곡선<br>날짜: %{x|%Y-%m-%d}<br>기준선: %{y:,.0f}원<extra></extra>",
            ),
            row=1,
            col=1,
        )
        mid_i = len(cup_x) // 2
        fig.add_annotation(
            x=cup_x[mid_i],
            y=cup_y[mid_i],
            text="<b>Cup</b>",
            showarrow=False,
            yshift=-14,
            font=dict(size=12, color="#60a5fa"),
            row=1,
            col=1,
        )

    if cwh.get("handle_upper_dates") and cwh.get("handle_lower_dates"):
        hu_x = pd.to_datetime(cwh["handle_upper_dates"])
        hu_y = cwh["handle_upper_prices"]
        hl_x = pd.to_datetime(cwh["handle_lower_dates"])
        hl_y = cwh["handle_lower_prices"]
        fig.add_trace(
            go.Scatter(
                x=hu_x,
                y=hu_y,
                mode="lines",
                name="Handle",
                legendgroup="handle_grp",
                showlegend=False,
                line=dict(color="#3b82f6", width=2.8),
                hovertemplate="Handle 상단 채널<br>날짜: %{x|%Y-%m-%d}<br>가격: %{y:,.0f}원<extra></extra>",
            ),
            row=1,
            col=1,
        )
        fig.add_trace(
            go.Scatter(
                x=hl_x,
                y=hl_y,
                mode="lines",
                name="Handle 하단",
                legendgroup="handle_grp",
                showlegend=False,
                line=dict(color="#3b82f6", width=2.8),
                hovertemplate="Handle 하단 채널<br>날짜: %{x|%Y-%m-%d}<br>가격: %{y:,.0f}원<extra></extra>",
            ),
            row=1,
            col=1,
        )
        fig.add_annotation(
            x=hl_x[len(hl_x) // 2],
            y=min(hl_y),
            text="<b>Handle</b>",
            showarrow=False,
            yshift=-14,
            font=dict(size=12, color="#60a5fa"),
            row=1,
            col=1,
        )

    if is_breakout and brk_date_str and brk_px is not None:
        brk_x_val = pd.Timestamp(brk_date_str).to_pydatetime()
        marker_name = f"최근 돌파 ({brk_date_str})"
        box_label = f"<b>최근돌파 · {brk_date_str}</b>"
        fig.add_trace(
            go.Scatter(
                x=[brk_x_val],
                y=[float(brk_px)],
                mode="markers",
                name=marker_name,
                marker=dict(symbol="triangle-up", size=14, color="#facc15", line=dict(color="#0f172a", width=1.3)),
                hovertemplate=(
                    "최근 돌파 시기: %{x|%Y-%m-%d}<br>"
                    "돌파 시점 종가: %{y:,.0f}원<br>"
                    f"돌파 거래량(직전 20일평균비): {vol_ratio:.2f}배 (200일선 상향돌파)<extra></extra>"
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
        go.Bar(x=vol_s.index, y=vol_arr, name="일봉 거래량", marker=dict(color=vol_colors, opacity=0.82)),
        row=2,
        col=1,
    )
    fig.add_trace(
        go.Scatter(
            x=vol_ma_s.index,
            y=vol_ma_s.to_numpy(dtype=float),
            mode="lines",
            name="20일 평균 거래량",
            line=dict(color="#38bdf8", width=1.6, dash="dot"),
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
        ),
        row=3,
        col=1,
    )

    ma_str = f"{item['curr_ma']:,.0f}" if pd.notna(item.get("curr_ma", np.nan)) else "-"
    cwh_tag = (
        f"Cup {cwh.get('cup_depth_pct', 0):.1f}% / Handle {cwh.get('handle_drop_pct', 0):.1f}%"
        if item.get("is_cwh_match")
        else "CWH 미충족(참고용)"
    )
    brk_summary = (
        f" | 최근 돌파일: {brk_date_str} (거래량 {vol_ratio:.2f}배)"
        if (is_breakout and brk_date_str)
        else " | 최근 200일선 돌파 이력: 없음"
    )
    footer_summary = (
        f"섹터: {item.get('sector', '기타')} | 시장: {item['market']} (vs {bench_label}) | 현재가: {item['curr_price']:,.0f}원 | "
        f"200일선: {ma_str}원 ({item['dist_pct']:+.2f}%) | {cwh_tag} | Mansfield RS: {item['curr_rs']:+.2f}%{brk_summary}"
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

    badge = "Cup with Handle" if item.get("is_cwh_match") else "일반 차트(참고)"
    fig.update_layout(
        title=dict(
            text=f"<b>{item['name']}</b> ({item['code']}) · [{item.get('sector', '기타')}] · {badge}",
            font=dict(size=14.5, color="#f8fafc"),
            x=0.02,
            y=0.97,
        ),
        paper_bgcolor="#0f172a",
        plot_bgcolor="#0f172a",
        height=540,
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
            rangemode="tozero",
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
    return pio.to_json(fig)


def _find_korean_font_path() -> str | None:
    here = Path(__file__).resolve()
    candidates = [
        here.parent / "fonts" / "NanumGothic.ttf",
        here.parent.parent / "fonts" / "NanumGothic.ttf",
        Path("C:/Windows/Fonts/malgun.ttf"),
        Path("C:/Windows/Fonts/NanumGothic.ttf"),
        Path("/System/Library/Fonts/AppleSDGothicNeo.ttc"),
        Path("/usr/share/fonts/truetype/nanum/NanumGothic.ttf"),
        Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
    ]
    for p in candidates:
        if p.exists():
            return str(p)

    kr_keywords = ("nanum", "malgun", "noto sans cjk", "applegothic", "applesdgothic", "unbatang", "baekmuk")
    for f in fm.fontManager.ttflist:
        if any(k in (f.name or "").lower() for k in kr_keywords) and Path(f.fname).exists():
            return f.fname

    if sys.platform.startswith("linux"):
        try:
            subprocess.run(
                ["apt-get", "update", "-qq"], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20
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
def _generate_pdf_bytes_13rs_cwh(items: list[dict], run_date_str: str) -> bytes:
    """업종(섹터)별 내림차순 정렬 및 클릭 가능한 Google 검색/FnGuide 링크가 포함된 PDF 생성"""
    font_path = _find_korean_font_path()
    kr_prop = fm.FontProperties(fname=font_path) if font_path else None
    if font_path:
        try:
            fm.fontManager.addfont(font_path)
            plt.rcParams["font.family"] = fm.FontProperties(fname=font_path).get_name()
        except Exception:
            pass
    plt.rcParams["axes.unicode_minus"] = False

    sec_counts = Counter(str(it.get("sector") or "기타") for it in items)
    sorted_items = sorted(
        items,
        key=lambda x: (
            -sec_counts[str(x.get("sector") or "기타")],
            str(x.get("sector") or "기타"),
            0 if x.get("is_cwh_match") else 1,
            0 if x.get("is_breakout") else 1,
            x.get("stage_order", 99),
            -float(x.get("curr_rs", 0.0)),
        ),
    )

    buf = BytesIO()
    with PdfPages(buf) as pdf:
        per_page = 2
        total_pages = max(1, (len(sorted_items) + per_page - 1) // per_page)

        for page_idx in range(total_pages):
            batch = sorted_items[page_idx * per_page : (page_idx + 1) * per_page]
            fig = plt.figure(figsize=(11.69, 6.8))
            fig.patch.set_facecolor("#ffffff")
            outer_gs = fig.add_gridspec(1, 2, wspace=0.22, left=0.06, right=0.98, top=0.87, bottom=0.10)

            title_text = (
                f"Cup with Handle (업종별 내림차순) 리포트  |  기준일: {run_date_str}  ({page_idx + 1}/{total_pages})"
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

                it = batch[idx]
                dates = pd.to_datetime(it["dates"])
                closes = np.array(it["closes"], dtype=float)
                vols = np.array(it["vols"], dtype=float)
                vol_ma = np.array(it["vol_ma"], dtype=float)
                ma_vals = np.array(it["ma"], dtype=float)
                stages = it["stages"]
                mrs_vals = (
                    pd.Series(it["rs"], dtype=float)
                    .interpolate(method="linear", limit_direction="both")
                    .to_numpy(dtype=float)
                )
                cwh = it.get("cwh_info") or {}
                bench_label = it.get("benchmark", "KOSPI")
                sec_name = str(it.get("sector") or "기타")
                sec_cnt = sec_counts[sec_name]
                fnguide_url = str(it.get("fnguide_url") or _build_fnguide_url(it.get("code", "")))
                google_news_url = str(
                    it.get("google_news_url") or _build_google_news_url(it.get("name", ""), it.get("code", ""))
                )
                curr_stage_short = STAGE_VISUAL_STYLE.get(str(it.get("stage") or STAGE_NA), STAGE_VISUAL_STYLE[STAGE_NA])["short"]

                for i in range(len(dates) - 1):
                    style = STAGE_VISUAL_STYLE.get(stages[i], STAGE_VISUAL_STYLE[STAGE_NA])
                    ax_top.axvspan(dates[i], dates[i + 1], color=style["pdf_fill"], alpha=0.12, lw=0)
                    ax_top.plot(dates[i : i + 2], closes[i : i + 2], color=style["pdf_fill"], linewidth=1.5)

                ax_top.plot(dates, ma_vals, color="#ea580c", linewidth=1.3, linestyle="--")

                if cwh.get("cup_curve_dates") and cwh.get("cup_curve_prices"):
                    cx = pd.to_datetime(cwh["cup_curve_dates"])
                    cy = np.array(cwh["cup_curve_prices"], dtype=float)
                    ax_top.plot(cx, cy, color="#1d4ed8", linewidth=2.2)
                    c_txt = ax_top.text(
                        cx[len(cx) // 2],
                        cy[len(cy) // 2],
                        "Cup",
                        fontsize=8,
                        fontweight="bold",
                        color="#1d4ed8",
                        ha="center",
                        va="top",
                    )
                    if kr_prop and c_txt:
                        c_txt.set_fontproperties(kr_prop)

                if cwh.get("handle_upper_dates") and cwh.get("handle_lower_dates"):
                    hux = pd.to_datetime(cwh["handle_upper_dates"])
                    huy = np.array(cwh["handle_upper_prices"], dtype=float)
                    hlx = pd.to_datetime(cwh["handle_lower_dates"])
                    hly = np.array(cwh["handle_lower_prices"], dtype=float)
                    ax_top.plot(hux, huy, color="#2563eb", linewidth=2.0)
                    ax_top.plot(hlx, hly, color="#2563eb", linewidth=2.0)
                    h_txt = ax_top.text(
                        hlx[-1],
                        hly[-1],
                        "Handle",
                        fontsize=8,
                        fontweight="bold",
                        color="#2563eb",
                        ha="left",
                        va="top",
                    )
                    if kr_prop and h_txt:
                        h_txt.set_fontproperties(kr_prop)

                brk_d_str = str(it.get("latest_breakout_date_str") or "").strip()
                if it.get("is_breakout") and brk_d_str:
                    brk_dt = pd.to_datetime(brk_d_str)
                    brk_px = it.get("latest_breakout_price")
                    if brk_px is None and len(closes) > 0:
                        brk_px = float(closes[-1])
                    if brk_px is not None:
                        ax_top.scatter(
                            [brk_dt],
                            [float(brk_px)],
                            marker="^",
                            color="#f59e0b",
                            edgecolor="#111827",
                            s=44,
                            zorder=5,
                        )
                    for ax_sub in (ax_top, ax_vol, ax_bot):
                        ax_sub.axvline(brk_dt, color="#d97706", linewidth=0.9, linestyle=":", alpha=0.75)
                    brk_box = ax_top.text(
                        0.03,
                        0.84,
                        f"최근돌파: {brk_d_str}",
                        transform=ax_top.transAxes,
                        fontsize=7.5,
                        fontweight="bold",
                        color="#111827",
                        bbox=dict(boxstyle="round,pad=0.22", facecolor="#fbbf24", edgecolor="#b45309", lw=0.8),
                    )
                    if kr_prop and brk_box:
                        brk_box.set_fontproperties(kr_prop)

                # 단계 왼쪽에 Google 검색 링크(좌) -> FnGuide 링크(우) 배치
                g_link_ann = ax_top.annotate(
                    "Google 검색",
                    xy=(0.61, 1.02),
                    xycoords="axes fraction",
                    fontsize=7.0,
                    fontweight="bold",
                    color="#b45309",
                    ha="right",
                    va="bottom",
                    url=google_news_url,
                )
                if kr_prop and g_link_ann:
                    g_link_ann.set_fontproperties(kr_prop)

                fn_link_ann = ax_top.annotate(
                    "FnGuide",
                    xy=(0.76, 1.02),
                    xycoords="axes fraction",
                    fontsize=7.0,
                    fontweight="bold",
                    color="#1d4ed8",
                    ha="right",
                    va="bottom",
                    url=fnguide_url,
                )
                if kr_prop and fn_link_ann:
                    fn_link_ann.set_fontproperties(kr_prop)

                stage_ann = ax_top.text(
                    0.99,
                    1.02,
                    curr_stage_short,
                    transform=ax_top.transAxes,
                    fontsize=7.0,
                    fontweight="bold",
                    color="#0f766e",
                    ha="right",
                    va="bottom",
                )
                if kr_prop and stage_ann:
                    stage_ann.set_fontproperties(kr_prop)

                sub_title = (
                    f"[{sec_name}({sec_cnt}개)] {str(it['name'])[:12]}({it['code']}) "
                    f"{it['curr_price']:,.0f}원 | RS {it['curr_rs']:+.2f}%"
                )
                if kr_prop:
                    ax_top.set_title(sub_title, fontsize=7.5, fontweight="bold", pad=12, loc="left", fontproperties=kr_prop)
                else:
                    ax_top.set_title(sub_title, fontsize=7.5, fontweight="bold", pad=12, loc="left")

                ax_top.tick_params(axis="x", labelbottom=False)
                ax_top.tick_params(axis="y", labelsize=7)
                ax_top.grid(True, linestyle="--", alpha=0.3)

                prev_c = np.roll(closes, 1)
                prev_c[0] = closes[0] if len(closes) > 0 else 0.0
                bar_colors = ["#22c55e" if c >= p else "#ef4444" for c, p in zip(closes, prev_c)]
                ax_vol.bar(dates, vols, width=1.2, color=bar_colors, alpha=0.68)
                ax_vol.plot(dates, vol_ma, color="#0284c7", linewidth=1.0, linestyle=":")
                v_lbl = ax_vol.set_ylabel("거래량", fontsize=7, color="#334155")
                if kr_prop and v_lbl:
                    v_lbl.set_fontproperties(kr_prop)
                ax_vol.tick_params(axis="x", labelbottom=False)
                ax_vol.tick_params(axis="y", labelsize=6.5)
                ax_vol.grid(True, linestyle="--", alpha=0.25)

                ax_bot.axhline(0.0, color="#2563eb", linewidth=0.8, linestyle="-", alpha=0.8)
                ax_bot.plot(dates, mrs_vals, color="#b45309", linewidth=1.2)
                mrs_fin = mrs_vals[np.isfinite(mrs_vals)]
                if mrs_fin.size > 0:
                    abs_b = max(abs(float(np.min(mrs_fin))), abs(float(np.max(mrs_fin))), 5.0)
                    ax_bot.set_ylim(-abs_b * 1.15, abs_b * 1.15)
                ax_bot.set_ylabel("RS (%)", fontsize=7, color="#92400e")
                ax_bot.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m"))
                ax_bot.xaxis.set_major_locator(mdates.MonthLocator(interval=5))
                ax_bot.tick_params(axis="x", labelsize=7, rotation=20)
                ax_bot.tick_params(axis="y", labelsize=6.5)
                ax_bot.grid(True, linestyle="--", alpha=0.25)

                cwh_txt = (
                    f"Cup {cwh.get('cup_depth_pct', 0):.1f}% | Handle {cwh.get('handle_drop_pct', 0):.1f}%"
                    if it.get("is_cwh_match")
                    else "CWH 미충족(참고)"
                )
                brk_foot = f" | 최근돌파 {brk_d_str}" if (it.get("is_breakout") and brk_d_str) else ""
                foot_txt = (
                    f"{sec_name} | {it['market']}(vs {bench_label}) | 200일선 {it['curr_ma']:,.0f}원 | "
                    f"거래량 {it.get('vol_ratio', 0.0):.1f}배 | {cwh_txt}{brk_foot}"
                )
                f_obj = ax_bot.text(0.0, -0.46, foot_txt, transform=ax_bot.transAxes, fontsize=6.5, color="#475569")
                if kr_prop and f_obj:
                    f_obj.set_fontproperties(kr_prop)

            pdf.savefig(fig, dpi=150)
            plt.close(fig)

    buf.seek(0)
    return buf.getvalue()


def _build_sector_summary_df(items: list[dict]) -> pd.DataFrame:
    """분석 결과 업종(섹터)별 개수 요약 테이블 생성 (내림차순)"""
    if not items:
        return pd.DataFrame(columns=["순위", "업종(섹터)", "전체 결과 수", "CWH 패턴 부합", "최근 돌파 종목", "평균 RS (%)"])

    rows_map: dict[str, dict] = {}
    for it in items:
        sec = str(it.get("sector") or "기타")
        if sec not in rows_map:
            rows_map[sec] = {
                "업종(섹터)": sec,
                "전체 결과 수": 0,
                "CWH 패턴 부합": 0,
                "최근 돌파 종목": 0,
                "_rs_sum": 0.0,
            }
        rows_map[sec]["전체 결과 수"] += 1
        if it.get("is_cwh_match"):
            rows_map[sec]["CWH 패턴 부합"] += 1
        if it.get("is_breakout"):
            rows_map[sec]["최근 돌파 종목"] += 1
        rows_map[sec]["_rs_sum"] += float(it.get("curr_rs", 0.0))

    summary_list = []
    for sec, rec in rows_map.items():
        cnt = rec["전체 결과 수"]
        avg_rs = round(rec["_rs_sum"] / cnt, 2) if cnt > 0 else 0.0
        summary_list.append({
            "업종(섹터)": sec,
            "전체 결과 수": cnt,
            "CWH 패턴 부합": rec["CWH 패턴 부합"],
            "최근 돌파 종목": rec["최근 돌파 종목"],
            "평균 RS (%)": avg_rs,
        })

    summary_list.sort(
        key=lambda r: (-r["전체 결과 수"], -r["CWH 패턴 부합"], -r["최근 돌파 종목"], -r["평균 RS (%)"], r["업종(섹터)"])
    )
    for idx, r in enumerate(summary_list, start=1):
        r["순위"] = idx

    df_sec = pd.DataFrame(summary_list)[
        ["순위", "업종(섹터)", "전체 결과 수", "CWH 패턴 부합", "최근 돌파 종목", "평균 RS (%)"]
    ]
    return df_sec


def render():
    now = datetime.now(KST)
    run_date_str = now.strftime("%Y-%m-%d")
    file_date_str = now.strftime("%Y%m%d")
    pdf_file_name = f"cup_with_handle_{file_date_str}.pdf"

    st.title("📈 컵 위드 핸들(Cup with Handle) 패턴 종목 분석 및 PDF 생성")
    st.caption("13_RS 스타일 3단 차트(주가/이평선/CWH/최근돌파 · 거래량 · Mansfield RS)와 업종별 PDF 리포트를 생성합니다.")
    st.markdown("---")

    st.subheader("1. 분석할 종목 엑셀 파일 업로드")
    st.info("💡 **엑셀 양식 안내**: `종목코드`, `종목명`, `시장구분`, `섹터(업종)` 컬럼 (섹터 미포함 시 KRX 업종 자동 매핑)")

    uploaded_file = st.file_uploader("엑셀 파일 선택 (.xlsx, .xls)", type=["xlsx", "xls"], key="cwh_excel_uploader")
    if uploaded_file is None:
        st.session_state.pop("cwh_report_cache", None)
        return

    file_bytes = uploaded_file.getvalue()
    file_sig = f"{uploaded_file.name}_{hashlib.md5(file_bytes).hexdigest()}"
    df_data, parse_err = _parse_uploaded_excel(file_bytes)
    if parse_err:
        st.error(parse_err)
        return

    st.success(f"총 **{len(df_data):,}개 종목**을 성공적으로 로드했습니다.")
    st.dataframe(df_data[["code", "name", "market", "섹터"]].head(10), use_container_width=True, hide_index=True)

    st.markdown("---")
    st.subheader("2. 컵 위드 핸들 패턴 분석 및 PDF 생성")

    col_opt1, col_opt2 = st.columns([1.2, 1.8])
    with col_opt1:
        filter_mode = st.radio(
            "패턴 필터 기준",
            options=["CWH 패턴 부합 종목만", "CWH 후보 + 전체 차트 포함"],
            index=0,
            horizontal=False,
            key="cwh_filter_mode",
        )
    with col_opt2:
        strict_mode = st.checkbox(
            "엄격한 윌리엄 오닐 기준 적용 (200일선 위 · 컵 깊이 10~45%)", value=False, key="cwh_strict_mode"
        )

    run_clicked = st.button("🚀 CWH 패턴 분석 및 PDF 보고서 생성 시작", type="primary", key="cwh_run_btn")

    if run_clicked:
        kospi_daily, kosdaq_daily = _fetch_benchmarks_daily()
        all_analyzed: list[dict] = []
        failed_codes: list[str] = []
        total_items = len(df_data)
        progress_bar = st.progress(0.0, text="종목별 주가 데이터 조회 및 컵 위드 핸들·최근 돌파 분석 중입니다...")
        completed = 0

        rows_list = list(df_data.itertuples(index=False))
        max_workers = min(8, max(2, total_items))

        def _work(r):
            mkt = getattr(r, "market", "KOSPI")
            sec = getattr(r, "섹터", "기타")
            ohlcv = _fetch_stock_daily_ohlcv(r.code, mkt)
            res = _analyze_stock_item(r.code, r.name, mkt, sec, ohlcv, kospi_daily, kosdaq_daily, strict_mode=strict_mode)
            return r.code, r.name, res

        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = [pool.submit(_work, r) for r in rows_list]
            for fut in as_completed(futures):
                completed += 1
                try:
                    c_code, c_name, res = fut.result()
                    if res is not None:
                        all_analyzed.append(res)
                    else:
                        failed_codes.append(f"{c_name}({c_code})")
                except Exception:
                    pass
                progress_bar.progress(
                    completed / max(1, total_items),
                    text=f"분석 진행 중... ({completed:,}/{total_items:,})",
                )

        progress_bar.empty()

        if not all_analyzed:
            st.error("시세 데이터를 불러온 종목이 없습니다. 인터넷 연결 또는 종목코드를 확인해 주세요.")
            st.session_state.pop("cwh_report_cache", None)
            return

        cwh_matched = [x for x in all_analyzed if x["is_cwh_match"]]
        if filter_mode == "CWH 패턴 부합 종목만":
            target_items = cwh_matched if cwh_matched else all_analyzed
            fallback_used = len(cwh_matched) == 0
        else:
            target_items = all_analyzed
            fallback_used = False

        sec_counts = Counter(str(x.get("sector") or "기타") for x in target_items)
        target_items.sort(
            key=lambda x: (
                -sec_counts[str(x.get("sector") or "기타")],
                str(x.get("sector") or "기타"),
                0 if x["is_cwh_match"] else 1,
                0 if x["is_breakout"] else 1,
                x["stage_order"],
                -x["curr_rs"],
            )
        )

        df_sector_summary = _build_sector_summary_df(target_items)

        with st.spinner("업종별 내림차순 13_RS 3단 차트 및 PDF 파일을 생성하는 중입니다..."):
            pdf_bytes = _generate_pdf_bytes_13rs_cwh(target_items, run_date_str)
            chart_jsons = [_build_plotly_chart_json_13rs_cwh(it) for it in target_items]

        st.session_state["cwh_report_cache"] = {
            "sig": file_sig,
            "items": target_items,
            "sector_summary_df": df_sector_summary,
            "cwh_count": len(cwh_matched),
            "total_loaded": len(all_analyzed),
            "fallback_used": fallback_used,
            "failed_codes": failed_codes,
            "pdf_bytes": bytes(pdf_bytes),
            "chart_jsons": chart_jsons,
            "pdf_file_name": pdf_file_name,
        }

    cached = st.session_state.get("cwh_report_cache")
    if isinstance(cached, dict) and cached.get("sig") == file_sig and cached.get("items"):
        items = cached["items"]
        cwh_count = cached.get("cwh_count", 0)
        total_loaded = cached.get("total_loaded", len(items))
        fallback_used = cached.get("fallback_used", False)
        dl_name = cached.get("pdf_file_name", pdf_file_name)
        brk_cnt = sum(1 for x in items if x.get("is_breakout"))
        df_sec_summary = cached.get("sector_summary_df")

        if fallback_used:
            st.warning(
                f"엄격 기준에 정확히 일치하는 CWH 종목이 0개여서 전체 **{total_loaded:,}개 종목**의 13_RS 차트와 PDF를 생성했습니다."
            )
        else:
            st.success(
                f"분석 완료! 전체 **{total_loaded:,}개** 중 CWH 부합 **{cwh_count:,}개**, 최근 돌파 **{brk_cnt:,}개** (출력 **{len(items):,}개**) · PDF 준비 완료"
            )

        st.download_button(
            label=f"📥 PDF 다운로드 ({dl_name}) - 업종별 내림차순",
            data=cached["pdf_bytes"],
            file_name=dl_name,
            mime="application/pdf",
            type="primary",
            key="cwh_pdf_download_btn",
        )

        if isinstance(df_sec_summary, pd.DataFrame) and not df_sec_summary.empty:
            st.markdown("### 📊 업종(섹터)별 분석 결과 요약 (내림차순)")
            st.dataframe(df_sec_summary, use_container_width=True, hide_index=True)

        st.markdown("---")
        for i in range(0, len(items), 2):
            cols = st.columns(2)
            for c_idx in range(2):
                idx = i + c_idx
                if idx >= len(items):
                    break
                with cols[c_idx]:
                    it_curr = items[idx]
                    fnguide_href = it_curr.get("fnguide_url") or _build_fnguide_url(it_curr.get("code", ""))
                    google_href = it_curr.get("google_news_url") or _build_google_news_url(
                        it_curr.get("name", ""), it_curr.get("code", "")
                    )
                    st.markdown(
                        f"**{it_curr['name']} ({it_curr['code']})** · "
                        f"<a href='{google_href}' target='_blank'>🔎 Google 검색</a> · "
                        f"<a href='{fnguide_href}' target='_blank'>🔗 FnGuide</a>",
                        unsafe_allow_html=True,
                    )
                    fig_obj = pio.from_json(cached["chart_jsons"][idx])
                    st.plotly_chart(fig_obj, use_container_width=True, key=f"cwh_chart_{it_curr['code']}_{idx}")


if __name__ == "__main__":
    render()
