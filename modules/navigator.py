# navigator.py — 완전한 Streamlit 프로그램 (modules/navigator.py 호환)
from datetime import datetime, timedelta
import html
from io import BytesIO
import json
import os
from pathlib import Path
import re
import urllib.parse
from urllib.parse import quote_plus
import urllib.request
from zoneinfo import ZoneInfo

import numpy as np
import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import requests
import streamlit as st
import yfinance as yf

try:
    from firebase_store import is_firebase_configured, load_from_firebase, save_to_firebase
except Exception:
    def is_firebase_configured() -> bool:
        return False

    def load_from_firebase(path: str, default=None):
        return default

    def save_to_firebase(path: str, data) -> tuple[bool, str]:
        return False, "firebase_store 미설치 (로컬 저장소만 사용)"

# 사이드바 라디오 버튼에 표시될 메뉴명
MENU_NAME = "navigator"
FIREBASE_NODE_PATH = "navigator_tags"
KST = ZoneInfo("Asia/Seoul")
FNGUIDE_URL_TEMPLATE = "https://wcomp.fnguide.com/?c_id=AA&menu_type=01&cmp_cd={code}"

# 로컬 캐시/폴백 저장 경로
DATA_DIR = Path(__file__).resolve().parent / "data"
STORAGE_FILE = DATA_DIR / "navigator_tags.json"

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
        "short": "1단계 (S1)",
    },
    "2단계 (상승 국면)": {
        "line": "#22c55e",
        "fill": "rgba(34, 197, 94, 0.14)",
        "short": "2단계 (S2)",
    },
    "3단계 (천장/횡보)": {
        "line": "#f59e0b",
        "fill": "rgba(245, 158, 11, 0.12)",
        "short": "3단계 (S3)",
    },
    "4단계 (하락 국면)": {
        "line": "#ef4444",
        "fill": "rgba(239, 68, 68, 0.12)",
        "short": "4단계 (S4)",
    },
    "데이터 부족": {
        "line": "#94a3b8",
        "fill": "rgba(148, 163, 184, 0.08)",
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


# ==============================================================================
# Firebase 영구 저장소 & 로컬 JSON 캐시 로드/세이브
# ==============================================================================
def _ensure_storage_dir() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)


def _parse_multi_items(raw_text: str) -> list[str]:
    if not raw_text:
        return []
    tokens = re.split(r"[,\n]+", str(raw_text))
    seen: set[str] = set()
    out: list[str] = []
    for tok in tokens:
        clean = tok.strip().lstrip("#").strip()
        if clean and clean not in seen:
            seen.add(clean)
            out.append(clean)
    return out


def _parse_multiline_items(raw_text: str) -> list[str]:
    if not raw_text:
        return []
    lines = [ln.strip() for ln in str(raw_text).splitlines() if ln.strip()]
    seen: set[str] = set()
    out: list[str] = []
    for ln in lines:
        if ln not in seen:
            seen.add(ln)
            out.append(ln)
    return out


def _normalize_record_list(raw_list: list) -> list[dict]:
    cleaned: list[dict] = []
    for item in raw_list:
        if not isinstance(item, dict):
            continue
        code = str(item.get("code", "")).strip()
        name = str(item.get("name", "")).strip()
        if not (code or name):
            continue
        tags = item.get("tags", [])
        if isinstance(tags, str):
            tags = _parse_multi_items(tags)
        tag_descs = item.get("tag_descriptions", [])
        if isinstance(tag_descs, str):
            tag_descs = _parse_multiline_items(tag_descs)

        wishlists_val = str(
            item.get("wishlists")
            or item.get("WishLists")
            or item.get("wishlist")
            or item.get("industry")
            or ""
        ).strip()
        bm_val = str(item.get("bm") or item.get("business_model") or item.get("BM") or "").strip()
        value_chain_val = str(
            item.get("value_chain") or item.get("valueChain") or item.get("밸류체인") or ""
        ).strip()
        spike_val = str(
            item.get("spike_reason") or item.get("price_driver") or item.get("주요가격 급등락 원인") or ""
        ).strip()

        cleaned.append({
            "id": str(item.get("id") or f"{code}_{name}"),
            "code": code,
            "name": name,
            "market": str(item.get("market") or "KRX").strip(),
            "wishlists": wishlists_val,
            "industry": wishlists_val,
            "tags": [str(t).strip() for t in tags if str(t).strip()],
            "tag_descriptions": [str(d).strip() for d in tag_descs if str(d).strip()],
            "schedule": str(item.get("schedule") or "").strip(),
            "idea": str(item.get("idea") or "").strip(),
            "bm": bm_val,
            "value_chain": value_chain_val,
            "spike_reason": spike_val,
            "peers": str(item.get("peers") or "").strip(),
            "updated_at": str(item.get("updated_at") or ""),
        })
    return cleaned


def _load_records() -> tuple[list[dict], str]:
    _ensure_storage_dir()
    firebase_ready = is_firebase_configured()

    if firebase_ready:
        remote_raw = load_from_firebase(FIREBASE_NODE_PATH, default=[])
        if isinstance(remote_raw, dict):
            remote_raw = [v for v in remote_raw.values() if isinstance(v, dict)]
        if isinstance(remote_raw, list):
            cleaned_remote = _normalize_record_list(remote_raw)
            try:
                STORAGE_FILE.write_text(
                    json.dumps(cleaned_remote, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
            except Exception:
                pass
            return cleaned_remote, f"Firebase 클라우드 동기화 활성 ({FIREBASE_NODE_PATH})"

    if STORAGE_FILE.exists():
        try:
            raw = json.loads(STORAGE_FILE.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                status = (
                    "로컬 저장소 (Firebase 미설정 - 재실행 시 초기화 주의)"
                    if not firebase_ready
                    else "로컬 캐시 (Firebase 연결 확인 필요)"
                )
                return _normalize_record_list(raw), status
        except Exception:
            pass

    status = (
        "로컬 저장소 (Firebase 미설정 - 재실행 시 초기화 주의)"
        if not firebase_ready
        else f"Firebase 클라우드 연결됨 ({FIREBASE_NODE_PATH} · 빈 데이터)"
    )
    return [], status


def _save_records(records: list[dict]) -> str:
    _ensure_storage_dir()
    payload = json.dumps(records, ensure_ascii=False, indent=2)
    try:
        STORAGE_FILE.write_text(payload, encoding="utf-8")
    except Exception:
        pass

    if not is_firebase_configured():
        return "로컬 저장소만 반영됨 (FIREBASE_DB_URL 미설정)"

    ok, msg = save_to_firebase(FIREBASE_NODE_PATH, records)
    return msg if ok else f"로컬 저장 완료 / {msg}"


def _build_google_search_url(query_text: str, period_code: str = "qdr:w") -> str:
    q_clean = re.sub(r"\s+", " ", (query_text or "").strip())
    encoded_q = quote_plus(q_clean)
    url = f"https://www.google.com/search?newwindow=1&q={encoded_q}&tbm=nws&source=lnms"
    if period_code:
        url += f"&tbs={period_code}"
    return url


# ==============================================================================
# 종목 검색 / 차트 / Mansfield RS 로직
# ==============================================================================
def _build_fnguide_url(code: str) -> str:
    clean_code = (code or "").strip().upper()
    return FNGUIDE_URL_TEMPLATE.format(code=clean_code)


def _normalize_market_label(raw_market: str) -> str:
    m = (raw_market or "").strip().upper()
    if "KOSDAQ" in m or "코스닥" in m or m in {"KQ", "KOSDAQ GLOBAL"}:
        return "KOSDAQ GLOBAL" if ("GLOBAL" in m or "글로벌" in m) else "KOSDAQ"
    if "KOSPI" in m or "코스피" in m or m in {"KS", "STK", "유가증권"}:
        return "KOSPI"
    return raw_market.strip() if raw_market else "KRX"


def _is_kosdaq_market(market: str) -> bool:
    m = (market or "").strip().upper()
    return "KOSDAQ" in m or "코스닥" in m or m == "KQ"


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


def _resolve_company(query: str, listing_df: pd.DataFrame) -> tuple[str, str, str]:
    q = (query or "").strip()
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

        partial = listing_df[listing_df["Name"].str.contains(q, case=False, na=False, regex=False)]
        if not partial.empty:
            row = partial.iloc[0]
            return str(row["Code"]), str(row["Name"]), _normalize_market_label(str(row["Market"]))

    naver_found = _search_naver_stock_code(q)
    if naver_found:
        return naver_found

    cleaned = q.split(".")[0].strip().upper()
    if len(cleaned) == 6 and cleaned.isalnum():
        return cleaned, q, "KRX"

    return "", q, "KRX"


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
    if not code:
        return pd.DataFrame(columns=["Close", "Volume"])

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
        suffixes = [".KQ", ".KS"] if _is_kosdaq_market(market) else [".KS", ".KQ"]
        yf_candidates = [code] if is_direct_ticker else [f"{code}{sfx}" for sfx in suffixes]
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


def _compute_mansfield_rs(s_series: pd.Series, bench_daily: pd.Series, timeframe: str) -> tuple[pd.Series, pd.Series]:
    s_clean = pd.to_numeric(s_series, errors="coerce").ffill().bfill()
    if bench_daily is None or bench_daily.empty:
        zeros = pd.Series(0.0, index=s_series.index, dtype=float)
        ones = pd.Series(1.0, index=s_series.index, dtype=float)
        return zeros, ones

    b_clean = pd.to_numeric(bench_daily, errors="coerce").ffill().bfill()
    if timeframe == "주봉":
        bench_aligned = b_clean.resample("W-FRI").last().ffill().bfill().reindex(s_series.index).ffill().bfill()
        rs_window, min_p = 52, 12
    else:
        bench_aligned = b_clean.reindex(s_series.index).ffill().bfill()
        rs_window, min_p = 252, 60

    rs_ratio = (s_clean / bench_aligned.replace(0.0, np.nan)).replace([np.inf, -np.inf], np.nan).ffill().bfill()
    rs_ma = rs_ratio.rolling(window=rs_window, min_periods=min_p).mean()
    mrs = ((rs_ratio / rs_ma.replace(0.0, np.nan)) - 1.0) * 100.0
    mrs = mrs.replace([np.inf, -np.inf], np.nan).interpolate(method="linear", limit_direction="both").fillna(0.0)

    t_ret = s_clean.pct_change(1)
    b_ret = bench_aligned.pct_change(1)
    denom = np.where(b_ret.abs() >= 1e-5, b_ret, np.where(b_ret >= 0, 1e-5, -1e-5))
    rs_1p_ratio = pd.Series(t_ret.to_numpy(dtype=float) / denom, index=s_series.index, dtype=float)
    rs_1p_ratio = rs_1p_ratio.replace([np.inf, -np.inf], np.nan).interpolate(method="linear", limit_direction="both").fillna(1.0)
    return mrs, rs_1p_ratio


def _classify_stage_sequence(price_s: pd.Series, ma_s: pd.Series, slope_lookback: int) -> list[str]:
    stages: list[str] = []
    closes = price_s.to_numpy(dtype=float)
    mas = ma_s.to_numpy(dtype=float)
    prev_trend: str | None = None

    for i in range(len(price_s)):
        c_val, m_val = closes[i], mas[i]
        prev_m = mas[max(0, i - slope_lookback)]
        if not (np.isfinite(c_val) and np.isfinite(m_val) and np.isfinite(prev_m)) or m_val <= 0:
            stages.append("데이터 부족")
            continue
        ma_slope_pct = ((m_val - prev_m) / prev_m * 100.0) if prev_m > 0 else 0.0
        if c_val >= m_val and ma_slope_pct > 0.15:
            stage, prev_trend = "2단계 (상승 국면)", "2단계"
        elif c_val < m_val and ma_slope_pct < -0.15:
            stage, prev_trend = "4단계 (하락 국면)", "4단계"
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


def _find_most_recent_breakout(price_s: pd.Series, ma_s: pd.Series, vol_s: pd.Series, vol_lookback: int = 4, vol_mult: float = 2.0) -> dict:
    n = len(price_s)
    curr_vol_last = float(vol_s.iloc[-1]) if n > 0 and not vol_s.empty else 0.0
    prior_vol_last = vol_s.iloc[-(vol_lookback + 1) : -1] if n >= (vol_lookback + 1) else vol_s.iloc[:-1]
    avg_prior_last = float(prior_vol_last.mean()) if not prior_vol_last.empty else 0.0
    last_ratio = (curr_vol_last / avg_prior_last) if avg_prior_last > 0 else 0.0

    for pos in range(n - 1, 0, -1):
        curr_close, prev_close = float(price_s.iloc[pos]), float(price_s.iloc[pos - 1])
        curr_ma = float(ma_s.iloc[pos]) if pd.notna(ma_s.iloc[pos]) else np.nan
        prev_ma = float(ma_s.iloc[pos - 1]) if pd.notna(ma_s.iloc[pos - 1]) else np.nan
        if not (np.isfinite(curr_ma) and np.isfinite(prev_ma) and prev_close <= prev_ma and curr_close >= curr_ma):
            continue
        curr_vol = float(vol_s.iloc[pos])
        prior_vol = vol_s.iloc[max(0, pos - vol_lookback) : pos]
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


def _prepare_company_item(code: str, name: str, market: str, ohlcv_df: pd.DataFrame, kospi_daily: pd.Series, kosdaq_daily: pd.Series, timeframe: str) -> dict | None:
    if ohlcv_df.empty or len(ohlcv_df) < 30 or "Close" not in ohlcv_df.columns:
        return None
    s_daily = pd.to_numeric(ohlcv_df["Close"], errors="coerce").dropna()
    if len(s_daily) < 30:
        return None
    v_daily = pd.to_numeric(ohlcv_df["Volume"], errors="coerce").reindex(s_daily.index).fillna(0.0) if "Volume" in ohlcv_df.columns else pd.Series(0.0, index=s_daily.index)

    if timeframe == "주봉":
        s_full = s_daily.resample("W-FRI").last().dropna()
        v_full = v_daily.resample("W-FRI").sum().reindex(s_full.index).fillna(0.0)
        ma_win, ma_min, slope_lb = 30, 10, 4
        ma_label, vol_ma_label, vol_ratio_label = "30주선", "4주 평균 거래량", "4주평균비"
    else:
        s_full, v_full = s_daily, v_daily
        ma_win, ma_min, slope_lb = 150, 30, 20
        ma_label, vol_ma_label, vol_ratio_label = "150일선", "4일 평균 거래량", "4일평균비"

    if len(s_full) < 10:
        return None

    v_ma4_full = v_full.shift(1).rolling(window=4, min_periods=1).mean()
    ma_full = s_full.rolling(window=ma_win, min_periods=ma_min).mean()
    mrs_full, rs_1p_full = _compute_mansfield_rs(s_full, kosdaq_daily if _is_kosdaq_market(market) else kospi_daily, timeframe)
    stages_full = _classify_stage_sequence(s_full, ma_full, slope_lookback=slope_lb)
    stage_full_s = pd.Series(stages_full, index=s_full.index, dtype=str)

    chart_cutoff = s_full.index.max() - pd.DateOffset(years=2)
    mask_2y = s_full.index >= chart_cutoff
    if mask_2y.sum() < 8:
        mask_2y = pd.Series(True, index=s_full.index)

    s_view, v_view, v_ma4_view, ma_view = s_full.loc[mask_2y], v_full.loc[mask_2y], v_ma4_full.loc[mask_2y], ma_full.loc[mask_2y]
    mrs_view, rs_1p_view, stage_view = mrs_full.loc[mask_2y], rs_1p_full.loc[mask_2y], stage_full_s.loc[mask_2y]
    stage_blocks = _build_stage_blocks(s_view, stage_view.tolist())

    norm_market = _normalize_market_label(market)
    bench_label = "KOSDAQ" if _is_kosdaq_market(norm_market) else "KOSPI"
    curr_stage = str(stage_view.iloc[-1]) if not stage_view.empty else "데이터 부족"
    curr_price = float(s_view.iloc[-1])
    curr_ma = float(ma_view.dropna().iloc[-1]) if not ma_view.dropna().empty else np.nan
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
        "stage_order": STAGE_SORT_ORDER.get(curr_stage, 99),
        "stage_color": STAGE_VISUAL_STYLE.get(curr_stage, STAGE_VISUAL_STYLE["데이터 부족"])["line"],
        "curr_price": curr_price,
        "curr_ma": curr_ma,
        "curr_rs": float(mrs_view.iloc[-1]) if not mrs_view.empty else np.nan,
        "curr_rs_1p": float(rs_1p_view.iloc[-1]) if not rs_1p_view.empty else np.nan,
        "dist_pct": dist_pct,
        "is_breakout": bool(recent_brk["has_recent_breakout"]),
        "latest_breakout_date": recent_brk["latest_breakout_date"],
        "latest_breakout_date_str": recent_brk.get("latest_breakout_date_str"),
        "latest_breakout_price": recent_brk["latest_breakout_price"],
        "vol_ratio_4p": float(recent_brk["vol_ratio_4w"]),
    }


def _render_company_header(item: dict) -> None:
    safe_name = html.escape(item["name"])
    safe_code = html.escape(item["code"])
    safe_mkt = html.escape(item["market"])
    safe_bench = html.escape(item["benchmark"])
    safe_stage = html.escape(item["stage"])
    safe_tf = html.escape(item["timeframe"])
    fnguide_url = item.get("fnguide_url") or _build_fnguide_url(item["code"])
    stage_color = item["stage_color"]

    breakout_badge = ""
    if item.get("is_breakout"):
        brk_d_str = html.escape(str(item.get("latest_breakout_date_str") or "").strip())
        brk_txt = f"최근돌파: {brk_d_str}" if brk_d_str else "돌파"
        breakout_badge = (
            f'<span style="background-color:#f59e0b;color:#0f172a;padding:2px 8px;'
            f'border-radius:10px;font-size:11px;font-weight:800;flex-shrink:0;margin-left:8px;">{brk_txt}</span>'
        )

    st.markdown(
        f'<div style="display:flex;justify-content:space-between;align-items:center;'
        f'background-color:#1e293b;border-left:5px solid {stage_color};padding:9px 14px;'
        f'border-radius:8px;margin-bottom:6px;">'
        f'<div style="display:flex;align-items:center;flex-wrap:wrap;gap:6px;">'
        f'<span style="color:#f8fafc;font-weight:700;font-size:14px;">'
        f"[{safe_mkt} · {safe_tf} · vs {safe_bench}] {safe_name} ({safe_code})</span>"
        f'<a href="{fnguide_url}" target="_blank" rel="noopener noreferrer" style="'
        f"color:#38bdf8;background-color:rgba(56,189,248,0.14);border:1px solid rgba(56,189,248,0.45);"
        f'padding:1px 7px;border-radius:6px;font-size:11px;font-weight:700;text-decoration:none;line-height:1.4;">'
        f"FnGuide 재무제표 ↗</a>{breakout_badge}</div>"
        f'<span style="background-color:{stage_color};color:#ffffff;padding:2px 10px;'
        f'border-radius:12px;font-size:12px;font-weight:700;flex-shrink:0;margin-left:8px;">{safe_stage}</span></div>',
        unsafe_allow_html=True,
    )


# ==============================================================================
# 네이버 블로그 검색 & 4단 차트(주가/거래량/RS/블로그검색량)
# ==============================================================================
def _nav_get_secret_or_env(key: str, default: str = "") -> str:
    try:
        if hasattr(st, "secrets") and key in st.secrets:
            val = str(st.secrets[key]).strip()
            if val:
                return val
    except Exception:
        pass
    env_val = str(os.environ.get(key, "")).strip()
    return env_val if env_val else default


def _nav_get_naver_credentials() -> tuple[str, str]:
    return _nav_get_secret_or_env("NAVER_CLIENT_ID", ""), _nav_get_secret_or_env("NAVER_CLIENT_SECRET", "")


def _nav_clean_html_text(text: str) -> str:
    if not text:
        return ""
    return html.unescape(re.sub(r"<.*?>", "", str(text))).strip()


def _nav_title_contains_keyword(title: str, keyword: str) -> bool:
    if not title or not keyword:
        return False
    t_lower, k_lower = title.lower(), keyword.lower()
    if k_lower in t_lower:
        return True
    t_nospace = re.sub(r"\s+", "", t_lower)
    k_nospace = re.sub(r"\s+", "", k_lower)
    return bool(k_nospace) and (k_nospace in t_nospace)


def _nav_extract_blog_key(row: pd.Series) -> str:
    for col in ("bloggerlink", "link"):
        raw = str(row.get(col, "") or "").strip()
        if not raw:
            continue
        parsed = urllib.parse.urlparse(raw)
        host = parsed.netloc.lower().replace("www.", "")
        path_parts = [p for p in parsed.path.split("/") if p]
        if "blog.naver.com" in host and path_parts:
            return f"naver:{path_parts[0].lower()}"
        if "tistory.com" in host:
            return f"tistory:{host}"
        if host and path_parts:
            return f"{host}/{path_parts[0].lower()}"
        if host:
            return host
    return str(row.get("link", ""))


def _nav_search_naver_blog(query: str, client_id: str, client_secret: str, display: int = 100, start: int = 1) -> list[dict]:
    if not client_id or not client_secret:
        return []
    url = (
        f"https://openapi.naver.com/v1/search/blog.json"
        f"?query={urllib.parse.quote(query)}&display={display}&start={start}&sort=date"
    )
    req = urllib.request.Request(url)
    req.add_header("X-Naver-Client-Id", client_id)
    req.add_header("X-Naver-Client-Secret", client_secret)
    try:
        resp = urllib.request.urlopen(req, timeout=12)
        if resp.getcode() == 200:
            return json.loads(resp.read().decode("utf-8")).get("items", [])
        return []
    except Exception:
        return []


@st.cache_data(ttl=1800, show_spinner=False)
def _nav_fetch_company_blogs(query: str, months: int = 6, max_fetch: int = 300, only_latest_per_blog: bool = True) -> pd.DataFrame:
    client_id, client_secret = _nav_get_naver_credentials()
    clean_kw = (query or "").strip()
    if not clean_kw or not client_id or not client_secret:
        return pd.DataFrame(columns=["날짜", "제목", "블로그링크"])

    now_kst = datetime.now(KST).replace(tzinfo=None)
    cutoff_ts = pd.Timestamp(now_kst) - pd.DateOffset(months=months)
    end_cutoff_ts = pd.Timestamp(now_kst.strftime("%Y-%m-%d"))

    collected: list[dict] = []
    seen_keys: set[str] = set()

    def _add(items: list[dict]) -> None:
        for it in items:
            link = str(it.get("link", "") or "").strip()
            title = str(it.get("title", "") or "").strip()
            pdate = str(it.get("postdate", "") or "").strip()
            k = link or f"{title}|{pdate}"
            if k not in seen_keys:
                seen_keys.add(k)
                collected.append(it)

    for start in range(1, min(max_fetch, 1000) + 1, 100):
        disp = min(100, min(max_fetch, 1000) - start + 1)
        items = _nav_search_naver_blog(clean_kw, client_id, client_secret, display=disp, start=start)
        if not items:
            break
        _add(items)
        if len(items) < disp:
            break

    cur = datetime(now_kst.year, now_kst.month, 1)
    for _ in range(min(3, months)):
        items = _nav_search_naver_blog(f"{clean_kw} {cur.strftime('%Y.%m')}", client_id, client_secret, display=100, start=1)
        if items:
            _add(items)
        cur = datetime(cur.year - 1, 12, 1) if cur.month == 1 else datetime(cur.year, cur.month - 1, 1)

    if not collected:
        return pd.DataFrame(columns=["날짜", "제목", "블로그링크"])

    df = pd.DataFrame(collected).drop_duplicates(subset=["link"], keep="first")
    df["postDate"] = pd.to_datetime(df.get("postdate", ""), format="%Y%m%d", errors="coerce")
    df = df.dropna(subset=["postDate"])
    df = df[(df["postDate"] >= cutoff_ts) & (df["postDate"] <= end_cutoff_ts)]
    if df.empty:
        return pd.DataFrame(columns=["날짜", "제목", "블로그링크"])

    df["clean_title"] = df["title"].apply(_nav_clean_html_text)
    df = df[df["clean_title"].apply(lambda t: _nav_title_contains_keyword(t, clean_kw))]
    if df.empty:
        return pd.DataFrame(columns=["날짜", "제목", "블로그링크"])

    df = df.sort_values("postDate", ascending=False)
    if only_latest_per_blog:
        df["_blog_key"] = df.apply(_nav_extract_blog_key, axis=1)
        df = df.drop_duplicates(subset=["_blog_key"], keep="first")

    out = df[["postDate", "clean_title", "link"]].copy()
    out["날짜"] = out["postDate"].dt.strftime("%Y-%m-%d")
    out.rename(columns={"clean_title": "제목", "link": "블로그링크"}, inplace=True)
    return out[["날짜", "제목", "블로그링크"]].reset_index(drop=True)


def _nav_compute_vol_ratio_4w(vol_s: pd.Series) -> pd.Series:
    v_clean = pd.to_numeric(vol_s, errors="coerce").fillna(0.0)
    win_20 = v_clean.shift(1).rolling(window=20, min_periods=5).mean()
    win_4 = v_clean.shift(1).rolling(window=4, min_periods=1).mean()
    avg_prior = win_20.combine_first(win_4)
    return pd.Series(np.where(avg_prior > 0, v_clean / avg_prior, 0.0), index=v_clean.index, dtype=float)


def _nav_compute_mansfield_rs_daily(s_series: pd.Series, bench_series: pd.Series) -> pd.Series:
    s_clean = pd.to_numeric(s_series, errors="coerce").ffill().bfill()
    if bench_series is None or bench_series.empty:
        return pd.Series(0.0, index=s_series.index, dtype=float)
    b_clean = pd.to_numeric(bench_series, errors="coerce").ffill().bfill().reindex(s_series.index).ffill().bfill()
    rs_ratio = (s_clean / b_clean.replace(0.0, np.nan)).replace([np.inf, -np.inf], np.nan).ffill().bfill()
    rs_ma = rs_ratio.rolling(window=252, min_periods=40).mean()
    mrs = ((rs_ratio / rs_ma.replace(0.0, np.nan)) - 1.0) * 100.0
    return mrs.replace([np.inf, -np.inf], np.nan).interpolate(method="linear", limit_direction="both").fillna(0.0)


def _build_naver_style_4panel_chart(
    result_df: pd.DataFrame,
    ohlcv_df: pd.DataFrame,
    bench_series: pd.Series,
    bench_label: str,
    keyword: str,
    ticker: str,
    end_date: datetime,
) -> tuple[go.Figure, dict]:
    price_start_dt = pd.Timestamp(end_date) - timedelta(days=365)
    price_end_dt = pd.Timestamp(end_date)
    all_dates_idx = pd.date_range(start=price_start_dt.normalize(), end=price_end_dt.normalize(), freq="D")
    base_df = pd.DataFrame({"Date": all_dates_idx.strftime("%Y-%m-%d")})

    if result_df is not None and not result_df.empty and "날짜" in result_df.columns:
        blog_counts = result_df.groupby("날짜").size().reset_index(name="블로그건수").rename(columns={"날짜": "Date"})
    else:
        blog_counts = pd.DataFrame(columns=["Date", "블로그건수"])

    blog_merged = pd.merge(base_df, blog_counts, on="Date", how="left")
    blog_merged["블로그건수"] = blog_merged["블로그건수"].fillna(0).astype(int)
    blog_merged["dt"] = pd.to_datetime(blog_merged["Date"])

    brk_info = {"curr_vol_ratio_4w": 0.0, "curr_rs": 0.0}

    fig = make_subplots(
        rows=4,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.085,
        row_heights=[0.42, 0.18, 0.18, 0.22],
        subplot_titles=(
            f"주가 차트 ({ticker} · 주가 / 이동평균선 / 주가 단계)",
            "거래량 (최근 4주 평균 대비 배수)",
            f"Mansfield RS (vs {bench_label}, %)",
            "블로그 검색량",
        ),
    )

    mrs_y_min, mrs_y_max = -15.0, 15.0

    if ohlcv_df is not None and not ohlcv_df.empty and "Close" in ohlcv_df.columns:
        df_s = ohlcv_df.copy()
        df_s.index = pd.to_datetime(df_s.index)
        df_s = df_s.sort_index()
        close_full = pd.to_numeric(df_s["Close"], errors="coerce").dropna()
        vol_full = pd.to_numeric(df_s.get("Volume", 0.0), errors="coerce").reindex(close_full.index).fillna(0.0)
        ma50_full = close_full.rolling(window=50, min_periods=10).mean()
        ma150_full = close_full.rolling(window=150, min_periods=30).mean()
        ma200_full = close_full.rolling(window=200, min_periods=40).mean()
        mrs_full = _nav_compute_mansfield_rs_daily(close_full, bench_series)

        mask = (close_full.index >= price_start_dt) & (close_full.index <= price_end_dt)
        s_close, s_vol = close_full.loc[mask], vol_full.loc[mask]
        s_ma50, s_ma150, s_ma200 = ma50_full.loc[mask], ma150_full.loc[mask], ma200_full.loc[mask]
        s_mrs = mrs_full.loc[mask]

        if not s_close.empty:
            s_vol_ratio_4w = _nav_compute_vol_ratio_4w(s_vol)
            stages = _classify_stage_sequence(s_close, s_ma150.combine_first(s_ma50), slope_lookback=20)
            stage_series = pd.Series(stages, index=s_close.index, dtype=str)
            stage_blocks = _build_stage_blocks(s_close.index, stages)

            for blk in stage_blocks:
                style = STAGE_VISUAL_STYLE.get(blk["stage"], STAGE_VISUAL_STYLE["데이터 부족"])
                fig.add_vrect(x0=blk["start_date"], x1=blk["end_date"], fillcolor=style["fill"], line_width=0, layer="below", row=1, col=1)
                if (blk["end_idx"] - blk["start_idx"] + 1) >= 20:
                    mid_dt = blk["start_date"] + (blk["end_date"] - blk["start_date"]) / 2
                    fig.add_annotation(x=mid_dt, y=1.0, yref="y domain", text=style["short"], showarrow=False, yshift=5, font=dict(size=9, color=style["line"]))

            seen_stages: set[str] = set()
            for blk in stage_blocks:
                s_i, e_i = blk["start_idx"], min(len(s_close) - 1, blk["end_idx"] + 1)
                seg = s_close.iloc[s_i : e_i + 1]
                if seg.empty:
                    continue
                st_lbl = blk["stage"]
                style = STAGE_VISUAL_STYLE.get(st_lbl, STAGE_VISUAL_STYLE["데이터 부족"])
                show_leg = st_lbl not in seen_stages
                seen_stages.add(st_lbl)
                fig.add_trace(
                    go.Scatter(
                        x=seg.index, y=seg.values, mode="lines", name=st_lbl, legendgroup=st_lbl, showlegend=show_leg,
                        line=dict(color=style["line"], width=2.2), customdata=stage_series.iloc[s_i : e_i + 1].tolist(),
                        hovertemplate="날짜: %{x|%Y-%m-%d}<br>주가: %{y:,.0f}원<br>단계: %{customdata}<extra></extra>",
                    ),
                    row=1, col=1,
                )

            for m_s, m_lbl, m_col, m_dash in [
                (s_ma150, "150일선", "#f97316", "dash"),
                (s_ma50, "50일선", "#38bdf8", "dot"),
                (s_ma200, "200일선", "#a855f7", "dashdot"),
            ]:
                if m_s.notna().any():
                    fig.add_trace(
                        go.Scatter(
                            x=m_s.index, y=m_s.values, mode="lines", name=m_lbl,
                            line=dict(color=m_col, width=1.6, dash=m_dash),
                            hovertemplate=f"날짜: %{{x|%Y-%m-%d}}<br>{m_lbl}: %{{y:,.0f}}원<extra></extra>",
                        ),
                        row=1, col=1,
                    )

            close_arr = s_close.to_numpy(dtype=float)
            prev_arr = np.roll(close_arr, 1)
            prev_arr[0] = close_arr[0]
            vol_colors = ["#22c55e" if c >= p else "#ef4444" for c, p in zip(close_arr, prev_arr)]

            fig.add_trace(
                go.Bar(
                    x=s_vol.index, y=s_vol.to_numpy(dtype=float), name="거래량 (4주평균비)",
                    marker=dict(color=vol_colors, opacity=0.75), customdata=s_vol_ratio_4w.to_numpy(dtype=float),
                    hovertemplate="날짜: %{x|%Y-%m-%d}<br>거래량: %{y:,.0f}주<br>최근 4주 평균 대비: %{customdata:.2f}배<extra></extra>",
                ),
                row=2, col=1,
            )

            mrs_arr = s_mrs.to_numpy(dtype=float)
            mrs_finite = mrs_arr[np.isfinite(mrs_arr)]
            if mrs_finite.size > 0:
                abs_b = max(abs(float(np.min(mrs_finite))), abs(float(np.max(mrs_finite))), 5.0)
                mrs_y_min, mrs_y_max = -abs_b * 1.15, abs_b * 1.15
                fig.add_hrect(y0=0.0, y1=mrs_y_max, fillcolor="rgba(16, 185, 129, 0.08)", line_width=0, row=3, col=1)
                fig.add_hrect(y0=mrs_y_min, y1=0.0, fillcolor="rgba(239, 68, 68, 0.08)", line_width=0, row=3, col=1)
                fig.add_hline(y=0.0, line=dict(color="#38bdf8", width=1.1, dash="solid"), row=3, col=1)

            fig.add_trace(
                go.Scatter(
                    x=s_mrs.index, y=mrs_arr, mode="lines", name=f"Mansfield RS ({bench_label})",
                    line=dict(color="#eab308", width=2.0),
                    hovertemplate=f"날짜: %{{x|%Y-%m-%d}}<br>Mansfield RS ({bench_label}): %{{y:+.2f}}%<extra></extra>",
                ),
                row=3, col=1,
            )

            brk_info["curr_vol_ratio_4w"] = float(s_vol_ratio_4w.iloc[-1]) if not s_vol_ratio_4w.empty else 0.0
            brk_info["curr_rs"] = float(s_mrs.iloc[-1]) if not s_mrs.empty else 0.0

    fig.add_trace(
        go.Bar(
            x=blog_merged["dt"], y=blog_merged["블로그건수"], name="블로그 검색량 (건)",
            marker=dict(color="#22c55e"),
            hovertemplate="날짜: %{x|%Y-%m-%d}<br>블로그 검색량: %{y}건<extra></extra>",
        ),
        row=4, col=1,
    )

    fig.update_layout(
        title=dict(text=f"<b>📈 {keyword} — 주가 · 거래량(4주비) · Mansfield RS · 블로그 검색량</b>", font=dict(size=14, color="#f8fafc"), x=0.01, y=0.988),
        template="plotly_dark", paper_bgcolor="#0b1120", plot_bgcolor="#0f172a", height=860,
        margin=dict(l=55, r=20, t=120, b=50), hovermode="x unified",
        legend=dict(orientation="h", yanchor="bottom", y=1.05, xanchor="left", x=0.0, font=dict(size=9.5)),
    )
    for r_idx in (1, 2, 3, 4):
        fig.update_xaxes(type="date", range=[price_start_dt, price_end_dt], showgrid=True, gridcolor="rgba(148, 163, 184, 0.12)", row=r_idx, col=1)
    fig.update_yaxes(title_text="주가 (원)", tickformat=",", row=1, col=1)
    fig.update_yaxes(title_text="거래량 (주)", tickformat=",", row=2, col=1)
    fig.update_yaxes(title_text="RS (%)", ticksuffix="%", tickformat=".1f", autorange=False, range=[mrs_y_min, mrs_y_max], row=3, col=1)
    max_cnt = max(int(blog_merged["블로그건수"].max()), 1)
    fig.update_yaxes(title_text="검색량 (건)", range=[0, max_cnt * 1.25], dtick=max(1, max_cnt // 4), row=4, col=1)
    return fig, brk_info


# ==============================================================================
# 엑셀 내보내기 & 업로드 파싱
# ==============================================================================
def _export_records_to_xlsx(records: list[dict]) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "기업별_태그"
    ws.freeze_panes = "A2"

    headers = [
        "종목코드", "기업", "시장구분", "WishLists", "태그", "태그 설명",
        "일정", "투자아이디어", "BM", "밸류체인", "주요가격 급등락 원인",
        "PEERS", "FnGuide", "최종수정일시",
    ]
    thin_side = Side(border_style="thin", color="CBD5E1")
    med_bottom = Side(border_style="medium", color="334155")
    header_fill = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
    header_font = Font(name="맑은 고딕", size=10, bold=True, color="FFFFFF")

    ws.row_dimensions[1].height = 24
    for c_idx, h_text in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=c_idx, value=h_text)
        cell.fill, cell.font = header_fill, header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=med_bottom)

    body_font = Font(name="맑은 고딕", size=10, color="111827")
    link_font = Font(name="맑은 고딕", size=10, bold=True, color="0369A1", underline="single")
    zebra_fill = PatternFill(start_color="F8FAFC", end_color="F8FAFC", fill_type="solid")

    for r_idx, rec in enumerate(records, start=2):
        code_val = str(rec.get("code") or "").strip()
        name_val = str(rec.get("name") or "").strip()
        wish_val = str(rec.get("wishlists") or rec.get("industry") or "").strip()
        tags_str = ", ".join(rec.get("tags", []))
        descs_str = "\n".join(rec.get("tag_descriptions", []))
        fg_url = _build_fnguide_url(code_val) if code_val else ""

        row_vals = [
            code_val, name_val, str(rec.get("market") or "").strip(), wish_val, tags_str, descs_str,
            str(rec.get("schedule") or "").strip(), str(rec.get("idea") or "").strip(),
            str(rec.get("bm") or "").strip(), str(rec.get("value_chain") or "").strip(),
            str(rec.get("spike_reason") or "").strip(), str(rec.get("peers") or "").strip(),
            f"FnGuide-{name_val}" if code_val else "-", str(rec.get("updated_at") or "").strip(),
        ]
        ws.row_dimensions[r_idx].height = 28
        for c_idx, val in enumerate(row_vals, start=1):
            cell = ws.cell(row=r_idx, column=c_idx, value=val)
            cell.font = body_font
            if r_idx % 2 == 0:
                cell.fill = zebra_fill
            cell.border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)
            if c_idx == 1:
                cell.alignment = Alignment(horizontal="center", vertical="top")
                cell.number_format = "@"
            elif c_idx == 13 and fg_url:
                cell.hyperlink, cell.font = fg_url, link_font
            else:
                cell.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)

    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf.getvalue()


def _export_wishlists_to_xlsx(wishlist_rows: list[dict]) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "WishLists"
    ws.freeze_panes = "A2"
    for c_idx, h_text in enumerate(["기업명", "WishLists"], start=1):
        cell = ws.cell(row=1, column=c_idx, value=h_text)
        cell.fill = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
        cell.font = Font(name="맑은 고딕", size=10, bold=True, color="FFFFFF")
    for r_idx, row_item in enumerate(wishlist_rows, start=2):
        ws.cell(row=r_idx, column=1, value=str(row_item.get("기업명") or "").strip())
        c2 = ws.cell(row=r_idx, column=2, value=str(row_item.get("WishLists") or "").strip())
        c2.alignment = Alignment(wrap_text=True, vertical="top")
    ws.column_dimensions["A"].width = 24
    ws.column_dimensions["B"].width = 64
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf.getvalue()


def _parse_uploaded_xlsx_records(file_bytes: bytes, listing_df: pd.DataFrame, now_str: str) -> tuple[list[dict], list[str]]:
    errors: list[str] = []
    try:
        df = pd.read_excel(BytesIO(file_bytes), dtype=str).fillna("")
    except Exception as e:
        return [], [f"엑셀 파일을 읽는 중 오류가 발생했습니다: {e}"]
    if df.empty:
        return [], ["엑셀 파일에 데이터가 없습니다."]

    col_map: dict[str, str] = {}
    alias_map = {
        "code": {"종목코드", "코드", "code", "ticker"},
        "name": {"기업", "기업명", "종목", "종목명", "company", "name"},
        "market": {"시장구분", "시장", "market"},
        "wishlists": {"wishlists", "wishlist", "위시리스트", "산업", "업종", "industry", "sector"},
        "tags": {"태그", "tags", "tag"},
        "tag_descriptions": {"태그설명", "설명", "tag_descriptions", "descriptions"},
        "schedule": {"일정", "주요일정", "schedule", "events"},
        "idea": {"투자아이디어", "아이디어", "메모", "idea"},
        "bm": {"bm", "비즈니스모델", "수익모델", "business_model", "businessmodel"},
        "value_chain": {"밸류체인", "가치사슬", "value_chain", "valuechain"},
        "spike_reason": {"주요가격급등락원인", "급등락원인", "가격급등락원인", "spike_reason", "price_driver"},
        "peers": {"peers", "peer", "피어", "피어그룹", "경쟁사"},
        "updated_at": {"최종수정일시", "수정일시", "updated_at"},
    }
    for col in df.columns:
        c_norm = re.sub(r"\s+", "", str(col)).lower()
        for key, aliases in alias_map.items():
            if c_norm in aliases:
                col_map[key] = col

    if "name" not in col_map and "code" not in col_map:
        return [], ["필수 컬럼('기업' 또는 '종목코드')을 찾을 수 없습니다."]
    if "tags" not in col_map:
        return [], ["필수 컬럼('태그')을 찾을 수 없습니다."]

    parsed_list: list[dict] = []
    for row_idx, row in df.iterrows():
        raw_code = str(row[col_map["code"]]).strip() if "code" in col_map else ""
        raw_name = str(row[col_map["name"]]).strip() if "name" in col_map else ""
        raw_tags = str(row[col_map["tags"]]).strip() if "tags" in col_map else ""
        if not (raw_code or raw_name):
            continue
        tags = _parse_multi_items(raw_tags)
        if not tags:
            errors.append(f"{row_idx + 2}행 ({raw_name or raw_code}): 태그가 없어 건너뛰었습니다.")
            continue
        resolved_code, resolved_name, resolved_mkt = _resolve_company(raw_code or raw_name, listing_df)
        final_code = raw_code.zfill(6) if (raw_code and raw_code.isdigit() and len(raw_code) <= 6) else (raw_code or resolved_code)
        final_name = raw_name or resolved_name
        raw_mkt = str(row[col_map["market"]]).strip() if "market" in col_map else ""
        final_mkt = _normalize_market_label(raw_mkt) if raw_mkt else resolved_mkt
        raw_wish = str(row[col_map["wishlists"]]).strip() if "wishlists" in col_map else ""

        parsed_list.append({
            "id": final_code or final_name,
            "code": final_code,
            "name": final_name,
            "market": final_mkt,
            "wishlists": raw_wish,
            "industry": raw_wish,
            "tags": tags,
            "tag_descriptions": _parse_multiline_items(str(row[col_map["tag_descriptions"]]).strip()) if "tag_descriptions" in col_map else [],
            "schedule": str(row[col_map["schedule"]]).strip() if "schedule" in col_map else "",
            "idea": str(row[col_map["idea"]]).strip() if "idea" in col_map else "",
            "bm": str(row[col_map["bm"]]).strip() if "bm" in col_map else "",
            "value_chain": str(row[col_map["value_chain"]]).strip() if "value_chain" in col_map else "",
            "spike_reason": str(row[col_map["spike_reason"]]).strip() if "spike_reason" in col_map else "",
            "peers": str(row[col_map["peers"]]).strip() if "peers" in col_map else "",
            "updated_at": (str(row[col_map["updated_at"]]).strip() if "updated_at" in col_map else "") or now_str,
        })
    return parsed_list, errors


def _merge_or_replace_records(existing: list[dict], incoming: list[dict], mode: str = "merge") -> list[dict]:
    if mode == "replace":
        deduped, seen = [], set()
        for item in incoming:
            key = (item.get("code") or item.get("name") or "").strip().lower()
            if key and key not in seen:
                seen.add(key)
                deduped.append(item)
        return deduped

    merged = [dict(r) for r in existing]
    for inc in incoming:
        inc_code, inc_name = (inc.get("code") or "").strip(), (inc.get("name") or "").strip()
        match_idx = next((i for i, r in enumerate(merged) if (inc_code and r.get("code") == inc_code) or (inc_name and r.get("name") == inc_name)), None)
        if match_idx is not None:
            cur = merged[match_idx]
            cur["tags"] = list(dict.fromkeys((cur.get("tags") or []) + (inc.get("tags") or [])))
            cur["tag_descriptions"] = list(dict.fromkeys((cur.get("tag_descriptions") or []) + (inc.get("tag_descriptions") or [])))
            for k in ("code", "name", "market", "wishlists", "industry", "schedule", "idea", "bm", "value_chain", "spike_reason", "peers", "updated_at"):
                if inc.get(k):
                    cur[k] = inc[k]
        else:
            merged.insert(0, inc)
    return merged


def _render_wishlists_table_section(records: list[dict], file_date_str: str) -> None:
    st.markdown("---")
    st.markdown("### 📝 WishLists 목록 (투자가능 기간 및 이유)")
    wishlist_entries = [
        {
            "기업명": f"{r.get('name', '').strip()} ({r.get('code', '').strip()})" if r.get("code") else r.get("name", "").strip(),
            "WishLists": str(r.get("wishlists") or r.get("industry") or "").strip(),
        }
        for r in records
        if str(r.get("wishlists") or r.get("industry") or "").strip()
    ]
    wish_xlsx_filename = f"WishLists_{file_date_str}.xlsx"
    col_w_info, col_w_dl = st.columns([7.2, 2.8])
    with col_w_info:
        st.caption(f"WishLists가 작성된 기업만 표시됩니다 · 대상 기업: **{len(wishlist_entries)}개**")
    with col_w_dl:
        st.download_button(
            label=f"📥 {wish_xlsx_filename} 다운로드",
            data=_export_wishlists_to_xlsx(wishlist_entries),
            file_name=wish_xlsx_filename,
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            use_container_width=True,
            disabled=len(wishlist_entries) == 0,
            key="nav_download_wishlists_xlsx_btn",
        )
    if wishlist_entries:
        st.dataframe(pd.DataFrame(wishlist_entries, columns=["기업명", "WishLists"]), use_container_width=True, hide_index=True)


# ==============================================================================
# 메인 렌더링
# ==============================================================================
def render():
    now = datetime.now(KST)
    file_date_str = now.strftime("%Y%m%d")
    now_str = now.strftime("%Y-%m-%d %H:%M:%S")
    xlsx_filename = f"기업별_태그_{file_date_str}.xlsx"

    if "nav_records" not in st.session_state or "nav_storage_status" not in st.session_state:
        loaded_recs, loaded_status = _load_records()
        st.session_state["nav_records"] = loaded_recs
        st.session_state["nav_storage_status"] = loaded_status
    st.session_state.setdefault("nav_selected_tag", "전체")
    st.session_state.setdefault("nav_selected_record_id", None)
    st.session_state.setdefault("nav_expand_filter", None)
    st.session_state.setdefault("nav_edit_target_id", None)
    st.session_state.setdefault("nav_new_form_ver", 0)
    st.session_state.setdefault("nav_flash_msg", None)

    records: list[dict] = st.session_state["nav_records"]
    storage_status: str = st.session_state.get("nav_storage_status", "")

    col_title, col_dl = st.columns([7.2, 2.8])
    with col_title:
        st.markdown("## 🧭 기업별 태그 & 투자아이디어 Navigator")
        st.caption(f"저장 상태: **{storage_status}** | 로컬 캐시: `{STORAGE_FILE}` | 등록 기업: **{len(records)}개**")
    with col_dl:
        st.download_button(
            label=f"📥 {xlsx_filename} 다운로드",
            data=_export_records_to_xlsx(records),
            file_name=xlsx_filename,
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            use_container_width=True,
            type="primary",
            disabled=len(records) == 0,
            key="nav_download_xlsx_btn",
        )

    flash_msg = st.session_state.pop("nav_flash_msg", None)
    if flash_msg:
        st.success(flash_msg)

    edit_id = st.session_state.get("nav_edit_target_id")
    editing_rec = next((r for r in records if r["id"] == edit_id), None)

    with st.expander(
        f"✏️ 기업별 태그 등록 / 수정 & 엑셀 업로드 {'(수정 모드: ' + editing_rec['name'] + ')' if editing_rec else ''}",
        expanded=(len(records) == 0 or editing_rec is not None or bool(flash_msg)),
    ):
        up_col1, up_col2, up_col3 = st.columns([5.2, 2.6, 2.2])
        with up_col1:
            uploaded_xlsx = st.file_uploader("엑셀 파일 선택 (.xlsx)", type=["xlsx"], key="nav_upload_xlsx_file", label_visibility="collapsed")
        with up_col2:
            upload_mode_label = st.radio("반영 방식", ["기존 자료에 병합", "기존 자료 덮어쓰기"], horizontal=True, key="nav_upload_mode_radio")
        with up_col3:
            apply_upload_clicked = st.button("📤 엑셀 내용 반영", use_container_width=True, disabled=(uploaded_xlsx is None), key="nav_apply_upload_btn")

        if apply_upload_clicked and uploaded_xlsx is not None:
            incoming_recs, parse_errs = _parse_uploaded_xlsx_records(uploaded_xlsx.getvalue(), _load_krx_listing(), now_str)
            for err_msg in parse_errs:
                st.warning(err_msg)
            if incoming_recs:
                mode_key = "replace" if upload_mode_label == "기존 자료 덮어쓰기" else "merge"
                updated_recs = _merge_or_replace_records(records, incoming_recs, mode=mode_key)
                save_msg = _save_records(updated_recs)
                st.session_state["nav_records"] = updated_recs
                st.session_state["nav_selected_record_id"] = incoming_recs[0]["id"]
                st.session_state["nav_flash_msg"] = f"✅ 엑셀에서 **{len(incoming_recs)}개** 기업 반영 ({save_msg})."
                st.rerun()

        form_key = f"nav_entry_form_edit_{edit_id}" if edit_id else f"nav_entry_form_new_{st.session_state['nav_new_form_ver']}"
        with st.form(key=form_key, clear_on_submit=False):
            in_company = st.text_input("기업 (필수)", value=(f"{editing_rec['name']} ({editing_rec['code']})" if editing_rec and editing_rec.get("code") else (editing_rec["name"] if editing_rec else "")))
            in_wishlists = st.text_area("WishLists", value=(editing_rec.get("wishlists") or "") if editing_rec else "", height=80)
            in_tags = st.text_area("태그 (필수)", value="\n".join(editing_rec.get("tags", [])) if editing_rec else "", height=90)
            in_tag_descs = st.text_area("태그 설명", value="\n".join(editing_rec.get("tag_descriptions", [])) if editing_rec else "", height=80)
            in_schedule = st.text_area("일정", value=editing_rec.get("schedule", "") if editing_rec else "", height=70)
            in_idea = st.text_area("투자아이디어", value=editing_rec.get("idea", "") if editing_rec else "", height=70)
            in_bm = st.text_area("BM", value=editing_rec.get("bm", "") if editing_rec else "", height=70)
            in_value_chain = st.text_area("밸류체인", value=editing_rec.get("value_chain", "") if editing_rec else "", height=70)
            in_spike = st.text_area("주요가격 급등락 원인", value=editing_rec.get("spike_reason", "") if editing_rec else "", height=70)
            in_peers = st.text_area("PEERS", value=editing_rec.get("peers", "") if editing_rec else "", height=70)
            submitted = st.form_submit_button("💾 저장 / 수정 반영", type="primary", use_container_width=True)

        if submitted:
            raw_comp = (in_company or "").strip()
            m_paren = re.match(r"^(.+?)\s*\(([0-9A-Za-z]{6})\)$", raw_comp)
            lookup_query = m_paren.group(2) if m_paren else raw_comp
            parsed_tags = _parse_multi_items(in_tags)
            if not lookup_query or not parsed_tags:
                st.error("기업명/종목코드와 최소 1개 이상의 태그를 입력해 주세요.")
            else:
                code, resolved_name, market = _resolve_company(lookup_query, _load_krx_listing())
                target_id = editing_rec["id"] if editing_rec else (code or resolved_name)
                new_entry = {
                    "id": target_id, "code": code, "name": resolved_name, "market": market,
                    "wishlists": (in_wishlists or "").strip(), "industry": (in_wishlists or "").strip(),
                    "tags": parsed_tags, "tag_descriptions": _parse_multiline_items(in_tag_descs),
                    "schedule": (in_schedule or "").strip(), "idea": (in_idea or "").strip(),
                    "bm": (in_bm or "").strip(), "value_chain": (in_value_chain or "").strip(),
                    "spike_reason": (in_spike or "").strip(), "peers": (in_peers or "").strip(),
                    "updated_at": now_str,
                }
                idx = next((i for i, r in enumerate(records) if r["id"] == target_id), None)
                if idx is not None:
                    records[idx] = new_entry
                else:
                    records.insert(0, new_entry)
                save_msg = _save_records(records)
                st.session_state["nav_records"] = records
                st.session_state["nav_selected_record_id"] = new_entry["id"]
                st.session_state["nav_edit_target_id"] = None
                st.session_state["nav_new_form_ver"] += 1
                st.session_state["nav_flash_msg"] = f"✅ **{resolved_name}** 저장 완료 ({save_msg})."
                st.rerun()

        _render_wishlists_table_section(records, file_date_str)

    if not records:
        st.info("상단에서 기업을 등록하거나 엑셀 파일을 업로드해 주세요.")
        return

    # 태그 필터 & 검색
    tag_counts: dict[str, int] = {}
    for rec in records:
        for tg in rec.get("tags", []):
            tag_counts[tg] = tag_counts.get(tg, 0) + 1
    sorted_tags = sorted(tag_counts.items(), key=lambda x: (-x[1], x[0]))

    keyword_search = st.text_input("키워드 검색", value="", key="nav_keyword_search_box")
    current_selected_tag = st.session_state.get("nav_selected_tag", "전체")
    if current_selected_tag != "전체" and current_selected_tag not in tag_counts:
        current_selected_tag = "전체"

    tag_btns = [("전체", f"전체 ({len(records)})")] + [(tg, f"#{tg} ({cnt})") for tg, cnt in sorted_tags]
    cols = st.columns(min(8, max(1, len(tag_btns))))
    for idx_b, (tg_key, tg_label) in enumerate(tag_btns[:8]):
        with cols[idx_b]:
            if st.button(tg_label, key=f"nav_tag_top_{tg_key}", type="primary" if current_selected_tag == tg_key else "secondary", use_container_width=True):
                st.session_state["nav_selected_tag"] = tg_key
                st.rerun()

    filtered_records = records if current_selected_tag == "전체" else [r for r in records if current_selected_tag in r.get("tags", [])]
    kw = (keyword_search or "").strip().lower()
    if kw:
        filtered_records = [
            r for r in filtered_records
            if kw in r.get("name", "").lower() or kw in r.get("code", "").lower() or any(kw in t.lower() for t in r.get("tags", []))
        ]
    if not filtered_records:
        st.warning("일치하는 기업이 없습니다.")
        return

    if st.session_state.get("nav_selected_record_id") not in {r["id"] for r in filtered_records}:
        st.session_state["nav_selected_record_id"] = filtered_records[0]["id"]

    # 좌우 분할
    left_col, right_col = st.columns([4.5, 5.5], gap="large")
    with left_col:
        st.markdown(f"### 📋 기업 목록 ({len(filtered_records)}건)")
        for rec in filtered_records:
            is_sel = st.session_state.get("nav_selected_record_id") == rec["id"]
            c1, c2 = st.columns([8.0, 2.0])
            with c1:
                if st.button(f"{rec['name']} ({rec.get('code') or '-'})", key=f"nav_sel_{rec['id']}", type="primary" if is_sel else "secondary", use_container_width=True):
                    st.session_state["nav_selected_record_id"] = rec["id"]
                    st.rerun()
            with c2:
                if st.button("✏️", key=f"nav_ed_{rec['id']}", use_container_width=True):
                    st.session_state["nav_edit_target_id"] = rec["id"]
                    st.rerun()
            if rec.get("tags"):
                st.caption(" ".join(f"#{t}" for t in rec["tags"]))

    with right_col:
        selected_rec = next((r for r in filtered_records if r["id"] == st.session_state.get("nav_selected_record_id")), filtered_records[0])
        sel_code = str(selected_rec.get("code") or "").strip()
        sel_name = str(selected_rec.get("name") or "").strip()
        sel_market = str(selected_rec.get("market") or "KRX").strip()

        c_rhead, c_rtf = st.columns([6.5, 3.5])
        with c_rhead:
            st.markdown(f"### 📈 {sel_name} ({sel_code or '코드미상'})")
        with c_rtf:
            chart_tf = st.radio("차트 주기", ["일봉", "주봉"], index=1, horizontal=True, key="nav_right_chart_timeframe")

        if not sel_code:
            sel_code, _, resolved_m = _resolve_company(sel_name, _load_krx_listing())
            if resolved_m:
                sel_market = resolved_m

        if not sel_code:
            st.warning("종목코드를 찾지 못해 차트를 표시할 수 없습니다.")
            return

        kospi_daily = _fetch_index_history("KS11", "^KS11")
        kosdaq_daily = _fetch_index_history("KQ11", "^KQ11")
        ohlcv_df = _fetch_stock_ohlcv_history(sel_code, sel_market)
        chart_item = _prepare_company_item(sel_code, sel_name, sel_market, ohlcv_df, kospi_daily, kosdaq_daily, chart_tf)

        now_kst_chart = datetime.now(KST).replace(tzinfo=None)
        bench_series_daily = kosdaq_daily if _is_kosdaq_market(sel_market) else kospi_daily
        bench_lbl_daily = "KOSDAQ" if _is_kosdaq_market(sel_market) else "KOSPI"

        c_b1, c_b2 = st.columns([1.4, 1.0])
        with c_b1:
            blog_months = st.selectbox("블로그 수집 기간", [3, 6, 12], index=1, format_func=lambda m: f"최근 {m}개월", key=f"nav_blog_months_{sel_code}")
        with c_b2:
            blog_only_latest = st.checkbox("블로그별 최신 1건", value=True, key=f"nav_blog_latest_{sel_code}")

        blog_df = _nav_fetch_company_blogs(sel_name, months=blog_months, max_fetch=300, only_latest_per_blog=blog_only_latest)

        if chart_item is not None:
            _render_company_header(chart_item)

        fig_4p, _ = _build_naver_style_4panel_chart(
            result_df=blog_df,
            ohlcv_df=ohlcv_df,
            bench_series=bench_series_daily,
            bench_label=bench_lbl_daily,
            keyword=sel_name,
            ticker=sel_code,
            end_date=now_kst_chart,
        )
        st.plotly_chart(fig_4p, use_container_width=True, key=f"nav_4panel_chart_{sel_code}_{blog_months}_{blog_only_latest}")

        st.markdown("---")
        st.subheader(f"📋 블로그 검색 결과 (수집결과목록 · {len(blog_df)}건)")
        client_id_chk, client_secret_chk = _nav_get_naver_credentials()
        if not client_id_chk or not client_secret_chk:
            st.info("네이버 블로그 API 키(`NAVER_CLIENT_ID`, `NAVER_CLIENT_SECRET`)를 Secrets 또는 환경변수에 등록해 주세요.")
        elif blog_df.empty:
            st.info(f"최근 {blog_months}개월 내 '{sel_name}' 제목 일치 블로그 검색 결과가 없습니다.")
        else:
            st.dataframe(
                blog_df,
                use_container_width=True,
                hide_index=True,
                height=360,
                column_config={
                    "날짜": st.column_config.TextColumn("날짜", width="small"),
                    "제목": st.column_config.TextColumn("제목", width="large"),
                    "블로그링크": st.column_config.LinkColumn("블로그링크", display_text="링크 이동"),
                },
            )


if __name__ == "__main__":
    st.set_page_config(page_title="기업별 태그 Navigator", layout="wide")
    render()
