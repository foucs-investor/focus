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
    rs_1d = rs_1d.replace([np.inf, -np.inf], np.nan).interpolate(method="
