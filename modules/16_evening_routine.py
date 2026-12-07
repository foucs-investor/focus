# modules/16_evening_routine.py
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
import hashlib
from io import BytesIO
from pathlib import Path
import subprocess
import sys
from urllib.parse import quote_plus
from zoneinfo import ZoneInfo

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

MENU_NAME = "10분 저녁 루틴"
KST = ZoneInfo("Asia/Seoul")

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
    """종목코드 기준 FnGuide 기업정보 URL 생성"""
    clean_code = "".join(ch for ch in str(code or "").strip().split(".")[0] if ch.isalnum())
    if clean_code.isdigit():
        clean_code = clean_code.zfill(6)
    return f"https://wcomp.fnguide.com/?c_id=AA&menu_type=01&cmp_cd={clean_code}"


def _build_google_news_url(name: str) -> str:
    """기업명 기준 Google 뉴스 검색 URL 생성"""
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
    """최근돌파: 돌파일자 / 최근4주 평균 거래량 대비 몇배 / RS 수치 포맷"""
    d_part = str(date_str or "").strip() or "-"
    v_val = float(vol_ratio_4w) if (vol_ratio_4w is not None and np.isfinite(vol_ratio_4w)) else 0.0
    v_part = f"{v_val:.1f}배"
    if rs_val is not None and np.isfinite(rs_val):
        rs_part = f"RS {float(rs_val):{rs_fmt}}%"
    else:
        rs_part = "RS -"
    return f"최근돌파: {d_part} / {v_part} / {rs_part}"


def _sanitize_filename_part(text: str) -> str:
    """파일명에 사용할 수 없는 문자를 안전하게 치환"""
    cleaned = "".join(
        ch if ch.isalnum() or ch in {"_", "-"} or ("\uac00" <= ch <= "\ud7a3") else "_"
        for ch in (text or "").strip()
    )
    while "__" in cleaned:
        cleaned = cleaned.replace("__", "_")
    return cleaned.strip("_") or "항목"


def _build_timeframe_pdf_filename(base_prefix: str, timeframe: str, file_date_str: str) -> str:
    """선택 주기(일봉/주봉)와 오늘 날짜를 반영한 PDF 파일명 생성"""
    safe_prefix = _sanitize_filename_part(base_prefix)
    safe_tf = "일봉" if timeframe == "일봉" else "주봉"
    return f"{safe_prefix}_{safe_tf}_{file_date_str}.PDF"


def _normalize_market_label(raw_market: str) -> str:
    """시장 구분 문자열 정규화"""
    m = (raw_market or "").strip().upper()
    if "KOSDAQ GLOBAL" in m:
        return "KOSDAQ GLOBAL"
    if "KOSDAQ" in m or m in {"KQ", "코스닥"}:
        return "KOSDAQ"
    if "KOSPI" in m or m in {"KS", "STK", "코스피", "유가증권"}:
        return "KOSPI"
    return "KOSPI"


def _is_kosdaq_market(market: str) -> bool:
    """코스닥 여부 판별"""
    return "KOSDAQ" in (market or "").strip().upper() or (market or "").strip().upper() == "KQ"


def _infer_sector(name: str, provided_sector: str | None) -> str:
    """엑셀에 섹터 컬럼이 있으면 우선 사용하고, 없으면 종목명 키워드로 추정"""
    if provided_sector and str(provided_sector).strip() and str(provided_sector).strip().lower() not in {"nan", "none", "null"}:
        return str(provided_sector).strip()
    low = (name or "").lower()
    for sector_name, keywords in SECTOR_KEYWORDS:
        if any(k in low for k in keywords):
            return sector_name
    return "기타 섹터"


def _parse_uploaded_excel(file_bytes: bytes) -> tuple[pd.DataFrame, str | None]:
    """
    업로드된 엑셀(.xlsx / .xls)에서 종목코드, 종목명, 시장구분, 섹터 컬럼 추출
    반환: (정규화된 DataFrame, 안내/오류 메시지)
    """
    try:
        raw_df = pd.read_excel(BytesIO(file_bytes), dtype=str)
    except Exception as exc:
        return pd.DataFrame(), f"엑셀 파일을 읽는 중 오류가 발생했습니다: {exc}"

    if raw_df is None or raw_df.empty:
        return pd.DataFrame(), "업로드된 엑셀 파일에 데이터가 없습니다."

    cols_map = {str(c).strip().lower(): c for c in raw_df.columns}

    code_col = next((cols_map[k] for k in ["종목코드", "코드", "code", "symbol", "ticker", "종목번호"] if k in cols_map), None)
    name_col = next((cols_map[k] for k in ["종목명", "기업명", "이름", "name", "company", "종목"] if k in cols_map), None)
    market_col = next((cols_map[k] for k in ["시장구분", "시장", "market", "소속시장", "거래소"] if k in cols_map), None)
    sector_col = next((cols_map[k] for k in ["섹터", "업종", "테마", "sector", "industry", "대분류"] if k in cols_map), None)

    if code_col is None and name_col is None:
        return (
            pd.DataFrame(),
            "엑셀에 '종목코드' 또는 '종목명' 컬럼이 필요합니다. (권장 컬럼: 종목코드, 종목명, 시장구분, 섹터)",
        )

    records: list[dict] = []
    seen_codes: set[str] = set()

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

        name = raw_name if raw_name and raw_name.lower() not in {"nan", "none"} else code
        raw_mkt = str(row[market_col]).strip() if market_col is not None else "KOSPI"
        market = _normalize_market_label(raw_mkt)
        raw_sec = str(row[sector_col]).strip() if sector_col is not None else ""
        sector = _infer_sector(name, raw_sec)

        records.append({
            "code": code,
            "name": name,
            "market": market,
            "sector": sector,
        })

    if not records:
        return pd.DataFrame(), "유효한 6자리 종목코드 행을 찾지 못했습니다. '종목코드' 컬럼 형식을 확인해 주세요."

    return pd.DataFrame(records), None


@st.cache_data(ttl=1800, show_spinner=False)
def _fetch_benchmarks_daily() -> tuple[pd.Series, pd.Series]:
    """벤치마크(KOSPI ^KS11, KOSDAQ ^KQ11) 최근 약 4.5년 일봉 종가 조회"""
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
    """DataFrame에서 Close와 Volume 시리즈를 대소문자 구분 없이 추출"""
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
    """개별 종목 최근 약 4.5년 일봉 종가 및 거래량 조회 (충분한 200일선 이력 및 거래량 보완 포함)"""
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


# --- 13_RS.py 로직 통합(주봉 30주선 / 일봉 200일선 / 최근 돌파 탐지 / PDF 생성) ---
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
    """
    주봉(30주선) 및 일봉(200일선) 공용 최근 돌파 시점 탐지:
    직전 봉 종가 <= 이평선 & 현재 봉 종가 >= 이평선 상향 돌파 + 직전 N봉 평균 거래량 대비 vol_mult배 이상
    돌파 시점의 날짜, 최근 4주 평균 거래량 대비 배수, RS 수치를 함께 반환
    """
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
    """13_RS.py 차트 및 PDF 출력에 필요한 주봉 거래량·최근 돌파·일봉 200일선 페이로드 보강"""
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
    """13_RS.py 상단 헤더 배너 렌더링 (주봉/일봉 모두 최근 돌파 일자·4주 거래량비·RS 표기)"""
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
    """직렬화된 단일 차트 데이터로부터 Plotly JSON 생성 (다운로드 클릭 시 재계산 방지)"""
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
    max_fontsize: float = 6.5,
    min_fontsize: float = 3.2,
    width_ratio: float = 0.90,
) -> float:
    """차트(축) 가로 폭 안에 한 줄로 들어가도록 폰트 크기를 자동 축소하여 반환"""
    if not text_str:
        return max_fontsize
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    ax_bbox = ax.get_window_extent(renderer=renderer)
    target_px = max(12.0, float(ax_bbox.width) * width_ratio)

    chosen = min_fontsize
    steps = 36
    for step_i in range(steps):
        cand = max_fontsize - (max_fontsize - min_fontsize) * (step_i / max(1, steps - 1))
        probe = fig.text(
            0.02,
            0.02,
            text_str,
            fontsize=cand,
            fontproperties=kr_prop,
        )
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
    min_fontsize: float = 3.0,
    width_ratio: float = 0.92,
) -> None:
    """실제 배치된 matplotlib 텍스트 아티스트의 렌더링 폭을 축 가로 길이 내에 맞춤"""
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    ax_bbox = ax.get_window_extent(renderer=renderer)
    max_px = max(12.0, float(ax_bbox.width) * width_ratio)

    fs = float(initial_fontsize)
    artist_obj.set_fontsize(fs)
    fig.canvas.draw()
    while fs > min_fontsize:
        t_bbox = artist_obj.get_window_extent(renderer=renderer)
        if float(t_bbox.width) <= max_px:
            break
        fs = max(min_fontsize, round(fs - 0.2, 2))
        artist_obj.set_fontsize(fs)
        fig.canvas.draw()


@st.cache_data(ttl=1800, show_spinner=False)
def _generate_pdf_bytes_13rs(items_serializable: list[dict], run_date_str: str, report_title: str) -> bytes:
    """13_RS.py 방식의 3단 차트(일봉/주봉 종가 & 이평선, 거래량 & 평균거래량, Mansfield RS) PDF 생성"""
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

    with PdfPages(buf) as pdf:
        per_page = 2
        total_pages = max(1, (len(items_serializable) + per_page - 1) // per_page)

        for page_idx in range(total_pages):
            batch = items_serializable[page_idx * per_page : (page_idx + 1) * per_page]
            fig = plt.figure(figsize=(11.69, 7.0))
            fig.patch.set_facecolor("#ffffff")
            outer_gs = fig.add_gridspec(1, 2, wspace=0.22, left=0.06, right=0.98, top=0.83, bottom=0.11)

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
                        fontsize=6.2,
                        fontweight="bold",
                        color="#111827",
                        bbox=dict(boxstyle="round,pad=0.20", facecolor="#fbbf24", edgecolor="#b45309", lw=0.8),
                    )
                    if kr_prop and brk_box:
                        brk_box.set_fontproperties(kr_prop)

                ma_str = f"{item['curr_ma']:,.0f}" if pd.notna(item.get("curr_ma", np.nan)) else "-"
                mrs_str = f"{item['curr_rs']:+.2f}%" if pd.notna(item.get("curr_rs", np.nan)) else "-"
                short_name = str(item["name"])[:14]
                sub_title = (
                    f"{short_name}({item['code']}) [{item['stage'][:4]}] "
                    f"{item['curr_price']:,.0f}원 | {ma_short} {item['dist_pct']:+.1f}% | RS {mrs_str}"
                )

                # 기업명(차트 제목) 위쪽에 FnGuide 및 구글검색 링크 표시 (클릭 가능한 PDF 링크 포함)
                fnguide_url = _build_fnguide_url(item["code"])
                google_url = _build_google_news_url(item["name"])
                link_bar_txt = f"FnGuide ({item['code']})  |  구글검색 ({short_name})"
                link_obj = ax_top.text(
                    0.0,
                    1.13,
                    link_bar_txt,
                    transform=ax_top.transAxes,
                    fontsize=7.2,
                    fontweight="bold",
                    color="#0284c7",
                    va="bottom",
                    ha="left",
                    url=fnguide_url,
                )
                if kr_prop and link_obj:
                    link_obj.set_fontproperties(kr_prop)

                fig.canvas.draw()
                renderer = fig.canvas.get_renderer()
                if link_obj:
                    l_bbox = link_obj.get_window_extent(renderer=renderer)
                    l_fig_bbox = l_bbox.transformed(fig.transFigure.inverted())
                    mid_x = float(l_fig_bbox.x0 + l_fig_bbox.width * 0.5)
                    g_obj = fig.text(
                        mid_x,
                        float(l_fig_bbox.y0),
                        f"구글검색 ({short_name})",
                        fontsize=7.2,
                        fontweight="bold",
                        color="#b45309",
                        va="bottom",
                        ha="left",
                        alpha=0.01,
                        url=google_url,
                    )
                    if kr_prop and g_obj:
                        g_obj.set_fontproperties(kr_prop)

                if kr_prop:
                    title_obj = ax_top.set_title(sub_title, fontsize=7.6, fontweight="bold", pad=5, loc="left", fontproperties=kr_prop)
                else:
                    title_obj = ax_top.set_title(sub_title, fontsize=7.6, fontweight="bold", pad=5, loc="left")
                if title_obj:
                    _shrink_artist_to_axis_width(fig, ax_top, title_obj, initial_fontsize=7.6, min_fontsize=5.2, width_ratio=0.96)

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
                    max_fontsize=6.5,
                    min_fontsize=3.0,
                    width_ratio=0.90,
                )
                foot_obj = ax_bot.text(
                    0.0,
                    -0.46,
                    foot_txt,
                    transform=ax_bot.transAxes,
                    fontsize=fitted_fs,
                    color="#475569",
                )
                if kr_prop and foot_obj:
                    foot_obj.set_fontproperties(kr_prop)
                if foot_obj:
                    _shrink_artist_to_axis_width(
                        fig=fig,
                        ax=ax_bot,
                        artist_obj=foot_obj,
                        initial_fontsize=fitted_fs,
                        min_fontsize=2.8,
                        width_ratio=0.94,
                    )

            pdf.savefig(fig, dpi=150)
            plt.close(fig)

    buf.seek(0)
    return buf.getvalue()
