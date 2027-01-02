# modules/04_evening_routine.py
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
import hashlib
from io import BytesIO
import json
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import quote_plus
from zoneinfo import ZoneInfo

import matplotlib.dates as mdates
from matplotlib.backends.backend_pdf import PdfPages
import matplotlib.font_manager as fm
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import plotly.graph_objects as go
import plotly.io as pio
from plotly.subplots import make_subplots
import streamlit as st
import yfinance as yf

MENU_NAME = "10분 저녁 루틴"
KST = ZoneInfo("Asia/Seoul")
ALL_STOCKS_JSON_PATH = Path("./assets/all_stocks.json")

STAGE_1 = "1단계 (바닥/기초)"
STAGE_2 = "2단계 (상승 국면)"
STAGE_3 = "3단계 (천장/횡보)"
STAGE_4 = "4단계 (하락 국면)"
STAGE_NA = "데이터 부족"

STAGE_SORT_ORDER: dict[str, int] = {
    STAGE_1: 1,
    STAGE_2: 2,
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

SECTOR_KEYWORDS: list[tuple[str, list[str]]] = [
    ("반도체", ["반도체", "하이닉스", "삼성전자", "한미반도체", "이수페타시스", "주성엔지니어링", "원익ips", "이오테크닉스", "리노공업", "심텍", "대덕전자", "hpsp"]),
    ("바이오/헬스케어", ["바이오", "제약", "헬스케어", "셀트리온", "삼성바이오로직스", "알테오젠", "유한양행", "파마리서치", "루닛", "의료"]),
    ("로봇/자동차/2차전지", ["로봇", "자동차", "현대차", "기아", "2차전지", "배터리", "lg에너지솔루션", "에코프로", "포스코퓨처엠", "레인보우로보틱스", "로보티즈"]),
    ("조선/방산", ["조선", "방산", "한화에어로스페이스", "한화오션", "hd한국조선해양", "hd현대중공업", "현대로템", "lig넥스원", "한국항공우주"]),
    ("화장품/음식료", ["화장품", "뷰티", "푸드", "식품", "삼양식품", "아모레퍼시픽", "코스맥스", "에이피알", "오리온", "농심"]),
    ("엔터/컨텐츠/인터넷", ["엔터", "미디어", "게임", "크래프톤", "하이브", "에스엠", "jyp", "naver", "카카오", "스튜디오드래곤"]),
    ("금융", ["은행", "증권", "보험", "금융", "kb금융", "신한지주", "하나금융지주", "우리금융지주", "미래에셋증권", "삼성화재"]),
    ("AIDC/전력/원전", ["전력", "원자력", "건설", "hd현대일렉트릭", "효성중공업", "ls electric", "두산에너빌리티", "현대건설"]),
]


def _build_fnguide_url(code: str) -> str:
    clean_code = "".join(ch for ch in str(code or "").strip().split(".")[0] if ch.isalnum())
    if clean_code.isdigit():
        clean_code = clean_code.zfill(6)
    return f"https://wcomp.fnguide.com/?c_id=AA&menu_type=01&cmp_cd={clean_code}"


def _build_google_news_url(name: str) -> str:
    query_text = quote_plus(str(name or "").strip())
    return (
        f"https://www.google.com/search?q={query_text}"
        "&newwindow=1&sca_esv=010e10ccd03b4a9b&tbm=nws"
        "&sxsrf=AKL5yDjSgbmT4x_tcLyEqFAOUGo-hnIKGg:1796624200236"
        "&source=lnt&tbs=qdr:w&sa=X"
        "&ved=2ahUKEwjouv_Z0sCYAxVrbvUHHTeSHZ0QpwV6BAgHEAw"
        "&biw=1600&bih=766&dpr=1.2"
    )


def _format_recent_breakout_label(
    date_str: str | None,
    vol_ratio_4w: float | None,
    rs_val: float | None,
    rs_fmt: str = "+.1f",
) -> str:
    d_part = str(date_str or "").strip() or "-"
    v_val = float(vol_ratio_4w) if (vol_ratio_4w is not None and np.isfinite(vol_ratio_4w)) else 0.0
    v_part = f"{v_val:.1f}배"
    if rs_val is not None and np.isfinite(rs_val):
        rs_part = f"RS {float(rs_val):{rs_fmt}}%"
    else:
        rs_part = "RS -"
    return f"최근돌파: {d_part} / {v_part} / {rs_part}"


def _sanitize_filename_part(text: str) -> str:
    cleaned = "".join(
        ch if ch.isalnum() or ch in {"_", "-"} or ("\uac00" <= ch <= "\ud7a3") else "_"
        for ch in (text or "").strip()
    )
    while "__" in cleaned:
        cleaned = cleaned.replace("__", "_")
    return cleaned.strip("_") or "항목"


def _build_timeframe_pdf_filename(base_prefix: str, timeframe: str, file_date_str: str) -> str:
    safe_prefix = _sanitize_filename_part(base_prefix)
    safe_tf = "일봉" if timeframe == "일봉" else "주봉"
    return f"{safe_prefix}_{safe_tf}_{file_date_str}.PDF"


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
    return "KOSDAQ" in (market or "").strip().upper() or (market or "").strip().upper() == "KQ"


def _infer_sector(name: str, provided_sector: str | None) -> str:
    if provided_sector and str(provided_sector).strip() and str(provided_sector).strip().lower() not in {"nan", "none", "null"}:
        return str(provided_sector).strip()
    low = (name or "").lower()
    for sector_name, keywords in SECTOR_KEYWORDS:
        if any(k in low for k in keywords):
            return sector_name
    return "기타 섹터"


def _load_universe_from_json(json_path: Path = ALL_STOCKS_JSON_PATH) -> tuple[pd.DataFrame, dict, str | None]:
    """
    ./assets/all_stocks.json 파일을 읽어 종목 DataFrame과 메타데이터를 반환합니다.
    예상 JSON 구조:
    {
        "menu_name": "전종목 엑셀 json 변환",
        "updated_at": "2027-01-02 11:27:37 (KST)",
        "source": "전종목_네이버증권_업종별.xlsx",
        "count": 2349,
        "rows": [
            {
                "종목코드": "000210",
                "종목명": "DL",
                "시장구분": "KOSPI",
                "섹터": "화학",
                "WI26": "화학",
                "네이버증권_업종별": "화학"
            }, ...
        ]
    }
    """
    if not json_path.exists():
        return pd.DataFrame(), {}, f"종목 데이터 파일을 찾을 수 없습니다: `{json_path}`"

    try:
        raw_bytes = json_path.read_bytes()
        payload = json.loads(raw_bytes.decode("utf-8-sig"))
    except Exception as exc:
        return pd.DataFrame(), {}, f"JSON 파일을 읽는 중 오류가 발생했습니다: {exc}"

    meta: dict = {}
    if isinstance(payload, dict):
        meta = {
            "menu_name": payload.get("menu_name", ""),
            "updated_at": payload.get("updated_at", ""),
            "source": payload.get("source", ""),
            "count": payload.get("count", 0),
            "sig": f"{json_path.as_posix()}_{hashlib.md5(raw_bytes).hexdigest()}",
        }
        rows = payload.get("rows", [])
    elif isinstance(payload, list):
        meta = {
            "menu_name": "",
            "updated_at": "",
            "source": json_path.name,
            "count": len(payload),
            "sig": f"{json_path.as_posix()}_{hashlib.md5(raw_bytes).hexdigest()}",
        }
        rows = payload
    else:
        return pd.DataFrame(), {}, "지원하지 않는 JSON 구조입니다. (`rows` 배열이 필요합니다.)"

    if not isinstance(rows, list) or not rows:
        return pd.DataFrame(), meta, "`all_stocks.json`의 `rows` 항목에 데이터가 없습니다."

    records: list[dict] = []
    seen_codes: set[str] = set()

    for row in rows:
        if not isinstance(row, dict):
            continue

        raw_code = str(
            row.get("종목코드")
            or row.get("코드")
            or row.get("code")
            or row.get("symbol")
            or row.get("ticker")
            or ""
        ).strip()
        raw_name = str(
            row.get("종목명")
            or row.get("기업명")
            or row.get("name")
            or row.get("company")
            or ""
        ).strip()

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

        name = raw_name if raw_name and raw_name.lower() not in {"nan", "none"} else code
        raw_mkt = str(row.get("시장구분") or row.get("시장") or row.get("market") or "KOSPI").strip()
        market = _normalize_market_label(raw_mkt)

        raw_sec = str(
            row.get("섹터")
            or row.get("WI26")
            or row.get("네이버증권_업종별")
            or row.get("업종")
            or row.get("sector")
            or ""
        ).strip()
        sector = _infer_sector(name, raw_sec)

        records.append({
            "code": code,
            "name": name,
            "market": market,
            "sector": sector,
        })

    if not records:
        return pd.DataFrame(), meta, "JSON에서 유효한 6자리 종목코드 행을 찾지 못했습니다."

    return pd.DataFrame(records), meta, None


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
            df_y = yf.download(yf_sym, start=start_dt, end=end_dt + timedelta(days=1), auto_adjust=True, progress=False)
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

    if vol_s.empty:
        vol_s = pd.Series(0.0, index=close_s.index, dtype=float)
    else:
        vol_s = vol_s.reindex(close_s.index).fillna(0.0)

    return pd.DataFrame({"Close": close_s, "Volume": vol_s})


def _compute_mansfield_rs_13rs(s_weekly: pd.Series, bench_daily: pd.Series) -> tuple[pd.Series, pd.Series]:
    s_clean = pd.to_numeric(s_weekly, errors="coerce").ffill().bfill()
    if bench_daily is None or bench_daily.empty:
        zeros = pd.Series(0.0, index=s_weekly.index, dtype=float)
        ones = pd.Series(1.0, index=s_weekly.index, dtype=float)
        return zeros, ones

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


def _compute_daily_mansfield_rs_13rs(s_daily: pd.Series, bench_daily: pd.Series) -> tuple[pd.Series, pd.Series]:
    s_clean = pd.to_numeric(s_daily, errors="coerce").ffill().bfill()
    if bench_daily is None or bench_daily.empty:
        zeros = pd.Series(0.0, index=s_daily.index, dtype=float)
        ones = pd.Series(1.0, index=s_daily.index, dtype=float)
        return zeros, ones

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


def _classify_stage_sequence_13rs(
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


def _build_stage_blocks_13rs(series_close: pd.Series, stages: list[str]) -> list[dict]:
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


def _find_most_recent_breakout_13rs(
    s_series: pd.Series,
    ma_line: pd.Series,
    vol_series: pd.Series,
    mrs_series: pd.Series | None = None,
    vol_lookback: int = 20,
    vol_mult: float = 2.0,
    ref_4w_vol_series: pd.Series | None = None,
) -> dict:
    n = len(s_series)
    ref_4w = ref_4w_vol_series if ref_4w_vol_series is not None else vol_series

    def _calc_4w_ratio(pos_idx: int) -> float:
        if ref_4w is None or ref_4w.empty or pos_idx < 0 or pos_idx >= len(ref_4w):
            return 0.0
        curr_v = float(ref_4w.iloc[pos_idx])
        start_4w = max(0, pos_idx - 4)
        prior_4w = ref_4w.iloc[start_4w:pos_idx]
        avg_4w = float(prior_4w.mean()) if not prior_4w.empty else 0.0
        return (curr_v / avg_4w) if avg_4w > 0 else 0.0

    def _calc_rs_at(pos_idx: int) -> float | None:
        if mrs_series is None or mrs_series.empty or pos_idx < 0 or pos_idx >= len(mrs_series):
            return None
        val = float(mrs_series.iloc[pos_idx])
        return val if np.isfinite(val) else None

    last_ratio_4w = _calc_4w_ratio(n - 1) if n > 0 else 0.0
    last_rs = _calc_rs_at(n - 1) if n > 0 else None

    if n < 2 or vol_series.empty:
        return {
            "has_recent_breakout": False,
            "latest_breakout_date": None,
            "latest_breakout_date_str": None,
            "latest_breakout_price": None,
            "latest_breakout_vol_ratio": float(last_ratio_4w),
            "latest_breakout_rs": last_rs,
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
            brk_4w_ratio = _calc_4w_ratio(pos)
            brk_rs = _calc_rs_at(pos)
            return {
                "has_recent_breakout": True,
                "latest_breakout_date": dt_obj,
                "latest_breakout_date_str": dt_obj.strftime("%Y-%m-%d"),
                "latest_breakout_price": curr_close,
                "latest_breakout_vol_ratio": float(brk_4w_ratio),
                "latest_breakout_rs": brk_rs,
            }

    return {
        "has_recent_breakout": False,
        "latest_breakout_date": None,
        "latest_breakout_date_str": None,
        "latest_breakout_price": None,
        "latest_breakout_vol_ratio": float(last_ratio_4w),
        "latest_breakout_rs": last_rs,
    }


def _prepare_daily_200ma_payload_13rs(
    s_daily_full: pd.Series, v_daily_full: pd.Series, bench_daily_full: pd.Series, bench_label: str
) -> dict | None:
    if s_daily_full is None or len(s_daily_full) < 20:
        return None

    v_aligned_full = pd.to_numeric(v_daily_full, errors="coerce").reindex(s_daily_full.index).fillna(0.0)
    d_vol_ma20_full = v_aligned_full.shift(1).rolling(window=20, min_periods=1).mean().fillna(0.0)
    d_vol_ma4w_full = v_aligned_full.shift(1).rolling(window=20, min_periods=1).mean().replace(0.0, np.nan)
    d_ratio_4w_full = (v_aligned_full / d_vol_ma4w_full).replace([np.inf, -np.inf], np.nan).fillna(0.0)

    min_ma200_periods = min(200, max(20, len(s_daily_full) // 2))
    ma200_full = s_daily_full.rolling(window=200, min_periods=min_ma200_periods).mean()
    mrs_full, rs_1d_full = _compute_daily_mansfield_rs_13rs(s_daily_full, bench_daily_full)
    stage_full = pd.Series(
        _classify_stage_sequence_13rs(s_daily_full, ma200_full, slope_lookback=20, slope_threshold=0.25),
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
    d_ratio_4w = d_ratio_4w_full.loc[mask_2y]
    ma200 = ma200_full.loc[mask_2y]
    mrs = mrs_full.loc[mask_2y]
    rs_1d = rs_1d_full.loc[mask_2y]
    stage_series = stage_full.loc[mask_2y]
    stage_blocks = _build_stage_blocks_13rs(s_daily, stage_series.tolist())

    curr_stage = str(stage_series.iloc[-1]) if not stage_series.empty else STAGE_NA
    stage_color = STAGE_VISUAL_STYLE.get(curr_stage, STAGE_VISUAL_STYLE[STAGE_NA])["line"]
    curr_price = float(s_daily.iloc[-1])
    curr_ma200 = float(ma200.dropna().iloc[-1]) if not ma200.dropna().empty else np.nan
    curr_mrs = float(mrs.iloc[-1]) if not mrs.empty else np.nan
    curr_rs_1d = float(rs_1d.iloc[-1]) if not rs_1d.empty else np.nan
    dist_pct = ((curr_price - curr_ma200) / curr_ma200 * 100.0) if (np.isfinite(curr_ma200) and curr_ma200 > 0) else 0.0

    recent_brk = _find_most_recent_breakout_13rs(
        s_daily,
        ma200,
        d_vol,
        mrs_series=mrs,
        vol_lookback=20,
        vol_mult=2.0,
        ref_4w_vol_series=d_vol,
    )
    has_recent_brk = bool(recent_brk["has_recent_breakout"])
    brk_vol_ratio = float(recent_brk["latest_breakout_vol_ratio"]) if has_recent_brk else float(d_ratio_4w.iloc[-1])
    brk_rs = recent_brk.get("latest_breakout_rs") if has_recent_brk else (curr_mrs if np.isfinite(curr_mrs) else None)

    return {
        "timeframe": "daily",
        "ma_label": "200일 이동평균선",
        "ma_short_label": "200일선",
        "vol_ma_label": "20일 평균 거래량",
        "vol_ratio_label": "거래량(최근4주평균비)",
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
        "is_breakout": has_recent_brk,
        "latest_breakout_date": recent_brk["latest_breakout_date"],
        "latest_breakout_date_str": recent_brk.get("latest_breakout_date_str"),
        "latest_breakout_price": recent_brk["latest_breakout_price"],
        "vol_ratio": brk_vol_ratio,
        "breakout_rs": brk_rs,
        "close": s_daily,
        "vol": d_vol,
        "vol_ma": d_vol_ma20,
        "ma": ma200,
        "rs": mrs,
        "rs_1p": rs_1d,
        "stage_series": stage_series,
        "stage_blocks": stage_blocks,
    }


def _enrich_item_with_13rs_payload(item: dict, ohlcv_df: pd.DataFrame, kospi_daily: pd.Series, kosdaq_daily: pd.Series) -> dict:
    s_daily_full, v_daily_full = _extract_close_and_volume(ohlcv_df)
    if s_daily_full.empty or len(s_daily_full) < 20:
        item.setdefault("weekly_vol", pd.Series(0.0, index=item["weekly_close"].index))
        item.setdefault("weekly_vol_ma4", pd.Series(0.0, index=item["weekly_close"].index))
        item.setdefault("rs_1w", pd.Series(1.0, index=item["weekly_close"].index))
        item.setdefault("is_breakout", False)
        item.setdefault("latest_breakout_date", None)
        item.setdefault("latest_breakout_date_str", None)
        item.setdefault("latest_breakout_price", None)
        item.setdefault("vol_ratio_4w", 0.0)
        item.setdefault("breakout_rs", item.get("curr_mrs"))
        item.setdefault("daily_200ma", None)
        return item

    s_weekly_full = s_daily_full.resample("W-FRI").last().dropna()
    w_vol_full = v_daily_full.resample("W-FRI").sum().reindex(s_weekly_full.index).fillna(0.0)
    w_vol_ma4_full = w_vol_full.shift(1).rolling(window=4, min_periods=1).mean().fillna(0.0)

    use_kosdaq = _is_kosdaq_market(item["market"])
    bench_daily = kosdaq_daily if use_kosdaq else kospi_daily
    bench_label = "KOSDAQ" if use_kosdaq else "KOSPI"

    _, rs_1w_full = _compute_mansfield_rs_13rs(s_weekly_full, bench_daily)

    w_vol = w_vol_full.reindex(item["weekly_close"].index).fillna(0.0)
    w_vol_ma4 = w_vol_ma4_full.reindex(item["weekly_close"].index).fillna(0.0)
    rs_1w = rs_1w_full.reindex(item["weekly_close"].index).fillna(1.0)

    recent_w_brk = _find_most_recent_breakout_13rs(
        item["weekly_close"],
        item["ma30"],
        w_vol,
        mrs_series=item["mrs"],
        vol_lookback=4,
        vol_mult=2.0,
        ref_4w_vol_series=w_vol,
    )
    daily_200ma = _prepare_daily_200ma_payload_13rs(s_daily_full, v_daily_full, bench_daily, bench_label)

    has_w_brk = bool(recent_w_brk["has_recent_breakout"])
    w_4w_ratio = (
        float(recent_w_brk["latest_breakout_vol_ratio"])
        if has_w_brk
        else (float(w_vol.iloc[-1] / w_vol_ma4.iloc[-1]) if len(w_vol) > 0 and float(w_vol_ma4.iloc[-1]) > 0 else 0.0)
    )
    w_brk_rs = recent_w_brk.get("latest_breakout_rs") if has_w_brk else item.get("curr_mrs")

    item["weekly_vol"] = w_vol
    item["weekly_vol_ma4"] = w_vol_ma4
    item["rs_1w"] = rs_1w
    item["is_breakout"] = has_w_brk
    item["latest_breakout_date"] = recent_w_brk["latest_breakout_date"]
    item["latest_breakout_date_str"] = recent_w_brk.get("latest_breakout_date_str")
    item["latest_breakout_price"] = recent_w_brk["latest_breakout_price"]
    item["vol_ratio_4w"] = w_4w_ratio
    item["breakout_rs"] = w_brk_rs
    item["daily_200ma"] = daily_200ma
    return item


def _render_company_header_13rs(item: dict, override_payload: dict | None = None) -> None:
    safe_name = item["name"].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    safe_mkt = item["market"].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    safe_bench = item["benchmark"].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    if override_payload is not None:
        safe_stage = str(override_payload["stage"]).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        stage_color = override_payload["stage_color"]
        show_breakout = bool(override_payload.get("is_breakout", False))
        brk_text = _format_recent_breakout_label(
            override_payload.get("latest_breakout_date_str"),
            override_payload.get("vol_ratio"),
            override_payload.get("breakout_rs"),
            rs_fmt="+.1f",
        )
        tf_badge = (
            '<span style="background-color:#0284c7;color:#ffffff;padding:2px 7px;'
            'border-radius:10px;font-size:11px;font-weight:700;flex-shrink:0;margin-left:6px;">일봉 · 200일선</span>'
        )
    else:
        safe_stage = item["stage"].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        stage_color = STAGE_VISUAL_STYLE.get(item["stage"], STAGE_VISUAL_STYLE[STAGE_NA])["line"]
        show_breakout = bool(item.get("is_breakout", False))
        brk_text = _format_recent_breakout_label(
            item.get("latest_breakout_date_str"),
            item.get("vol_ratio_4w"),
            item.get("breakout_rs"),
            rs_fmt="+.1f",
        )
        tf_badge = (
            '<span style="background-color:#475569;color:#ffffff;padding:2px 7px;'
            'border-radius:10px;font-size:11px;font-weight:700;flex-shrink:0;margin-left:6px;">주봉 · 30주선</span>'
        )

    breakout_badge = (
        f'<span style="background-color:#f59e0b;color:#0f172a;padding:2px 8px;'
        f'border-radius:10px;font-size:11px;font-weight:800;flex-shrink:0;margin-left:8px;">{brk_text}</span>'
        if show_breakout
        else ""
    )

    html = (
        f'<div style="display:flex;justify-content:space-between;align-items:center;'
        f'background-color:#1e293b;border-left:5px solid {stage_color};padding:9px 14px;'
        f'border-radius:8px;margin-bottom:6px;">'
        f'<div style="display:flex;align-items:center;flex-wrap:wrap;gap:4px;">'
        f'<span style="color:#f8fafc;font-weight:700;font-size:14px;">'
        f"[{safe_mkt} · vs {safe_bench}] {safe_name} ({item['code']})</span>"
        f"{tf_badge}{breakout_badge}</div>"
        f'<span style="background-color:{stage_color};color:#ffffff;padding:2px 10px;'
        f'border-radius:12px;font-size:12px;font-weight:700;flex-shrink:0;margin-left:8px;">{safe_stage}</span></div>'
    )
    st.markdown(html, unsafe_allow_html=True)


@st.cache_data(ttl=1800, show_spinner=False)
def _build_plotly_chart_json_13rs(item_chart_dict: dict) -> str:
    is_daily = bool(item_chart_dict.get("is_daily", False))
    dates = pd.to_datetime(item_chart_dict["dates"])
    s_close = pd.Series(item_chart_dict["closes"], index=dates, dtype=float)
    vol_s = pd.Series(item_chart_dict["vols"], index=dates, dtype=float)
    vol_ma_s = pd.Series(item_chart_dict["vol_ma"], index=dates, dtype=float)
    ma_line = pd.Series(item_chart_dict["ma"], index=dates, dtype=float)
    mrs_trend = pd.Series(item_chart_dict["rs"], index=dates, dtype=float)
    rs_1p = pd.Series(item_chart_dict["rs_1p"], index=dates, dtype=float)
    stage_series = pd.Series(item_chart_dict["stages"], index=dates, dtype=str)

    stage_blocks = [
        {
            "stage": b["stage"],
            "start_idx": int(b["start_idx"]),
            "end_idx": int(b["end_idx"]),
            "start_date": pd.Timestamp(b["start_date"]),
            "end_date": pd.Timestamp(b["end_date"]),
        }
        for b in item_chart_dict.get("stage_blocks", [])
    ]

    ordered_blocks = sorted(stage_blocks, key=lambda b: 0 if b["stage"] == STAGE_2 else 1)

    bench_label = str(item_chart_dict.get("benchmark", "KOSPI"))
    is_breakout = bool(item_chart_dict.get("is_breakout", False))
    brk_date_str = str(item_chart_dict.get("latest_breakout_date_str") or "")
    brk_dt_marker = pd.Timestamp(item_chart_dict["latest_breakout_date"]) if item_chart_dict.get("latest_breakout_date") else None
    brk_px_marker = item_chart_dict.get("latest_breakout_price")

    ma_name = "200일 이동평균선" if is_daily else "30주 이동평균선"
    ma_short = "200일선" if is_daily else "30주선"
    vol_ma_name = "20일 평균 거래량" if is_daily else "4주 평균 거래량"
    vol_ratio_lbl = "거래량(최근4주평균비)"
    rs_1p_lbl = "1일 등락률 비율" if is_daily else "1주 등락률 비율"
    min_span = 15 if is_daily else 4
    price_unit_lbl = "일봉 종가" if is_daily else "주봉 종가"
    vol_unit_lbl = "일봉 거래량" if is_daily else "주봉 거래량"
    chart_title_suffix = " · 일봉 (200일선)" if is_daily else " · 주봉 (30주선)"

    curr_px = float(item_chart_dict["curr_price"])
    curr_ma = float(item_chart_dict["curr_ma"]) if pd.notna(item_chart_dict.get("curr_ma", np.nan)) else np.nan
    curr_mrs = float(item_chart_dict["curr_rs"]) if pd.notna(item_chart_dict.get("curr_rs", np.nan)) else np.nan
    dist_pct = float(item_chart_dict["dist_pct"])
    vol_ratio = float(item_chart_dict.get("vol_ratio", 0.0))
    brk_rs_raw = item_chart_dict.get("breakout_rs")
    brk_rs = float(brk_rs_raw) if (brk_rs_raw is not None and np.isfinite(float(brk_rs_raw))) else (curr_mrs if np.isfinite(curr_mrs) else None)

    brk_label_full = _format_recent_breakout_label(brk_date_str, vol_ratio, brk_rs, rs_fmt="+.1f")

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
        brk_x_val = pd.Timestamp(brk_dt_marker).to_pydatetime()
        marker_name = brk_label_full if brk_date_str else "최근 돌파 (Breakout)"
        box_label = f"<b>{brk_label_full}</b>" if brk_date_str else "<b>최근돌파</b>"
        rs_hover_str = f"{brk_rs:+.2f}%" if brk_rs is not None else "-"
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
                    f"최근4주 평균 거래량 대비: {vol_ratio:.2f}배<br>"
                    f"돌파 시점 RS: {rs_hover_str}<extra></extra>"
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
            font=dict(size=10.5, color="#0f172a"),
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
    if is_breakout and brk_date_str:
        brk_summary_part = f" | {brk_label_full}"
    else:
        brk_summary_part = f" | 최근 {ma_short} 돌파 이력: 없음"

    footer_summary = (
        f"시장: {item_chart_dict['market']} (기준: {bench_label}) | 현재가: {curr_px:,.0f}원 | "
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
        font=dict(size=10.0, color="#94a3b8"),
    )

    fig.update_layout(
        title=dict(
            text=f"<b>{item_chart_dict['name']}</b> ({item_chart_dict['code']}){chart_title_suffix}",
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
    return pio.to_json(fig)


def _find_korean_font_path_13rs() -> str | None:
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


def _fit_text_fontsize_to_axis_width(
    fig: plt.Figure,
    ax: plt.Axes,
    text_str: str,
    kr_prop: fm.FontProperties | None,
    max_fontsize: float = 6.2,
    min_fontsize: float = 2.8,
    width_ratio: float = 0.88,
) -> float:
    if not text_str:
        return max_fontsize
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    ax_bbox = ax.get_window_extent(renderer=renderer)
    target_px = max(12.0, float(ax_bbox.width) * width_ratio)

    chosen = min_fontsize
    steps = 40
    for step_i in range(steps):
        cand = max_fontsize - (max_fontsize - min_fontsize) * (step_i / max(1, steps - 1))
        probe = fig.text(0.02, 0.02, text_str, fontsize=cand, fontproperties=kr_prop)
        fig.canvas.draw()
        t_bbox = probe.get_window_extent(renderer=renderer)
        probe.remove()
        if float(t_bbox.width) <= target_px:
            chosen = cand
            break
    return chosen


def _shrink_artist_to_axis_width(
    fig: plt.Figure,
    ax: plt.Axes,
    artist_obj,
    initial_fontsize: float,
    min_fontsize: float = 2.6,
    width_ratio: float = 0.90,
) -> None:
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    ax_bbox = ax.get_window_extent(renderer=renderer)
    max_px = max(12.0, float(ax_bbox.width) * width_ratio)

    fs = float(initial_fontsize)
    artist_obj.set_fontsize(fs)
    fig.canvas.draw()
    guard = 0
    while fs > min_fontsize and guard < 40:
        guard += 1
        t_bbox = artist_obj.get_window_extent(renderer=renderer)
        if float(t_bbox.width) <= max_px:
            break
        fs = max(min_fontsize, round(fs - 0.25, 2))
        artist_obj.set_fontsize(fs)
        fig.canvas.draw()


def _inject_pdf_uri_annotations(
    pdf_bytes: bytes,
    page_links: dict[int, list[tuple[float, float, float, float, str]]],
) -> bytes:
    """
    matplotlib PdfPages가 한글 폰트(Path 렌더링)로 인해 누락한 url 링크를
    생성된 PDF 바이트의 각 페이지 /Annots 에 표준 PDF URI Link Annotation으로 직접 삽입합니다.
    page_links: {0-based page_idx: [(x0_pt, y0_pt, x1_pt, y1_pt, uri), ...]}
    """
    if not page_links or not any(page_links.values()):
        return pdf_bytes

    try:
        from pypdf import PdfReader, PdfWriter
        from pypdf.annotations import Link

        reader = PdfReader(BytesIO(pdf_bytes))
        writer = PdfWriter()
        for p_idx, page in enumerate(reader.pages):
            writer.add_page(page)
            for x0, y0, x1, y1, uri in page_links.get(p_idx, []):
                link_annot = Link(rect=(x0, y0, x1, y1), url=uri)
                writer.add_annotation(page_number=p_idx, annotation=link_annot)

        out_buf = BytesIO()
        writer.write(out_buf)
        out_buf.seek(0)
        return out_buf.getvalue()
    except Exception:
        try:
            raw = bytearray(pdf_bytes)
            startxref_match = re.search(rb"startxref\s+(\d+)\s+%%EOF", raw)
            if not startxref_match:
                return pdf_bytes

            prev_xref_offset = int(startxref_match.group(1))
            trailer_match = re.search(rb"trailer\s*<<(.*?)>>", raw[prev_xref_offset:], re.S)
            if not trailer_match:
                return pdf_bytes

            trailer_dict = trailer_match.group(1)
            size_match = re.search(rb"/Size\s+(\d+)", trailer_dict)
            root_match = re.search(rb"/Root\s+(\d+\s+\d+\s+R)", trailer_dict)
            if not size_match or not root_match:
                return pdf_bytes

            next_obj_num = int(size_match.group(1))
            root_ref = root_match.group(1)

            page_objs: list[tuple[int, int, int, int, bytes]] = []
            for m in re.finditer(rb"(\d+)\s+(\d+)\s+obj\b(.*?)endobj", raw, re.S):
                obj_num = int(m.group(1))
                gen_num = int(m.group(2))
                body = m.group(3)
                if re.search(rb"/Type\s*/Page\b(?!s)", body):
                    page_objs.append((obj_num, gen_num, m.start(), m.end(), body))

            if not page_objs:
                return pdf_bytes

            new_objects: list[tuple[int, bytes]] = []
            updated_pages: list[tuple[int, int, bytes]] = []

            for p_idx, (p_num, p_gen, _, _, p_body) in enumerate(page_objs):
                links = page_links.get(p_idx, [])
                if not links:
                    continue

                annot_refs: list[bytes] = []
                for x0, y0, x1, y1, uri in links:
                    annot_num = next_obj_num
                    next_obj_num += 1
                    safe_uri = uri.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
                    annot_body = (
                        f"<< /Type /Annot /Subtype /Link "
                        f"/Rect [{x0:.2f} {y0:.2f} {x1:.2f} {y1:.2f}] "
                        f"/Border [0 0 0] "
                        f"/A << /Type /Action /S /URI /URI ({safe_uri}) >> >>"
                    ).encode("ascii")
                    new_objects.append((annot_num, annot_body))
                    annot_refs.append(f"{annot_num} 0 R".encode("ascii"))

                refs_joined = b" ".join(annot_refs)
                if b"/Annots" in p_body:
                    new_p_body = re.sub(
                        rb"/Annots\s*\[(.*?)\]",
                        lambda am: b"/Annots [" + am.group(1) + b" " + refs_joined + b"]",
                        p_body,
                        count=1,
                        flags=re.S,
                    )
                else:
                    last_gt = p_body.rfind(b">>")
                    if last_gt != -1:
                        new_p_body = p_body[:last_gt] + b" /Annots [" + refs_joined + b"] " + p_body[last_gt:]
                    else:
                        new_p_body = p_body
                updated_pages.append((p_num, p_gen, new_p_body))

            if not new_objects:
                return pdf_bytes

            append_buf = bytearray()
            xref_entries: list[tuple[int, int]] = []

            for p_num, p_gen, new_p_body in updated_pages:
                offset = len(raw) + len(append_buf)
                xref_entries.append((p_num, offset))
                append_buf.extend(f"{p_num} {p_gen} obj".encode("ascii") + new_p_body + b"endobj\n")

            for obj_num, obj_body in new_objects:
                offset = len(raw) + len(append_buf)
                xref_entries.append((obj_num, offset))
                append_buf.extend(f"{obj_num} 0 obj\n".encode("ascii") + obj_body + b"\nendobj\n")

            xref_entries.sort(key=lambda t: t[0])
            new_xref_offset = len(raw) + len(append_buf)

            append_buf.extend(b"xref\n")
            for obj_num, offset in xref_entries:
                append_buf.extend(f"{obj_num} 1\n{offset:010d} 00000 n \n".encode("ascii"))

            append_buf.extend(
                b"trailer\n<< /Size "
                + str(next_obj_num).encode("ascii")
                + b" /Root "
                + root_ref
                + b" /Prev "
                + str(prev_xref_offset).encode("ascii")
                + b" >>\nstartxref\n"
                + str(new_xref_offset).encode("ascii")
                + b"\n%%EOF\n"
            )
            return bytes(raw + append_buf)
        except Exception:
            return pdf_bytes


@st.cache_data(ttl=1800, show_spinner=False)
def _generate_pdf_bytes_13rs(items_serializable: list[dict], run_date_str: str, report_title: str) -> bytes:
    font_path = _find_korean_font_path_13rs()
    kr_prop = fm.FontProperties(fname=font_path) if font_path else None
    if font_path:
        try:
            fm.fontManager.addfont(font_path)
            plt.rcParams["font.family"] = fm.FontProperties(fname=font_path).get_name()
        except Exception:
            pass

    plt.rcParams["axes.unicode_minus"] = False
    buf = BytesIO()
    page_links_map: dict[int, list[tuple[float, float, float, float, str]]] = {}

    with PdfPages(buf) as pdf:
        per_page = 2
        total_pages = max(1, (len(items_serializable) + per_page - 1) // per_page)

        for page_idx in range(total_pages):
            batch = items_serializable[page_idx * per_page : (page_idx + 1) * per_page]
            fig = plt.figure(figsize=(11.69, 7.1))
            fig.patch.set_facecolor("#ffffff")
            outer_gs = fig.add_gridspec(1, 2, wspace=0.22, left=0.06, right=0.98, top=0.82, bottom=0.11)
            page_links_map[page_idx] = []

            title_text = f"{report_title}  |  기준일: {run_date_str}  ({page_idx + 1}/{total_pages})"
            if kr_prop:
                fig.suptitle(title_text, fontsize=11, fontweight="bold", y=0.965, fontproperties=kr_prop)
            else:
                fig.suptitle(title_text, fontsize=11, fontweight="bold", y=0.965)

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
                tf_kr = str(item.get("timeframe_kr", "주봉"))
                bench_label = str(item.get("benchmark", "KOSPI"))
                ma_short = str(item.get("ma_short_label", "30주선"))
                dates = pd.to_datetime(item["dates"])
                closes = np.array(item["closes"], dtype=float)
                vols = np.array(item.get("vols", [0.0] * len(dates)), dtype=float)
                vol_ma = np.array(item.get("vol_ma", [0.0] * len(dates)), dtype=float)
                ma_vals = np.array(item["ma"], dtype=float)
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

                ax_top.plot(dates, ma_vals, color="#ea580c", linewidth=1.4, linestyle="--", label=ma_short)

                brk_rs_raw = item.get("breakout_rs")
                brk_rs_val = float(brk_rs_raw) if (brk_rs_raw is not None and np.isfinite(float(brk_rs_raw))) else (
                    float(item["curr_rs"]) if pd.notna(item.get("curr_rs", np.nan)) else None
                )
                brk_ratio_val = float(item.get("vol_ratio", 0.0))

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

                    brk_badge_txt = _format_recent_breakout_label(brk_d_str, brk_ratio_val, brk_rs_val, rs_fmt="+.1f")
                    ax_top.scatter([brk_dt], [float(brk_px)], marker="^", color="#f59e0b", edgecolor="#111827", s=44, zorder=5)
                    for ax_sub in (ax_top, ax_vol, ax_bot):
                        ax_sub.axvline(brk_dt, color="#d97706", linewidth=0.9, linestyle=":", alpha=0.75)
                    brk_box = ax_top.text(
                        0.03,
                        0.84,
                        brk_badge_txt,
                        transform=ax_top.transAxes,
                        fontsize=5.8,
                        fontweight="bold",
                        color="#111827",
                        bbox=dict(boxstyle="round,pad=0.18", facecolor="#fbbf24", edgecolor="#b45309", lw=0.8),
                    )
                    if kr_prop and brk_box:
                        brk_box.set_fontproperties(kr_prop)
                    if brk_box:
                        _shrink_artist_to_axis_width(fig, ax_top, brk_box, initial_fontsize=5.8, min_fontsize=3.2, width_ratio=0.72)

                mrs_str = f"{item['curr_rs']:+.2f}%" if pd.notna(item.get("curr_rs", np.nan)) else "-"
                short_name = str(item["name"])[:14]
                sub_title = (
                    f"{short_name}({item['code']}) [{item['stage'][:4]}] "
                    f"{item['curr_price']:,.0f}원 | {ma_short} {item['dist_pct']:+.1f}% | RS {mrs_str}"
                )

                fnguide_url = _build_fnguide_url(item["code"])
                google_url = _build_google_news_url(item["name"])
                fn_label = f"FnGuide ({item['code']})"
                gg_label = f"구글검색 ({short_name})"

                fn_obj = ax_top.text(
                    0.0,
                    1.15,
                    fn_label,
                    transform=ax_top.transAxes,
                    fontsize=6.8,
                    fontweight="bold",
                    color="#0284c7",
                    va="bottom",
                    ha="left",
                )
                if kr_prop and fn_obj:
                    fn_obj.set_fontproperties(kr_prop)

                fig.canvas.draw()
                renderer = fig.canvas.get_renderer()
                gg_x_axes = 0.28
                if fn_obj:
                    fn_bbox_disp = fn_obj.get_window_extent(renderer=renderer)
                    fn_bbox_axes = fn_bbox_disp.transformed(ax_top.transAxes.inverted())
                    gg_x_axes = float(fn_bbox_axes.x1) + 0.03

                gg_obj = ax_top.text(
                    gg_x_axes,
                    1.15,
                    gg_label,
                    transform=ax_top.transAxes,
                    fontsize=6.8,
                    fontweight="bold",
                    color="#b45309",
                    va="bottom",
                    ha="left",
                )
                if kr_prop and gg_obj:
                    gg_obj.set_fontproperties(kr_prop)

                fig.canvas.draw()
                renderer = fig.canvas.get_renderer()
                dpi = float(fig.dpi)
                for txt_artist, target_url in [(fn_obj, fnguide_url), (gg_obj, google_url)]:
                    if txt_artist is not None and target_url:
                        bbox_px = txt_artist.get_window_extent(renderer=renderer)
                        x0_pt = float(bbox_px.x0) * 72.0 / dpi - 2.0
                        y0_pt = float(bbox_px.y0) * 72.0 / dpi - 2.0
                        x1_pt = float(bbox_px.x1) * 72.0 / dpi + 2.0
                        y1_pt = float(bbox_px.y1) * 72.0 / dpi + 2.0
                        page_links_map[page_idx].append((x0_pt, y0_pt, x1_pt, y1_pt, target_url))

                if kr_prop:
                    title_obj = ax_top.set_title(sub_title, fontsize=7.4, fontweight="bold", pad=5, loc="left", fontproperties=kr_prop)
                else:
                    title_obj = ax_top.set_title(sub_title, fontsize=7.4, fontweight="bold", pad=5, loc="left")
                if title_obj:
                    _shrink_artist_to_axis_width(fig, ax_top, title_obj, initial_fontsize=7.4, min_fontsize=4.5, width_ratio=0.92)

                ax_top.tick_params(axis="x", labelbottom=False)
                ax_top.tick_params(axis="y", labelsize=7)
                ax_top.grid(True, linestyle="--", alpha=0.3)

                leg = ax_top.legend(loc="upper right", fontsize=6.2, frameon=True)
                if kr_prop and leg:
                    for txt in leg.get_texts():
                        txt.set_fontproperties(kr_prop)

                prev_c = np.roll(closes, 1)
                prev_c[0] = closes[0] if len(closes) > 0 else 0.0
                bar_colors = ["#22c55e" if c >= p else "#ef4444" for c, p in zip(closes, prev_c)]
                bar_w = 1.2 if tf_kr == "일봉" else 4.2
                ax_vol.bar(dates, vols, width=bar_w, color=bar_colors, alpha=0.68)
                ax_vol.plot(dates, vol_ma, color="#0284c7", linewidth=1.0, linestyle=":")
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

                ma_str = f"{item['curr_ma']:,.0f}" if pd.notna(item.get("curr_ma", np.nan)) else "-"
                sec_lbl = str(item.get("sector") or "").strip()
                sec_prefix = f"{sec_lbl} | " if sec_lbl else ""
                if item.get("is_breakout") and item.get("latest_breakout_date_str"):
                    brk_foot = " | " + _format_recent_breakout_label(
                        item.get("latest_breakout_date_str"),
                        brk_ratio_val,
                        brk_rs_val,
                        rs_fmt="+.1f",
                    )
                else:
                    brk_foot = ""

                foot_txt = (
                    f"{sec_prefix}{item['market']}({tf_kr} · vs {bench_label}) | {ma_short} {ma_str}원 | "
                    f"거래량 {brk_ratio_val:.1f}배{brk_foot}"
                )
                fitted_fs = _fit_text_fontsize_to_axis_width(
                    fig=fig,
                    ax=ax_bot,
                    text_str=foot_txt,
                    kr_prop=kr_prop,
                    max_fontsize=6.2,
                    min_fontsize=2.6,
                    width_ratio=0.88,
                )
                foot_obj = ax_bot.text(0.0, -0.46, foot_txt, transform=ax_bot.transAxes, fontsize=fitted_fs, color="#475569")
                if kr_prop and foot_obj:
                    foot_obj.set_fontproperties(kr_prop)
                if foot_obj:
                    _shrink_artist_to_axis_width(
                        fig=fig,
                        ax=ax_bot,
                        artist_obj=foot_obj,
                        initial_fontsize=fitted_fs,
                        min_fontsize=2.4,
                        width_ratio=0.90,
                    )

            pdf.savefig(fig, dpi=150)
            plt.close(fig)

    buf.seek(0)
    raw_pdf_bytes = buf.getvalue()
    return _inject_pdf_uri_annotations(raw_pdf_bytes, page_links_map)


def _serialize_items_for_pdf(stock_items: list[dict], timeframe: str = "일봉") -> list[dict]:
    serialized: list[dict] = []
    for it in stock_items:
        d_payload = it.get("daily_200ma")
        if timeframe == "일봉" and isinstance(d_payload, dict) and len(d_payload.get("close", [])) >= 20:
            s_c: pd.Series = d_payload["close"]
            v_s: pd.Series = pd.to_numeric(d_payload["vol"], errors="coerce").reindex(s_c.index).fillna(0.0)
            v_ma_s: pd.Series = pd.to_numeric(d_payload["vol_ma"], errors="coerce").reindex(s_c.index).fillna(0.0)
            blocks_ser = [
                {
                    "stage": b["stage"],
                    "start_idx": int(b["start_idx"]),
                    "end_idx": int(b["end_idx"]),
                    "start_date": pd.Timestamp(b["start_date"]).strftime("%Y-%m-%d"),
                    "end_date": pd.Timestamp(b["end_date"]).strftime("%Y-%m-%d"),
                }
                for b in d_payload.get("stage_blocks", [])
            ]
            brk_dt = d_payload.get("latest_breakout_date")
            serialized.append({
                "is_daily": True,
                "timeframe_kr": "일봉",
                "ma_short_label": "200일선",
                "code": it["code"],
                "name": it["name"],
                "sector": it.get("sector", ""),
                "market": it["market"],
                "benchmark": d_payload.get("benchmark", it["benchmark"]),
                "stage": d_payload.get("stage", it["stage"]),
                "stage_color": d_payload.get("stage_color", STAGE_VISUAL_STYLE[STAGE_NA]["line"]),
                "stage_order": STAGE_SORT_ORDER.get(d_payload.get("stage", it["stage"]), 99),
                "curr_price": d_payload.get("curr_price", it["curr_price"]),
                "curr_ma": d_payload.get("curr_ma", it["curr_ma30"]),
                "curr_rs": d_payload.get("curr_rs", it["curr_mrs"]),
                "dist_pct": d_payload.get("dist_pct", it["dist_ma30_pct"]),
                "is_breakout": d_payload.get("is_breakout", False),
                "latest_breakout_date": pd.Timestamp(brk_dt).strftime("%Y-%m-%d") if brk_dt is not None else None,
                "latest_breakout_date_str": d_payload.get("latest_breakout_date_str"),
                "latest_breakout_price": d_payload.get("latest_breakout_price"),
                "vol_ratio": float(d_payload.get("vol_ratio", 0.0)),
                "breakout_rs": d_payload.get("breakout_rs", d_payload.get("curr_rs", it["curr_mrs"])),
                "dates": [d.strftime("%Y-%m-%d") for d in s_c.index],
                "closes": s_c.tolist(),
                "vols": v_s.tolist(),
                "vol_ma": [float(v) if pd.notna(v) else 0.0 for v in v_ma_s.tolist()],
                "ma": d_payload["ma"].tolist(),
                "stages": d_payload["stage_series"].tolist(),
                "stage_blocks": blocks_ser,
                "rs": [float(v) if pd.notna(v) else 0.0 for v in d_payload["rs"].tolist()],
                "rs_1p": [float(v) if pd.notna(v) else 1.0 for v in d_payload.get("rs_1p", pd.Series(1.0, index=s_c.index)).tolist()],
            })
        else:
            s_w: pd.Series = it["weekly_close"]
            w_v: pd.Series = pd.to_numeric(it.get("weekly_vol", pd.Series(0.0, index=s_w.index)), errors="coerce").reindex(s_w.index).fillna(0.0)
            w_ma4: pd.Series = pd.to_numeric(it.get("weekly_vol_ma4", pd.Series(0.0, index=s_w.index)), errors="coerce").reindex(s_w.index).fillna(0.0)
            blocks_ser = [
                {
                    "stage": b["stage"],
                    "start_idx": int(b["start_idx"]),
                    "end_idx": int(b["end_idx"]),
                    "start_date": pd.Timestamp(b["start_date"]).strftime("%Y-%m-%d"),
                    "end_date": pd.Timestamp(b["end_date"]).strftime("%Y-%m-%d"),
                }
                for b in it.get("stage_blocks", [])
            ]
            brk_dt = it.get("latest_breakout_date")
            serialized.append({
                "is_daily": False,
                "timeframe_kr": "주봉",
                "ma_short_label": "30주선",
                "code": it["code"],
                "name": it["name"],
                "sector": it.get("sector", ""),
                "market": it["market"],
                "benchmark": it["benchmark"],
                "stage": it["stage"],
                "stage_color": STAGE_VISUAL_STYLE.get(it["stage"], STAGE_VISUAL_STYLE[STAGE_NA])["line"],
                "stage_order": it["stage_order"],
                "curr_price": it["curr_price"],
                "curr_ma": it["curr_ma30"],
                "curr_rs": it["curr_mrs"],
                "dist_pct": it["dist_ma30_pct"],
                "is_breakout": it.get("is_breakout", False),
                "latest_breakout_date": pd.Timestamp(brk_dt).strftime("%Y-%m-%d") if brk_dt is not None else None,
                "latest_breakout_date_str": it.get("latest_breakout_date_str"),
                "latest_breakout_price": it.get("latest_breakout_price"),
                "vol_ratio": float(it.get("vol_ratio_4w", 0.0)),
                "breakout_rs": it.get("breakout_rs", it["curr_mrs"]),
                "dates": [d.strftime("%Y-%m-%d") for d in s_w.index],
                "closes": s_w.tolist(),
                "vols": w_v.tolist(),
                "vol_ma": [float(v) if pd.notna(v) else 0.0 for v in w_ma4.tolist()],
                "ma": it["ma30"].tolist(),
                "stages": it["stage_series"].tolist(),
                "stage_blocks": blocks_ser,
                "rs": [float(v) if pd.notna(v) else 0.0 for v in it["mrs"].tolist()],
                "rs_1p": [float(v) if pd.notna(v) else 1.0 for v in it.get("rs_1w", pd.Series(1.0, index=s_w.index)).tolist()],
            })
    return serialized


def _sync_editor_checks(df: pd.DataFrame, state_key: str, editor_key: str) -> list[bool]:
    n_rows = len(df)
    if state_key not in st.session_state or len(st.session_state[state_key]) != n_rows:
        st.session_state[state_key] = [False] * n_rows

    checks = list(st.session_state[state_key])
    ed_state = st.session_state.get(editor_key)
    if isinstance(ed_state, dict):
        edited_rows = ed_state.get("edited_rows", {})
        if isinstance(edited_rows, dict):
            for r_idx_raw, changes in edited_rows.items():
                try:
                    r_idx = int(r_idx_raw)
                except (ValueError, TypeError):
                    continue
                if 0 <= r_idx < n_rows and isinstance(changes, dict) and "선택" in changes:
                    checks[r_idx] = bool(changes["선택"])
    st.session_state[state_key] = checks
    return checks


@st.fragment
def _render_stable_checkbox_table_fragment(
    df: pd.DataFrame,
    disabled_cols: list[str],
    state_key: str,
    editor_key: str,
    bulk_version_key: str,
    info_label: str = "체크된 항목",
    column_config: dict | None = None,
) -> None:
    if df.empty:
        st.session_state[state_key] = []
        return

    n_rows = len(df)
    if bulk_version_key not in st.session_state:
        st.session_state[bulk_version_key] = 0
    if state_key not in st.session_state or len(st.session_state[state_key]) != n_rows:
        st.session_state[state_key] = [False] * n_rows

    col_b1, col_b2, col_cnt = st.columns([1.6, 1.6, 6.8])
    with col_b1:
        all_on = st.button("✅ 전체 선택", key=f"{state_key}_all_on", use_container_width=True)
    with col_b2:
        all_off = st.button("⬜ 전체 해제", key=f"{state_key}_all_off", use_container_width=True)

    if all_on:
        st.session_state[state_key] = [True] * n_rows
        st.session_state[bulk_version_key] += 1
        st.rerun(scope="fragment")
    elif all_off:
        st.session_state[state_key] = [False] * n_rows
        st.session_state[bulk_version_key] += 1
        st.rerun(scope="fragment")

    active_editor_key = f"{editor_key}_v{st.session_state[bulk_version_key]}"

    init_df = df.copy()
    init_df["선택"] = list(st.session_state[state_key])

    merged_col_config = {
        "선택": st.column_config.CheckboxColumn("선택", default=False, width="small"),
    }
    if column_config:
        merged_col_config.update(column_config)

    st.data_editor(
        init_df,
        use_container_width=True,
        hide_index=True,
        disabled=disabled_cols,
        column_config=merged_col_config,
        key=active_editor_key,
    )

    updated_checks = _sync_editor_checks(df, state_key, active_editor_key)
    checked_cnt = sum(1 for v in updated_checks if v)
    with col_cnt:
        st.caption(f"현재 {info_label}: **{checked_cnt:,}개** / {n_rows:,}개")


def _get_checked_row_indices(n_rows: int, state_key: str, editor_key: str, bulk_version_key: str) -> list[int]:
    if n_rows <= 0:
        return []
    ver = st.session_state.get(bulk_version_key, 0)
    active_editor_key = f"{editor_key}_v{ver}"
    if state_key not in st.session_state or len(st.session_state[state_key]) != n_rows:
        st.session_state[state_key] = [False] * n_rows
    checks = list(st.session_state[state_key])
    ed_state = st.session_state.get(active_editor_key)
    if isinstance(ed_state, dict):
        edited_rows = ed_state.get("edited_rows", {})
        if isinstance(edited_rows, dict):
            for r_idx_raw, changes in edited_rows.items():
                try:
                    r_idx = int(r_idx_raw)
                except (ValueError, TypeError):
                    continue
                if 0 <= r_idx < n_rows and isinstance(changes, dict) and "선택" in changes:
                    checks[r_idx] = bool(changes["선택"])
    st.session_state[state_key] = checks
    return [i for i, v in enumerate(checks) if v]


@st.cache_data(ttl=1800, show_spinner=False)
def _build_cached_chart_bundle(
    bundle_sig: str,
    timeframe: str,
    pdf_report_title: str,
    run_date_str: str,
    serializable_items: list[dict],
) -> tuple[bytes, list[str]]:
    pdf_bytes = _generate_pdf_bytes_13rs(serializable_items, run_date_str, f"{pdf_report_title} ({timeframe})")
    chart_jsons = [_build_plotly_chart_json_13rs(it) for it in serializable_items]
    return pdf_bytes, chart_jsons


def _render_chart_top_legend_with_fnguide(code: str, name: str) -> None:
    url = _build_fnguide_url(code)
    s2_color = STAGE_VISUAL_STYLE[STAGE_2]["line"]
    html = (
        '<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;'
        'background-color:#111827;border:1px solid #1e293b;border-radius:6px;'
        'padding:4px 10px;margin-bottom:4px;font-size:11.5px;">'
        f'<a href="{url}" target="_blank" rel="noopener noreferrer" '
        f'title="{name} ({code}) FnGuide 기업정보 열기" '
        'style="color:#38bdf8;font-weight:700;text-decoration:none;">'
        f'🔗 FnGuide ({code})</a>'
        '<span style="color:#475569;">|</span>'
        '<span style="display:inline-flex;align-items:center;gap:5px;color:#e2e8f0;font-weight:600;">'
        f'<span style="display:inline-block;width:14px;height:3px;background-color:{s2_color};border-radius:2px;"></span>'
        f'{STAGE_2}</span>'
        '</div>'
    )
    st.markdown(html, unsafe_allow_html=True)


def _render_13rs_stocks_and_pdf(
    stock_items: list[dict],
    section_title: str,
    pdf_base_name: str,
    pdf_report_title: str,
    run_date_str: str,
    file_date_str: str,
    key_prefix: str,
    bundle_id: str = "",
) -> None:
    st.markdown("---")
    st.markdown(f"### {section_title} ({len(stock_items):,}개 종목)")
    if not stock_items:
        st.info("체크박스로 선택된 항목이 없습니다. 위에서 체크박스를 선택한 뒤 생성 버튼을 눌러주세요.")
        return

    col_tf_sel, _ = st.columns([3.5, 6.5])
    with col_tf_sel:
        timeframe = st.radio(
            "차트 및 PDF 기준 선택",
            options=["일봉", "주봉"],
            index=0,
            horizontal=True,
            key=f"{key_prefix}_timeframe_radio",
        )

    pdf_filename = _build_timeframe_pdf_filename(pdf_base_name, timeframe, file_date_str)
    codes_key = "_".join(str(x.get("code", "")) for x in stock_items)
    bundle_sig = hashlib.md5(f"{key_prefix}|{bundle_id}|{timeframe}|{codes_key}|{run_date_str}".encode("utf-8")).hexdigest()

    cache_store_key = f"{key_prefix}_rendered_cache"
    cached_render = st.session_state.get(cache_store_key)

    serializable = _serialize_items_for_pdf(stock_items, timeframe=timeframe)
    if isinstance(cached_render, dict) and cached_render.get("sig") == bundle_sig:
        pdf_bytes = cached_render["pdf_bytes"]
        chart_jsons = cached_render["chart_jsons"]
    else:
        total_items = len(stock_items)
        status_box = st.status(f"{timeframe} 차트 및 PDF 리포트 생성 중... (0/{total_items})", expanded=True)
        with status_box:
            prog_bar = st.progress(0.0, text=f"{timeframe} PDF 및 차트 데이터 생성 중...")
            pdf_bytes, chart_jsons = _build_cached_chart_bundle(
                bundle_sig=bundle_sig,
                timeframe=timeframe,
                pdf_report_title=pdf_report_title,
                run_date_str=run_date_str,
                serializable_items=serializable,
            )
            prog_bar.progress(1.0, text=f"{timeframe} 차트 및 PDF 생성 완료 ({total_items:,}개)")
        status_box.update(label=f"{timeframe} 차트 및 PDF 리포트 준비 완료 ({total_items:,}개 종목)", state="complete", expanded=False)
        st.session_state[cache_store_key] = {
            "sig": bundle_sig,
            "pdf_bytes": pdf_bytes,
            "chart_jsons": chart_jsons,
        }

    _, col_dl = st.columns([6.5, 3.5])
    with col_dl:
        st.download_button(
            label=f"📥 PDF 다운로드 ({pdf_filename})",
            data=pdf_bytes,
            file_name=pdf_filename,
            mime="application/pdf",
            use_container_width=True,
            key=f"{key_prefix}_{timeframe}_{bundle_sig[:8]}_pdf_btn",
        )

    total_items = len(stock_items)
    for i in range(0, total_items, 2):
        cols = st.columns(2)
        for col_idx in range(2):
            idx = i + col_idx
            if idx >= total_items:
                break
            item = stock_items[idx]
            ser_item = serializable[idx]
            fig_json = chart_jsons[idx]

            with cols[col_idx]:
                if timeframe == "일봉":
                    d_payload = item.get("daily_200ma")
                    if d_payload is not None and len(d_payload.get("close", [])) >= 20:
                        _render_company_header_13rs(item, override_payload=d_payload)
                    else:
                        st.warning(f"{item['name']} ({item['code']}) 일봉 데이터가 부족해 주봉 차트로 표시합니다.")
                        _render_company_header_13rs(item, override_payload=None)
                else:
                    _render_company_header_13rs(item, override_payload=None)

                _render_chart_top_legend_with_fnguide(ser_item["code"], ser_item["name"])

                fig_obj = pio.from_json(fig_json)
                st.plotly_chart(
                    fig_obj,
                    use_container_width=True,
                    key=f"{key_prefix}_{timeframe}_{ser_item['code']}_{idx}_{bundle_sig[:6]}",
                )


def _classify_stage_sequence(weekly_close: pd.Series, ma30: pd.Series) -> list[str]:
    return _classify_stage_sequence_13rs(weekly_close, ma30, slope_lookback=4, slope_threshold=0.15)


def _build_stage_blocks(weekly_close: pd.Series, stages: list[str]) -> list[dict]:
    return _build_stage_blocks_13rs(weekly_close, stages)


def _compute_mansfield_rs(s_weekly: pd.Series, bench_daily: pd.Series) -> pd.Series:
    mrs, _ = _compute_mansfield_rs_13rs(s_weekly, bench_daily)
    return mrs


def _analyze_single_stock(
    code: str,
    name: str,
    market: str,
    sector: str,
    ohlcv_df: pd.DataFrame,
    kospi_daily: pd.Series,
    kosdaq_daily: pd.Series,
) -> dict | None:
    s_daily, _ = _extract_close_and_volume(ohlcv_df)
    if s_daily.empty or len(s_daily) < 20:
        return None

    s_weekly_full = s_daily.resample("W-FRI").last().dropna()
    if len(s_weekly_full) < 8:
        return None

    use_kosdaq = _is_kosdaq_market(market)
    bench_daily = kosdaq_daily if use_kosdaq else kospi_daily
    bench_label = "KOSDAQ" if use_kosdaq else "KOSPI"

    ma30_full = s_weekly_full.rolling(window=30, min_periods=10).mean()
    mrs_full = _compute_mansfield_rs(s_weekly_full, bench_daily)
    stage_full = pd.Series(_classify_stage_sequence(s_weekly_full, ma30_full), index=s_weekly_full.index, dtype=str)
    weekly_ret = s_weekly_full.pct_change().replace([np.inf, -np.inf], np.nan).fillna(0.0)

    chart_cutoff = s_weekly_full.index.max() - pd.DateOffset(years=2)
    mask_2y = s_weekly_full.index >= chart_cutoff
    if mask_2y.sum() < 8:
        mask_2y = pd.Series(True, index=s_weekly_full.index)

    s_weekly = s_weekly_full.loc[mask_2y]
    ma30 = ma30_full.loc[mask_2y]
    mrs = mrs_full.loc[mask_2y]
    stage_series = stage_full.loc[mask_2y]
    stage_blocks = _build_stage_blocks(s_weekly, stage_series.tolist())

    curr_stage = str(stage_series.iloc[-1])
    prev_stage = str(stage_series.iloc[-2]) if len(stage_series) >= 2 else curr_stage

    weeks_in_stage = 1
    for st_val in reversed(stage_series.tolist()[:-1]):
        if st_val == curr_stage:
            weeks_in_stage += 1
        else:
            break

    curr_price = float(s_weekly.iloc[-1])
    prev_price = float(s_weekly.iloc[-2]) if len(s_weekly) >= 2 else curr_price
    ret_1w_pct = ((curr_price - prev_price) / prev_price * 100.0) if prev_price > 0 else 0.0

    curr_ma30 = float(ma30.dropna().iloc[-1]) if not ma30.dropna().empty else np.nan
    dist_ma30_pct = ((curr_price - curr_ma30) / curr_ma30 * 100.0) if (np.isfinite(curr_ma30) and curr_ma30 > 0) else 0.0

    curr_mrs = float(mrs.iloc[-1]) if not mrs.empty else 0.0
    mrs_4w_ago = float(mrs.iloc[-5]) if len(mrs) >= 5 else curr_mrs
    mrs_4w_delta = curr_mrs - mrs_4w_ago

    prior_20w = s_weekly.iloc[-21:-1] if len(s_weekly) > 20 else s_weekly.iloc[:-1]
    high_20w = float(prior_20w.max()) if not prior_20w.empty else curr_price
    dist_high_20w_pct = ((curr_price - high_20w) / high_20w * 100.0) if high_20w > 0 else 0.0

    is_early_stage2 = (curr_stage == STAGE_2) and (prev_stage != STAGE_2 or weeks_in_stage <= 6)
    is_breakout_near = (curr_stage == STAGE_2) and (curr_price >= high_20w * 0.98)
    is_pullback_ready = (curr_stage == STAGE_2) and (0.0 <= dist_ma30_pct <= 7.0) and (ret_1w_pct > 0)

    if curr_stage == STAGE_2 and is_breakout_near:
        setup_tag = "돌파(Breakout) 근접/완성"
    elif curr_stage == STAGE_2 and is_pullback_ready:
        setup_tag = "눌림목(Pullback) 반등"
    elif is_early_stage2:
        setup_tag = "2단계 초입 관찰"
    elif curr_stage == STAGE_2:
        setup_tag = "2단계 추세 유지"
    elif curr_stage == STAGE_1:
        setup_tag = "1단계 바닥 다지기"
    elif curr_stage == STAGE_3:
        setup_tag = "3단계 천장/횡보 경계"
    elif curr_stage == STAGE_4:
        setup_tag = "4단계 하락 회피"
    else:
        setup_tag = "판단 보류"

    stage_changed_today = (prev_stage != curr_stage) and (curr_stage != STAGE_NA)
    entered_stage2 = stage_changed_today and (curr_stage == STAGE_2)
    exited_stage2_bad = stage_changed_today and (prev_stage == STAGE_2) and (curr_stage in {STAGE_3, STAGE_4})

    item = {
        "code": code,
        "name": name,
        "market": market,
        "benchmark": bench_label,
        "sector": sector,
        "stage": curr_stage,
        "prev_stage": prev_stage,
        "weeks_in_stage": weeks_in_stage,
        "stage_order": STAGE_SORT_ORDER.get(curr_stage, 99),
        "curr_price": curr_price,
        "ret_1w_pct": ret_1w_pct,
        "curr_ma30": curr_ma30,
        "dist_ma30_pct": dist_ma30_pct,
        "curr_mrs": curr_mrs,
        "mrs_4w_delta": mrs_4w_delta,
        "high_20w": high_20w,
        "dist_high_20w_pct": dist_high_20w_pct,
        "is_early_stage2": is_early_stage2,
        "is_entry_candidate": (curr_stage == STAGE_2) and (is_early_stage2 or is_breakout_near or is_pullback_ready),
        "setup_tag": setup_tag,
        "entered_stage2": entered_stage2,
        "exited_stage2_bad": exited_stage2_bad,
        "weekly_close": s_weekly,
        "weekly_ret": weekly_ret,
        "ma30": ma30,
        "mrs": mrs,
        "stage_series": stage_series,
        "stage_blocks": stage_blocks,
    }
    return _enrich_item_with_13rs_payload(item, ohlcv_df, kospi_daily, kosdaq_daily)


def _compute_sector_quadrant_map(sector_groups: dict[str, list[dict]], kospi_daily: pd.Series, kosdaq_daily: pd.Series) -> dict[str, str]:
    bench_k = pd.to_numeric(kospi_daily, errors="coerce").ffill().bfill().resample("W-FRI").last().dropna()
    bench_q = pd.to_numeric(kosdaq_daily, errors="coerce").ffill().bfill().resample("W-FRI").last().dropna()
    quad_map: dict[str, str] = {}

    for sec_name, grp in sector_groups.items():
        if not grp or (bench_k.empty and bench_q.empty):
            quad_map[sec_name] = "순환국면"
            continue

        ret_series_map: dict[str, pd.Series] = {}
        kosdaq_share = float(np.mean([1.0 if _is_kosdaq_market(it["market"]) else 0.0 for it in grp]))
        for idx, it in enumerate(grp):
            wr = it.get("weekly_ret")
            if isinstance(wr, pd.Series) and len(wr) >= 16:
                ret_series_map[f"{it['code']}_{idx}"] = wr

        if not ret_series_map:
            quad_map[sec_name] = "순환국면"
            continue

        ret_df = pd.DataFrame(ret_series_map).fillna(0.0).sort_index()
        sec_index = (1.0 + ret_df.mean(axis=1).clip(-0.35, 0.35)).cumprod() * 100.0

        if not bench_k.empty and not bench_q.empty:
            common_b = bench_k.index.union(bench_q.index).sort_values()
            bk_norm = (bench_k.reindex(common_b).ffill().bfill() / float(bench_k.reindex(common_b).ffill().bfill().iloc[0])) * 100.0
            bq_norm = (bench_q.reindex(common_b).ffill().bfill() / float(bench_q.reindex(common_b).ffill().bfill().iloc[0])) * 100.0
            bench_series = (1.0 - kosdaq_share) * bk_norm + kosdaq_share * bq_norm
        elif not bench_k.empty:
            bench_series = (bench_k / float(bench_k.iloc[0])) * 100.0
        else:
            bench_series = (bench_q / float(bench_q.iloc[0])) * 100.0

        common_idx = sec_index.index.intersection(bench_series.index)
        if len(common_idx) < 20:
            common_idx = sec_index.index.union(bench_series.index).sort_values()

        s_sec = sec_index.reindex(common_idx).ffill().bfill()
        s_bnch = bench_series.reindex(common_idx).ffill().bfill().replace(0.0, np.nan)
        rs_raw = (s_sec / s_bnch).replace([np.inf, -np.inf], np.nan).ffill().bfill()
        rs_base = rs_raw.rolling(window=52, min_periods=12).mean().replace(0.0, np.nan)
        rs_ratio_s = ((rs_raw / rs_base) * 100.0).replace([np.inf, -np.inf], np.nan).ffill().fillna(100.0)
        rs_ratio = float(rs_ratio_s.iloc[-1])
        rs_mom = float((100.0 + ((rs_ratio_s / rs_ratio_s.shift(4).replace(0.0, np.nan)) - 1.0) * 100.0 * 1.5).replace([np.inf, -np.inf], np.nan).ffill().fillna(100.0).iloc[-1])

        if rs_ratio >= 100.0 and rs_mom >= 100.0:
            quad_map[sec_name] = "Leading"
        elif rs_ratio >= 100.0 and rs_mom < 100.0:
            quad_map[sec_name] = "Weakening"
        elif rs_ratio < 100.0 and rs_mom >= 100.0:
            quad_map[sec_name] = "Improving"
        else:
            quad_map[sec_name] = "Lagging"

    return quad_map


def _run_batch_analysis(universe_df: pd.DataFrame) -> tuple[list[dict], list[str]]:
    total_n = len(universe_df)
    progress_bar = st.progress(0, text=f"벤치마크 및 전체 {total_n:,}개 종목 시세를 조회하는 중입니다...")
    kospi_daily, kosdaq_daily = _fetch_benchmarks_daily()

    analyzed_items: list[dict] = []
    failed_codes: list[str] = []
    completed_cnt = 0

    rows_list = list(universe_df.itertuples(index=False))
    max_workers = min(12, max(2, total_n))

    def _process_row(r):
        ohlcv_df = _fetch_stock_daily_ohlcv(r.code, r.market)
        return r, _analyze_single_stock(
            code=r.code,
            name=r.name,
            market=r.market,
            sector=r.sector,
            ohlcv_df=ohlcv_df,
            kospi_daily=kospi_daily,
            kosdaq_daily=kosdaq_daily,
        )

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = [executor.submit(_process_row, r) for r in rows_list]
        for fut in as_completed(futures):
            completed_cnt += 1
            try:
                r, item = fut.result()
                if item is not None:
                    analyzed_items.append(item)
                else:
                    failed_codes.append(f"{r.name}({r.code})")
            except Exception:
                failed_codes.append("조회오류")

            progress_bar.progress(
                completed_cnt / max(1, total_n),
                text=f"전체 상장종목 분석 진행 중... ({completed_cnt:,}/{total_n:,})",
            )

    progress_bar.empty()
    return analyzed_items, failed_codes


def _build_excel_report_bytes(analyzed_items: list[dict], run_date_str: str) -> bytes:
    rows = [
        {
            "기준일": run_date_str,
            "종목코드": it["code"],
            "종목명": it["name"],
            "FnGuide_URL": _build_fnguide_url(it["code"]),
            "시장구분": it["market"],
            "섹터": it["sector"],
            "현재단계": it["stage"],
            "직전단계": it["prev_stage"],
            "단계지속주수": it["weeks_in_stage"],
            "진입셋업구분": it["setup_tag"],
            "현재가(원)": round(it["curr_price"], 0),
            "주간등락률(%)": round(it["ret_1w_pct"], 2),
            "30주선(원)": round(it["curr_ma30"], 0) if np.isfinite(it["curr_ma30"]) else np.nan,
            "30주선이격률(%)": round(it["dist_ma30_pct"], 2),
            "Mansfield_RS(%)": round(it["curr_mrs"], 2),
            "4주RS변화(%p)": round(it["mrs_4w_delta"], 2),
            "20주고점대비(%)": round(it["dist_high_20w_pct"], 2),
            "최근주봉돌파일": it.get("latest_breakout_date_str") or "",
            "최근일봉돌파일": (it.get("daily_200ma") or {}).get("latest_breakout_date_str") or "",
        }
        for it in analyzed_items
    ]
    out_df = pd.DataFrame(rows)
    buf = BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        out_df.to_excel(writer, sheet_name="10분루틴_종목점검", index=False)
    buf.seek(0)
    return buf.getvalue()


def render():
    now = datetime.now(KST)
    run_date_str = now.strftime("%Y-%m-%d")
    file_date_str = now.strftime("%Y%m%d")
    run_timestamp = now.strftime("%Y-%m-%d %H:%M:%S (KST)")

    col_head, col_refresh = st.columns([8, 2])
    with col_head:
        st.markdown("## 🌙 10분 저녁 루틴 점검 (all_stocks.json 기반)")
        st.caption(
            f"`./assets/all_stocks.json` 전 종목 일괄 점검: 시장 → 섹터 → 관심 종목 → 오늘의 주요 변화 요약 | 조회 시각: {run_timestamp}"
        )
    with col_refresh:
        if st.button("🔄 캐시 새로고침", use_container_width=True, key="refresh_evening_routine"):
            st.cache_data.clear()
            st.session_state.pop("routine_batch_cache", None)
            st.session_state.pop("routine_tab3_generated_bundle", None)
            st.session_state.pop("routine_tab4_generated_bundle", None)
            st.rerun()

    universe_df, json_meta, load_err = _load_universe_from_json(ALL_STOCKS_JSON_PATH)
    if load_err:
        st.error(load_err)
        st.info(
            "`./assets/all_stocks.json` 파일이 존재하고, `rows` 배열 내에 "
            "`종목코드`, `종목명`, `시장구분`, `섹터` 등의 필드가 포함되어 있는지 확인해 주세요."
        )
        return

    file_sig = json_meta.get("sig", "")
    updated_at_txt = json_meta.get("updated_at") or "-"
    source_txt = json_meta.get("source") or ALL_STOCKS_JSON_PATH.name

    cached_bundle = st.session_state.get("routine_batch_cache")
    if isinstance(cached_bundle, dict) and cached_bundle.get("sig") == file_sig:
        analyzed_items = cached_bundle["analyzed_items"]
        failed_codes = cached_bundle["failed_codes"]
    else:
        analyzed_items, failed_codes = _run_batch_analysis(universe_df)
        st.session_state["routine_batch_cache"] = {
            "sig": file_sig,
            "universe_df": universe_df,
            "analyzed_items": analyzed_items,
            "failed_codes": failed_codes,
        }
        st.session_state.pop("routine_tab3_generated_bundle", None)
        st.session_state.pop("routine_tab4_generated_bundle", None)

    total_n = len(universe_df)
    st.caption(
        f"데이터 소스: `{ALL_STOCKS_JSON_PATH.as_posix()}` (원본: {source_txt} / 갱신: {updated_at_txt}) | "
        f"대상 종목: **{total_n:,}개** | 분석 완료: **{len(analyzed_items):,}개**"
    )

    if failed_codes:
        st.warning(
            f"시세 데이터 부족 또는 조회 실패로 제외된 종목 ({len(failed_codes):,}개): "
            f"{', '.join(failed_codes[:10])}{' 외' if len(failed_codes) > 10 else ''}"
        )

    if not analyzed_items:
        st.error("분석 가능한 주가 데이터가 있는 종목이 없습니다.")
        return

    excel_out_bytes = _build_excel_report_bytes(analyzed_items, run_date_str)
    st.download_button(
        label=f"📥 전 종목 점검 결과 엑셀 다운로드 (10분루틴_점검_{file_date_str}.xlsx)",
        data=excel_out_bytes,
        file_name=f"10분루틴_점검_{file_date_str}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        key="download_evening_routine_xlsx",
    )

    tab_options = [
        "1️⃣ 시장 확인",
        "2️⃣ 섹터 확인",
        "3️⃣ 관심 종목 추리기",
        "4️⃣ 장 마감 요약",
    ]
    if "routine_active_tab" not in st.session_state or st.session_state["routine_active_tab"] not in tab_options:
        st.session_state["routine_active_tab"] = tab_options[0]

    active_tab = st.radio(
        "점검 단계 탭 선택",
        options=tab_options,
        key="routine_active_tab",
        horizontal=True,
        label_visibility="collapsed",
    )

    total_valid = len(analyzed_items)
    s1_count = sum(1 for x in analyzed_items if x["stage"] == STAGE_1)
    s2_count = sum(1 for x in analyzed_items if x["stage"] == STAGE_2)
    s3_count = sum(1 for x in analyzed_items if x["stage"] == STAGE_3)
    s4_count = sum(1 for x in analyzed_items if x["stage"] == STAGE_4)
    above_ma30_count = sum(1 for x in analyzed_items if x["dist_ma30_pct"] >= 0)

    stage2_ratio = (s2_count / total_valid * 100.0) if total_valid > 0 else 0.0
    above_ma30_ratio = (above_ma30_count / total_valid * 100.0) if total_valid > 0 else 0.0

    sector_groups: dict[str, list[dict]] = {}
    for it in analyzed_items:
        sector_groups.setdefault(it["sector"], []).append(it)

    if active_tab == "1️⃣ 시장 확인":
        if stage2_ratio >= 35.0:
            regime_msg = "강세장 우위 — 주도 섹터의 돌파·눌림목 셋업에 적극 대응 가능"
        elif stage2_ratio >= 18.0:
            regime_msg = "회복·선별 장세 — 2단계 초입 종목과 강세 섹터 위주로 선별 접근"
        else:
            regime_msg = "약세·방어 장세 — 무리한 신규 매수 자제 및 관망 우선"

        st.markdown(f"### 시장 폭(Breadth) 진단: **{regime_msg}**")
        m1, m2, m3, m4, m5 = st.columns(5)
        m1.metric("분석 완료 종목", f"{total_valid:,}개")
        m2.metric("2단계(상승) 비중", f"{stage2_ratio:.1f}%", f"{s2_count:,}개")
        m3.metric("30주선 상회 비중", f"{above_ma30_ratio:.1f}%", f"{above_ma30_count:,}개")
        m4.metric("1단계 / 3단계", f"{s1_count:,}개 / {s3_count:,}개")
        m5.metric("4단계(하락) 종목", f"{s4_count:,}개")

        stage_dist_df = pd.DataFrame([
            {"국면": STAGE_1, "종목 수": s1_count, "비중(%)": f"{s1_count / total_valid * 100:.1f}%"},
            {"국면": STAGE_2, "종목 수": s2_count, "비중(%)": f"{s2_count / total_valid * 100:.1f}%"},
            {"국면": STAGE_3, "종목 수": s3_count, "비중(%)": f"{s3_count / total_valid * 100:.1f}%"},
            {"국면": STAGE_4, "종목 수": s4_count, "비중(%)": f"{s4_count / total_valid * 100:.1f}%"},
        ])
        st.dataframe(stage_dist_df, use_container_width=True, hide_index=True)

    elif active_tab == "2️⃣ 섹터 확인":
        kospi_daily, kosdaq_daily = _fetch_benchmarks_daily()
        quad_map = _compute_sector_quadrant_map(sector_groups, kospi_daily, kosdaq_daily)

        sector_rows: list[dict] = []
        for sec_name, grp in sector_groups.items():
            cnt = len(grp)
            s2_c = sum(1 for x in grp if x["stage"] == STAGE_2)
            s2_pct = s2_c / cnt * 100.0 if cnt > 0 else 0.0
            avg_mrs = float(np.mean([x["curr_mrs"] for x in grp])) if cnt > 0 else 0.0
            avg_mrs_delta_4w = float(np.mean([x["mrs_4w_delta"] for x in grp])) if cnt > 0 else 0.0
            sector_rows.append({
                "선택": False,
                "섹터": sec_name,
                "사분면": quad_map.get(sec_name, "순환국면"),
                "종목수": cnt,
                "2단계수": s2_c,
                "2단계(%)": round(s2_pct, 1),
                "RS(%)": round(avg_mrs, 2),
                "4주RS(%p)": round(avg_mrs_delta_4w, 2),
            })

        sec_df = pd.DataFrame(sector_rows).sort_values(
            by=["2단계(%)", "RS(%)", "4주RS(%p)"],
            ascending=[False, False, False],
        ).reset_index(drop=True)

        top_sectors = sec_df.head(3)["섹터"].tolist() if not sec_df.empty else []

        st.markdown("### 📊 섹터 결과 테이블 (체크박스로 섹터 선택)")
        sec_col_cfg = {
            "섹터": st.column_config.TextColumn("섹터", width="medium", help="마우스를 올리면 전체 섹터명이 표시됩니다."),
            "사분면": st.column_config.TextColumn("사분면", width="small", help="RRG 상대강도 사분면 (Leading / Weakening / Improving / Lagging)"),
            "종목수": st.column_config.NumberColumn("종목수", width="small"),
            "2단계수": st.column_config.NumberColumn("2단계수", width="small"),
            "2단계(%)": st.column_config.NumberColumn("2단계(%)", format="%.1f%%", width="small"),
            "RS(%)": st.column_config.NumberColumn("RS(%)", format="%+.2f%%", width="small"),
            "4주RS(%p)": st.column_config.NumberColumn("4주RS(%p)", format="%+.2f", width="small"),
        }
        _render_stable_checkbox_table_fragment(
            df=sec_df,
            disabled_cols=["섹터", "사분면", "종목수", "2단계수", "2단계(%)", "RS(%)", "4주RS(%p)"],
            state_key="routine_tab2_sec_checks",
            editor_key="routine_tab2_sector_editor",
            bulk_version_key="routine_tab2_sec_bulk_ver",
            info_label="체크된 섹터",
            column_config=sec_col_cfg,
        )
        checked_sec_indices = _get_checked_row_indices(
            len(sec_df),
            "routine_tab2_sec_checks",
            "routine_tab2_sector_editor",
            "routine_tab2_sec_bulk_ver",
        )
        checked_sectors = [sec_df.iloc[i]["섹터"] for i in checked_sec_indices] if not sec_df.empty else []

        if checked_sectors:
            sec_stocks = [it for it in analyzed_items if it["sector"] in checked_sectors]
            sec_part = "_".join(_sanitize_filename_part(s) for s in checked_sectors)
            quad_part = "_".join(
                _sanitize_filename_part(quad_map.get(s, "순환국면")) for s in checked_sectors
            )
            _render_13rs_stocks_and_pdf(
                stock_items=sec_stocks,
                section_title=f"선택된 섹터 종목 차트 ({', '.join(checked_sectors)})",
                pdf_base_name=f"{sec_part}_{quad_part}",
                pdf_report_title=f"섹터({', '.join(checked_sectors)}) 4단계 & Mansfield RS 리포트",
                run_date_str=run_date_str,
                file_date_str=file_date_str,
                key_prefix="routine_tab2_sec_chk",
                bundle_id="_".join(checked_sectors),
            )
        else:
            st.caption("섹터 테이블에서 `선택` 체크박스를 체크하면 해당 섹터 기업들의 차트와 PDF 다운로드가 표시됩니다.")

        st.markdown("---")
        st.markdown("### 💰 자금 유입 상위 섹터 (체크박스로 선택)")
        if top_sectors:
            top_state_key = "routine_tab2_top_sec_checks"
            if top_state_key not in st.session_state or len(st.session_state[top_state_key]) != len(top_sectors):
                st.session_state[top_state_key] = [False] * len(top_sectors)

            top_cols = st.columns(len(top_sectors))
            selected_top_sectors: list[str] = []
            for idx_t, t_sec in enumerate(top_sectors):
                chk_widget_key = f"routine_tab2_top_chk_{idx_t}"
                if chk_widget_key not in st.session_state:
                    st.session_state[chk_widget_key] = st.session_state[top_state_key][idx_t]
                with top_cols[idx_t]:
                    checked_val = st.checkbox(
                        f"{t_sec} ({quad_map.get(t_sec, '순환국면')})",
                        key=chk_widget_key,
                    )
                st.session_state[top_state_key][idx_t] = bool(checked_val)
                if checked_val:
                    selected_top_sectors.append(t_sec)

            if selected_top_sectors:
                top_stocks = [it for it in analyzed_items if it["sector"] in selected_top_sectors]
                top_sec_part = "_".join(_sanitize_filename_part(s) for s in selected_top_sectors)
                _render_13rs_stocks_and_pdf(
                    stock_items=top_stocks,
                    section_title=f"자금 유입 상위 섹터 종목 차트 ({', '.join(selected_top_sectors)})",
                    pdf_base_name=f"자금유입섹터_{top_sec_part}",
                    pdf_report_title=f"자금 유입 상위 섹터({', '.join(selected_top_sectors)}) 4단계 & Mansfield RS 리포트",
                    run_date_str=run_date_str,
                    file_date_str=file_date_str,
                    key_prefix="routine_tab2_top_chk",
                    bundle_id="_".join(selected_top_sectors),
                )
            else:
                st.caption("자금 유입 상위 섹터 체크박스를 선택하면 해당 섹터 기업들의 차트와 PDF 다운로드가 표시됩니다.")
        else:
            st.caption("자금 유입 상위 섹터 데이터가 없습니다.")

    elif active_tab == "3️⃣ 관심 종목 추리기":
        sec_filter_opts = ["전체 섹터"] + sorted(list(sector_groups.keys()))
        col_f1, col_f2 = st.columns([4, 6])
        with col_f1:
            picked_sector = st.selectbox("섹터 필터", sec_filter_opts, index=0, key="routine_tab3_sector")
        with col_f2:
            only_entry_ready = st.checkbox(
                "2단계 초입 / 돌파 근접 / 눌림목 반등 후보만 보기",
                value=True,
                key="routine_tab3_entry_only",
            )

        cand_items = [
            it
            for it in analyzed_items
            if (picked_sector == "전체 섹터" or it["sector"] == picked_sector)
            and (not only_entry_ready or it["is_entry_candidate"])
        ]
        cand_items.sort(key=lambda x: (-int(x["is_early_stage2"]), -x["curr_mrs"], -x["dist_ma30_pct"]))

        st.markdown(f"### 관심 종목 후보 ({len(cand_items):,}개) — 체크박스로 종목을 선택하세요")
        if not cand_items:
            st.info("현재 필터 조건에 해당하는 2단계 진입/관찰 후보가 없습니다. 체크박스를 해제해 전체 종목을 확인해 보세요.")
        else:
            cand_df = pd.DataFrame([
                {
                    "선택": False,
                    "코드": it["code"],
                    "종목명": it["name"],
                    "URL": _build_fnguide_url(it["code"]),
                    "섹터": it["sector"],
                    "단계": it["stage"][:4],
                    "셋업": it["setup_tag"],
                    "현재가": f"{it['curr_price']:,.0f}",
                    "30주선(%)": f"{it['dist_ma30_pct']:+.1f}%",
                    "RS(%)": f"{it['curr_mrs']:+.1f}%",
                }
                for it in cand_items
            ])
            cand_col_cfg = {
                "코드": st.column_config.TextColumn("코드", width="small"),
                "종목명": st.column_config.TextColumn("종목명", width="medium", help="마우스를 올리면 전체 종목명이 표시됩니다."),
                "URL": st.column_config.LinkColumn("FnGuide", display_text="보기", width="small", help="FnGuide 기업정보 페이지 열기"),
                "섹터": st.column_config.TextColumn("섹터", width="small", help="마우스를 올리면 전체 섹터명이 표시됩니다."),
                "단계": st.column_config.TextColumn("단계", width="small", help="1단계(바닥) / 2단계(상승) / 3단계(천장) / 4단계(하락)"),
                "셋업": st.column_config.TextColumn("셋업", width="medium", help="마우스를 올리면 전체 진입셋업 구분이 표시됩니다."),
                "현재가": st.column_config.TextColumn("현재가", width="small"),
                "30주선(%)": st.column_config.TextColumn("30주선(%)", width="small"),
                "RS(%)": st.column_config.TextColumn("RS(%)", width="small"),
            }
            _render_stable_checkbox_table_fragment(
                df=cand_df,
                disabled_cols=["코드", "종목명", "URL", "섹터", "단계", "셋업", "현재가", "30주선(%)", "RS(%)"],
                state_key="routine_tab3_cand_checks",
                editor_key="routine_tab3_table_editor",
                bulk_version_key="routine_tab3_cand_bulk_ver",
                info_label="체크된 종목",
                column_config=cand_col_cfg,
            )

            col_gen_info, col_gen_btn = st.columns([6.8, 3.2])
            with col_gen_info:
                st.caption(
                    "체크 후 오른쪽 **'🚀 선택 종목 차트 생성'** 버튼을 클릭해야 차트가 생성됩니다. "
                    "(체크만 할 때는 표가 다시 그려지지 않습니다.)"
                )
            with col_gen_btn:
                gen_chart_clicked = st.button(
                    "🚀 선택 종목 차트 생성",
                    use_container_width=True,
                    type="primary",
                    key="routine_tab3_generate_charts_btn",
                )

            if gen_chart_clicked:
                checked_idx_t3 = _get_checked_row_indices(
                    len(cand_items),
                    "routine_tab3_cand_checks",
                    "routine_tab3_table_editor",
                    "routine_tab3_cand_bulk_ver",
                )
                selected_cand_items = [cand_items[i] for i in checked_idx_t3]
                st.session_state["routine_tab3_generated_bundle"] = {
                    "items": selected_cand_items,
                    "codes": [it["code"] for it in selected_cand_items],
                    "seq": st.session_state.get("routine_tab3_gen_seq", 0) + 1,
                }
                st.session_state["routine_tab3_gen_seq"] = st.session_state["routine_tab3_generated_bundle"]["seq"]

            generated_bundle = st.session_state.get("routine_tab3_generated_bundle")
            if isinstance(generated_bundle, dict) and "items" in generated_bundle:
                gen_items = generated_bundle["items"]
                if gen_items:
                    _render_13rs_stocks_and_pdf(
                        stock_items=gen_items,
                        section_title="생성된 관심 종목 차트",
                        pdf_base_name="관심종목후보",
                        pdf_report_title="관심 종목 후보 4단계 & Mansfield RS 리포트",
                        run_date_str=run_date_str,
                        file_date_str=file_date_str,
                        key_prefix="routine_tab3_sel",
                        bundle_id=f"seq{generated_bundle.get('seq', 0)}_{'_'.join(generated_bundle.get('codes', []))}",
                    )
                else:
                    st.info("선택된 종목이 없는 상태에서 차트 생성을 눌렀습니다. 1개 이상 체크한 뒤 다시 눌러주세요.")
            else:
                st.caption("체크박스를 선택한 뒤 **'🚀 선택 종목 차트 생성'** 버튼을 누르면 차트와 PDF 다운로드가 표시됩니다.")

    elif active_tab == "4️⃣ 장 마감 요약":
        entered_s2 = [it for it in analyzed_items if it["entered_stage2"]]
        exited_s2 = [it for it in analyzed_items if it["exited_stage2_bad"]]

        st.markdown("### 오늘의 주요 변화 요약 — 체크박스로 종목을 선택하세요")
        c_left, c_right = st.columns(2)

        with c_left:
            st.markdown(f"#### 🟢 2단계(상승) 신규 편입 ({len(entered_s2):,}개)")
            if entered_s2:
                ent_df = pd.DataFrame([
                    {
                        "선택": False,
                        "코드": it["code"],
                        "종목명": it["name"],
                        "섹터": it["sector"],
                        "URL": _build_fnguide_url(it["code"]),
                        "전단계": it["prev_stage"][:4],
                        "현재가": f"{it['curr_price']:,.0f}",
                        "RS(%)": f"{it['curr_mrs']:+.1f}%",
                    }
                    for it in entered_s2
                ])
                ent_col_cfg = {
                    "코드": st.column_config.TextColumn("코드", width="small"),
                    "종목명": st.column_config.TextColumn("종목명", width="medium", help="마우스를 올리면 전체 종목명이 표시됩니다."),
                    "섹터": st.column_config.TextColumn("섹터", width="small", help="마우스를 올리면 전체 섹터명이 표시됩니다."),
                    "URL": st.column_config.LinkColumn("FnGuide", display_text="보기", width="small", help="FnGuide 기업정보 페이지 열기"),
                    "전단계": st.column_config.TextColumn("전단계", width="small", help="직전 주봉 단계"),
                    "현재가": st.column_config.TextColumn("현재가", width="small"),
                    "RS(%)": st.column_config.TextColumn("RS(%)", width="small"),
                }
                _render_stable_checkbox_table_fragment(
                    df=ent_df,
                    disabled_cols=["코드", "종목명", "섹터", "URL", "전단계", "현재가", "RS(%)"],
                    state_key="routine_tab4_ent_checks",
                    editor_key="routine_tab4_entered_editor",
                    bulk_version_key="routine_tab4_ent_bulk_ver",
                    info_label="체크된 편입 종목",
                    column_config=ent_col_cfg,
                )
            else:
                st.caption("신규 2단계 진입 종목이 없습니다.")

        with c_right:
            st.markdown(f"#### 🟠 2단계 → 3·4단계 국면 전환 ({len(exited_s2):,}개)")
            if exited_s2:
                ext_df = pd.DataFrame([
                    {
                        "선택": False,
                        "코드": it["code"],
                        "종목명": it["name"],
                        "섹터": it["sector"],
                        "URL": _build_fnguide_url(it["code"]),
                        "단계": it["stage"][:4],
                        "현재가": f"{it['curr_price']:,.0f}",
                        "30주선(%)": f"{it['dist_ma30_pct']:+.1f}%",
                    }
                    for it in exited_s2
                ])
                ext_col_cfg = {
                    "코드": st.column_config.TextColumn("코드", width="small"),
                    "종목명": st.column_config.TextColumn("종목명", width="medium", help="마우스를 올리면 전체 종목명이 표시됩니다."),
                    "섹터": st.column_config.TextColumn("섹터", width="small", help="마우스를 올리면 전체 섹터명이 표시됩니다."),
                    "URL": st.column_config.LinkColumn("FnGuide", display_text="보기", width="small", help="FnGuide 기업정보 페이지 열기"),
                    "단계": st.column_config.TextColumn("단계", width="small", help="현재 주봉 단계"),
                    "현재가": st.column_config.TextColumn("현재가", width="small"),
                    "30주선(%)": st.column_config.TextColumn("30주선(%)", width="small"),
                }
                _render_stable_checkbox_table_fragment(
                    df=ext_df,
                    disabled_cols=["코드", "종목명", "섹터", "URL", "단계", "현재가", "30주선(%)"],
                    state_key="routine_tab4_ext_checks",
                    editor_key="routine_tab4_exited_editor",
                    bulk_version_key="routine_tab4_ext_bulk_ver",
                    info_label="체크된 전환 종목",
                    column_config=ext_col_cfg,
                )
            else:
                st.caption("2단계에서 3·4단계로 전환된 종목이 없습니다.")

        col_t4_info, col_t4_btn = st.columns([6.8, 3.2])
        with col_t4_info:
            st.caption(
                "체크 후 오른쪽 **'🚀 선택 종목 차트·PDF 생성'** 버튼을 클릭해야 차트와 PDF가 생성됩니다. "
                "(체크만 할 때는 생성되지 않습니다.)"
            )
        with col_t4_btn:
            gen_t4_clicked = st.button(
                "🚀 선택 종목 차트·PDF 생성",
                use_container_width=True,
                type="primary",
                key="routine_tab4_generate_charts_btn",
            )

        if gen_t4_clicked:
            selected_change_items: list[dict] = []
            seen_change_codes: set[str] = set()

            ent_idx_list = _get_checked_row_indices(
                len(entered_s2),
                "routine_tab4_ent_checks",
                "routine_tab4_entered_editor",
                "routine_tab4_ent_bulk_ver",
            )
            for idx_e in ent_idx_list:
                it_e = entered_s2[idx_e]
                if it_e["code"] not in seen_change_codes:
                    seen_change_codes.add(it_e["code"])
                    selected_change_items.append(it_e)

            ext_idx_list = _get_checked_row_indices(
                len(exited_s2),
                "routine_tab4_ext_checks",
                "routine_tab4_exited_editor",
                "routine_tab4_ext_bulk_ver",
            )
            for idx_x in ext_idx_list:
                it_x = exited_s2[idx_x]
                if it_x["code"] not in seen_change_codes:
                    seen_change_codes.add(it_x["code"])
                    selected_change_items.append(it_x)

            next_seq_t4 = st.session_state.get("routine_tab4_gen_seq", 0) + 1
            st.session_state["routine_tab4_gen_seq"] = next_seq_t4
            st.session_state["routine_tab4_generated_bundle"] = {
                "items": selected_change_items,
                "codes": [x["code"] for x in selected_change_items],
                "seq": next_seq_t4,
            }

        generated_t4_bundle = st.session_state.get("routine_tab4_generated_bundle")
        if isinstance(generated_t4_bundle, dict) and "items" in generated_t4_bundle:
            gen_t4_items = generated_t4_bundle["items"]
            if gen_t4_items:
                _render_13rs_stocks_and_pdf(
                    stock_items=gen_t4_items,
                    section_title="선택된 주요 변화 종목 차트",
                    pdf_base_name="오늘의 주요 변화 요약",
                    pdf_report_title="오늘의 주요 변화 요약 4단계 & Mansfield RS 리포트",
                    run_date_str=run_date_str,
                    file_date_str=file_date_str,
                    key_prefix="routine_tab4_sel",
                    bundle_id=f"seq{generated_t4_bundle.get('seq', 0)}_{'_'.join(generated_t4_bundle.get('codes', []))}",
                )
            else:
                st.info("선택된 종목이 없는 상태에서 생성 버튼을 눌렀습니다. 1개 이상 체크한 뒤 다시 눌러주세요.")
        else:
            st.caption("체크박스를 선택한 뒤 **'🚀 선택 종목 차트·PDF 생성'** 버튼을 누르면 차트와 PDF 다운로드가 표시됩니다.")
