# modules/15_evening_routine.py
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
import hashlib
from io import BytesIO
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import plotly.graph_objects as go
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
    STAGE_1: {"line": "#10b981", "fill": "rgba(16, 185, 129, 0.10)", "short": "1단계 (S1)"},
    STAGE_2: {"line": "#22c55e", "fill": "rgba(34, 197, 94, 0.14)", "short": "2단계 (S2)"},
    STAGE_3: {"line": "#f59e0b", "fill": "rgba(245, 158, 11, 0.12)", "short": "3단계 (S3)"},
    STAGE_4: {"line": "#ef4444", "fill": "rgba(239, 68, 68, 0.12)", "short": "4단계 (S4)"},
    STAGE_NA: {"line": "#94a3b8", "fill": "rgba(148, 163, 184, 0.08)", "short": "N/A"},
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

RRG_PALETTE: list[str] = [
    "#38bdf8",
    "#22c55e",
    "#f97316",
    "#e879f9",
    "#facc15",
    "#f43f5e",
    "#2dd4bf",
    "#a78bfa",
    "#fb7185",
    "#4ade80",
]

RRG_QUADRANT_OPTIONS: list[str] = [
    "전체 사분면",
    "Leading (주도)",
    "Weakening (둔화)",
    "Improving (개선)",
    "Lagging (약세)",
]


def _normalize_market_label(raw_market: str) -> str:
    """시장 구분 문자열 정규화"""
    m = (raw_market or "").strip().upper()
    if "KOSDAQ" in m or m in {"KQ", "KOSDAQ GLOBAL", "코스닥"}:
        return "KOSDAQ"
    if "KOSPI" in m or m in {"KS", "STK", "코스피", "유가증권"}:
        return "KOSPI"
    return "KOSPI"


def _is_kosdaq_market(market: str) -> bool:
    """코스닥 여부 판별"""
    return _normalize_market_label(market) == "KOSDAQ"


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

    code_col = None
    for candidate in ["종목코드", "코드", "code", "symbol", "ticker", "종목번호"]:
        if candidate in cols_map:
            code_col = cols_map[candidate]
            break

    name_col = None
    for candidate in ["종목명", "기업명", "이름", "name", "company", "종목"]:
        if candidate in cols_map:
            name_col = cols_map[candidate]
            break

    market_col = None
    for candidate in ["시장구분", "시장", "market", "소속시장", "거래소"]:
        if candidate in cols_map:
            market_col = cols_map[candidate]
            break

    sector_col = None
    for candidate in ["섹터", "업종", "테마", "sector", "industry", "대분류"]:
        if candidate in cols_map:
            sector_col = cols_map[candidate]
            break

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
    """벤치마크(KOSPI ^KS11, KOSDAQ ^KQ11) 최근 약 3.2년 일봉 종가 조회"""
    end_dt = datetime.now(KST).replace(tzinfo=None)
    start_dt = end_dt - timedelta(days=365 * 3 + 75)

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


@st.cache_data(ttl=1800, show_spinner=False)
def _fetch_stock_daily_close(code: str, market: str) -> pd.Series:
    """개별 종목 최근 약 3.2년 일봉 종가 조회"""
    end_dt = datetime.now(KST).replace(tzinfo=None)
    start_dt = end_dt - timedelta(days=365 * 3 + 75)

    try:
        import FinanceDataReader as fdr

        df_f = fdr.DataReader(code, start_dt.strftime("%Y-%m-%d"))
        if isinstance(df_f, pd.DataFrame) and not df_f.empty and "Close" in df_f.columns:
            df_f.index = pd.to_datetime(df_f.index)
            s = pd.to_numeric(df_f["Close"], errors="coerce").dropna()
            if len(s) >= 30:
                return s.loc[~s.index.duplicated(keep="last")].sort_index()
    except Exception:
        pass

    suffixes = [".KQ", ".KS"] if _is_kosdaq_market(market) else [".KS", ".KQ"]
    for sfx in suffixes:
        try:
            df_y = yf.download(
                f"{code}{sfx}",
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
                    if len(s) >= 30:
                        return s.loc[~s.index.duplicated(keep="last")].sort_index()
        except Exception:
            continue

    return pd.Series(dtype=float)


def _compute_mansfield_rs(s_weekly: pd.Series, bench_daily: pd.Series) -> pd.Series:
    """주봉(W-FRI) 기준 52주 이동평균 대비 Mansfield Relative Strength(%) 계산"""
    s_clean = pd.to_numeric(s_weekly, errors="coerce").ffill().bfill()
    if bench_daily is None or bench_daily.empty:
        return pd.Series(0.0, index=s_weekly.index, dtype=float)

    b_clean = pd.to_numeric(bench_daily, errors="coerce").ffill().bfill()
    bench_weekly = b_clean.resample("W-FRI").last().ffill().bfill().reindex(s_weekly.index).ffill().bfill()

    rs_ratio = (s_clean / bench_weekly.replace(0.0, np.nan)).replace([np.inf, -np.inf], np.nan).ffill().bfill()
    rs_ma52 = rs_ratio.rolling(window=52, min_periods=12).mean()
    mrs = ((rs_ratio / rs_ma52.replace(0.0, np.nan)) - 1.0) * 100.0
    return (
        mrs.replace([np.inf, -np.inf], np.nan)
        .interpolate(method="linear", limit_direction="both")
        .fillna(0.0)
    )


def _classify_stage_sequence(weekly_close: pd.Series, ma30: pd.Series) -> list[str]:
    """
    스탠 와인스타인 4단계 순환 논리에 따른 시계열 단계 판별:
    - 명확한 상승 추세(주가 >= 30주선 & 30주선 기울기 > +0.15%) -> 2단계 (상승 국면)
    - 명확한 하락 추세(주가 < 30주선 & 30주선 기울기 < -0.15%) -> 4단계 (하락 국면)
    - 30주선이 평평해지거나 주가가 30주선 부근에서 횡보하는 구간:
      * 직전 추세가 2단계(상승)였으면 -> 3단계 (천장/횡보)
      * 직전 추세가 4단계(하락)였으면 -> 1단계 (바닥/기초)
    """
    stages: list[str] = []
    closes = weekly_close.to_numpy(dtype=float)
    mas = ma30.to_numpy(dtype=float)
    prev_trend: str | None = None

    for i in range(len(weekly_close)):
        c_val = closes[i]
        m_val = mas[i]
        prev_idx = max(0, i - 4)
        prev_m = mas[prev_idx]

        if not (np.isfinite(c_val) and np.isfinite(m_val) and np.isfinite(prev_m)) or m_val <= 0:
            stages.append(STAGE_NA)
            continue

        ma_slope_pct = ((m_val - prev_m) / prev_m * 100.0) if prev_m > 0 else 0.0

        if c_val >= m_val and ma_slope_pct > 0.15:
            stage = STAGE_2
            prev_trend = "2단계"
        elif c_val < m_val and ma_slope_pct < -0.15:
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


def _build_stage_blocks(weekly_close: pd.Series, stages: list[str]) -> list[dict]:
    """연속된 동일 단계 구간(블록) 목록 생성"""
    blocks: list[dict] = []
    if len(weekly_close) == 0 or not stages:
        return blocks

    start_idx = 0
    cur_stage = stages[0]
    for i in range(1, len(stages)):
        if stages[i] != cur_stage:
            blocks.append({
                "stage": cur_stage,
                "start_idx": start_idx,
                "end_idx": i - 1,
                "start_date": weekly_close.index[start_idx],
                "end_date": weekly_close.index[i - 1],
            })
            start_idx = i
            cur_stage = stages[i]

    blocks.append({
        "stage": cur_stage,
        "start_idx": start_idx,
        "end_idx": len(stages) - 1,
        "start_date": weekly_close.index[start_idx],
        "end_date": weekly_close.index[len(stages) - 1],
    })
    return blocks


def _analyze_single_stock(
    code: str,
    name: str,
    market: str,
    sector: str,
    s_daily: pd.Series,
    kospi_daily: pd.Series,
    kosdaq_daily: pd.Series,
) -> dict | None:
    """개별 종목 주봉 4단계·Mansfield RS·돌파/눌림목 셋업 지표 산출"""
    if s_daily.empty or len(s_daily) < 30:
        return None

    s_weekly_full = s_daily.resample("W-FRI").last().dropna()
    if len(s_weekly_full) < 10:
        return None

    use_kosdaq = _is_kosdaq_market(market)
    bench_daily = kosdaq_daily if use_kosdaq else kospi_daily
    bench_label = "KOSDAQ" if use_kosdaq else "KOSPI"

    ma30_full = s_weekly_full.rolling(window=30, min_periods=10).mean()
    mrs_full = _compute_mansfield_rs(s_weekly_full, bench_daily)
    stage_full = pd.Series(_classify_stage_sequence(s_weekly_full, ma30_full), index=s_weekly_full.index, dtype=str)

    # 주간 수익률 기반 섹터 지수 합성을 위한 시계열 보관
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

    return {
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


def _classify_rrg_quadrant(rs_ratio: float, rs_momentum: float) -> str:
    """RRG 4사분면 명칭 반환"""
    if rs_ratio >= 100.0 and rs_momentum >= 100.0:
        return "Leading (주도)"
    if rs_ratio >= 100.0 and rs_momentum < 100.0:
        return "Weakening (둔화)"
    if rs_ratio < 100.0 and rs_momentum >= 100.0:
        return "Improving (개선)"
    return "Lagging (약세)"


def _compute_sector_rrg_points(
    sector_groups: dict[str, list[dict]],
    kospi_daily: pd.Series,
    kosdaq_daily: pd.Series,
    trail_weeks: int = 8,
) -> list[dict]:
    """
    업로드 종목의 섹터별 주간 수익률 기반 섹터 지수를 구성하고,
    벤치마크 대비 상대강도(RS-Ratio)와 상대강도 변화 모멘텀(RS-Momentum)을 100 기준으로 산출
    """
    bench_k = pd.to_numeric(kospi_daily, errors="coerce").ffill().bfill().resample("W-FRI").last().dropna()
    bench_q = pd.to_numeric(kosdaq_daily, errors="coerce").ffill().bfill().resample("W-FRI").last().dropna()

    if bench_k.empty and bench_q.empty:
        return []

    rrg_list: list[dict] = []
    for sec_name, grp in sector_groups.items():
        if not grp:
            continue

        ret_series_map: dict[str, pd.Series] = {}
        kosdaq_share = np.mean([1.0 if _is_kosdaq_market(it["market"]) else 0.0 for it in grp])

        for idx, it in enumerate(grp):
            wr = it.get("weekly_ret")
            if isinstance(wr, pd.Series) and len(wr) >= 16:
                ret_series_map[f"{it['code']}_{idx}"] = wr

        if not ret_series_map:
            continue

        ret_df = pd.DataFrame(ret_series_map).fillna(0.0).sort_index()
        sec_mean_ret = ret_df.mean(axis=1).clip(-0.35, 0.35)
        sec_index = (1.0 + sec_mean_ret).cumprod() * 100.0

        # 섹터 내 시장 구성에 따라 KOSPI/KOSDAQ 벤치마크 지수 조합
        if not bench_k.empty and not bench_q.empty:
            common_b = bench_k.index.union(bench_q.index).sort_values()
            bk_re = bench_k.reindex(common_b).ffill().bfill()
            bq_re = bench_q.reindex(common_b).ffill().bfill()
            bk_norm = (bk_re / float(bk_re.iloc[0])) * 100.0
            bq_norm = (bq_re / float(bq_re.iloc[0])) * 100.0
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

        # 상대강도(Relative Strength) 및 52주 기준선 대비 RS-Ratio (100 = 시장 수준)
        rs_raw = (s_sec / s_bnch).replace([np.inf, -np.inf], np.nan).ffill().bfill()
        rs_baseline = rs_raw.rolling(window=52, min_periods=12).mean().replace(0.0, np.nan)
        rs_ratio_series = ((rs_raw / rs_baseline) * 100.0).replace([np.inf, -np.inf], np.nan).ffill().fillna(100.0)

        # RS-Ratio의 4주 변화율(ROC)을 100 중심으로 변환한 RS-Momentum
        rs_mom_series = (
            100.0 + ((rs_ratio_series / rs_ratio_series.shift(4).replace(0.0, np.nan)) - 1.0) * 100.0 * 1.5
        ).replace([np.inf, -np.inf], np.nan).ffill().fillna(100.0)

        t_len = min(max(2, trail_weeks + 1), len(rs_ratio_series))
        trail_dates = rs_ratio_series.index[-t_len:]
        trail_x = [float(v) for v in rs_ratio_series.iloc[-t_len:].tolist()]
        trail_y = [float(v) for v in rs_mom_series.iloc[-t_len:].tolist()]

        curr_x = trail_x[-1]
        curr_y = trail_y[-1]
        cnt = len(grp)
        s2_c = sum(1 for x in grp if x["stage"] == STAGE_2)
        s2_pct = (s2_c / cnt * 100.0) if cnt > 0 else 0.0

        rrg_list.append({
            "sector": sec_name,
            "stock_count": cnt,
            "stage2_count": s2_c,
            "stage2_pct": s2_pct,
            "rs_ratio": curr_x,
            "rs_momentum": curr_y,
            "quadrant": _classify_rrg_quadrant(curr_x, curr_y),
            "trail_dates": [d.strftime("%Y-%m-%d") for d in trail_dates],
            "trail_x": trail_x,
            "trail_y": trail_y,
        })

    rrg_list.sort(key=lambda x: (-x["rs_ratio"], -x["rs_momentum"], x["sector"]))
    return rrg_list


def _build_rrg_figure(
    rrg_items: list[dict],
    selected_sectors: list[str],
    trail_weeks: int,
    quadrant_filter: str,
) -> go.Figure:
    """Stage2Stocks RRG 기준 4사분면(Leading/Weakening/Lagging/Improving) 및 전체 섹터 동일 주수 Trail 차트"""
    active_items = [it for it in rrg_items if it["sector"] in selected_sectors] if selected_sectors else rrg_items

    all_x = [100.0]
    all_y = [100.0]
    for it in rrg_items:
        all_x.extend(it["trail_x"])
        all_y.extend(it["trail_y"])

    x_span = max(max(all_x) - 100.0, 100.0 - min(all_x), 2.0)
    y_span = max(max(all_y) - 100.0, 100.0 - min(all_y), 2.0)
    x_min, x_max = 100.0 - x_span * 1.18, 100.0 + x_span * 1.18
    y_min, y_max = 100.0 - y_span * 1.18, 100.0 + y_span * 1.18

    fig = go.Figure()

    fig.add_shape(type="rect", x0=100.0, x1=x_max, y0=100.0, y1=y_max, fillcolor="rgba(34, 197, 94, 0.09)", line_width=0, layer="below")
    fig.add_shape(type="rect", x0=100.0, x1=x_max, y0=y_min, y1=100.0, fillcolor="rgba(245, 158, 11, 0.09)", line_width=0, layer="below")
    fig.add_shape(type="rect", x0=x_min, x1=100.0, y0=y_min, y1=100.0, fillcolor="rgba(239, 68, 68, 0.09)", line_width=0, layer="below")
    fig.add_shape(type="rect", x0=x_min, x1=100.0, y0=100.0, y1=y_max, fillcolor="rgba(56, 189, 248, 0.09)", line_width=0, layer="below")

    fig.add_vline(x=100.0, line=dict(color="#94a3b8", width=1.3, dash="dash"))
    fig.add_hline(y=100.0, line=dict(color="#94a3b8", width=1.3, dash="dash"))

    x_pad = (x_max - x_min) * 0.02
    y_pad = (y_max - y_min) * 0.025
    fig.add_annotation(x=x_max - x_pad, y=y_max - y_pad, text="<b>LEADING (주도)</b>", showarrow=False, xanchor="right", yanchor="top", font=dict(size=11, color="#4ade80"))
    fig.add_annotation(x=x_max - x_pad, y=y_min + y_pad, text="<b>WEAKENING (둔화)</b>", showarrow=False, xanchor="right", yanchor="bottom", font=dict(size=11, color="#fbbf24"))
    fig.add_annotation(x=x_min + x_pad, y=y_min + y_pad, text="<b>LAGGING (약세)</b>", showarrow=False, xanchor="left", yanchor="bottom", font=dict(size=11, color="#f87171"))
    fig.add_annotation(x=x_min + x_pad, y=y_max - y_pad, text="<b>IMPROVING (개선)</b>", showarrow=False, xanchor="left", yanchor="top", font=dict(size=11, color="#38bdf8"))

    for idx, it in enumerate(active_items):
        color = RRG_PALETTE[idx % len(RRG_PALETTE)]
        tx = it["trail_x"]
        ty = it["trail_y"]
        tdates = it["trail_dates"]
        marker_size = max(12, min(30, 12 + it["stage2_pct"] * 0.2))

        if len(tx) >= 2:
            fig.add_trace(
                go.Scatter(
                    x=tx,
                    y=ty,
                    mode="lines+markers",
                    name=f"{it['sector']} ({trail_weeks}주 궤적)",
                    legendgroup=it["sector"],
                    showlegend=False,
                    line=dict(color=color, width=1.8),
                    marker=dict(size=5, color=color, opacity=0.65),
                    customdata=tdates,
                    hovertemplate=(
                        f"<b>{it['sector']}</b> (주봉: %{{customdata}})<br>"
                        "RS-Ratio: %{x:.2f} | RS-Momentum: %{y:.2f}<extra></extra>"
                    ),
                )
            )

        fig.add_trace(
            go.Scatter(
                x=[tx[-1]],
                y=[ty[-1]],
                mode="markers+text",
                name=it["sector"],
                legendgroup=it["sector"],
                showlegend=True,
                text=[it["sector"]],
                textposition="top center",
                textfont=dict(size=10.5, color="#f8fafc"),
                marker=dict(
                    size=marker_size,
                    color=color,
                    line=dict(color="#ffffff", width=1.5),
                ),
                customdata=[[tdates[-1], it["quadrant"], it["stage2_pct"], it["stock_count"], trail_weeks]],
                hovertemplate=(
                    f"<b>{it['sector']}</b> (기준: %{{customdata[0]}} · 궤적 %{{customdata[4]}}주)<br>"
                    "사분면: %{customdata[1]}<br>"
                    "RS-Ratio: %{x:.2f} | RS-Momentum: %{y:.2f}<br>"
                    "2단계 종목 비중: %{customdata[2]:.1f}% (%{customdata[3]}개)<extra></extra>"
                ),
            )
        )

    filter_label = f" · 조건: {quadrant_filter}" if quadrant_filter and quadrant_filter != "전체 사분면" else ""
    fig.update_layout(
        title=dict(
            text=(
                f"<b>섹터 순환매 RRG 차트 (전체 섹터 {trail_weeks}주 궤적 동일 적용{filter_label})</b><br>"
                "<span style='font-size:11.5px; color:#94a3b8;'>"
                "가로축: RS-Ratio (100=52주 상대강도 기준) | 세로축: RS-Momentum (100=상대강도 변화 모멘텀) | 점 크기: 2단계 종목 비중"
                "</span>"
            ),
            font=dict(size=15, color="#f8fafc"),
            x=0.02,
            y=0.96,
        ),
        paper_bgcolor="#0f172a",
        plot_bgcolor="#0f172a",
        height=520,
        margin=dict(l=55, r=25, t=78, b=50),
        legend=dict(
            orientation="h",
            yanchor="bottom",
            y=-0.22,
            xanchor="center",
            x=0.5,
            font=dict(size=10, color="#e2e8f0"),
        ),
        xaxis=dict(
            title=dict(text="RS-Ratio (상대강도 · 100 = 기준)", font=dict(size=11, color="#cbd5e1")),
            range=[x_min, x_max],
            showgrid=True,
            gridcolor="#1e293b",
            tickfont=dict(color="#cbd5e1", size=10),
        ),
        yaxis=dict(
            title=dict(text="RS-Momentum (상대강도 모멘텀 · 100 = 기준)", font=dict(size=11, color="#cbd5e1")),
            range=[y_min, y_max],
            showgrid=True,
            gridcolor="#1e293b",
            tickfont=dict(color="#cbd5e1", size=10),
        ),
    )
    return fig


def _build_stock_chart(item: dict) -> go.Figure:
    """종목 주봉 4단계 구간 + 30주선 + Mansfield RS 차트"""
    s_weekly: pd.Series = item["weekly_close"]
    ma30: pd.Series = item["ma30"]
    mrs: pd.Series = item["mrs"]
    stage_series: pd.Series = item["stage_series"]
    stage_blocks: list[dict] = item["stage_blocks"]

    fig = make_subplots(
        rows=2,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.07,
        row_heights=[0.66, 0.34],
    )

    for blk in stage_blocks:
        st_label = blk["stage"]
        style = STAGE_VISUAL_STYLE.get(st_label, STAGE_VISUAL_STYLE[STAGE_NA])
        x0, x1 = blk["start_date"], blk["end_date"]
        span_weeks = blk["end_idx"] - blk["start_idx"] + 1
        fig.add_vrect(x0=x0, x1=x1, fillcolor=style["fill"], line_width=0, layer="below", row=1, col=1)
        if span_weeks >= 4:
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
        e_idx = min(len(s_weekly) - 1, blk["end_idx"] + 1)
        seg = s_weekly.iloc[s_idx : e_idx + 1]
        if seg.empty:
            continue
        st_label = blk["stage"]
        style = STAGE_VISUAL_STYLE.get(st_label, STAGE_VISUAL_STYLE[STAGE_NA])
        show_leg = st_label not in seen_stages
        seen_stages.add(st_label)
        fig.add_trace(
            go.Scatter(
                x=seg.index,
                y=seg.values,
                mode="lines",
                name=st_label,
                legendgroup=st_label,
                showlegend=show_leg,
                line=dict(color=style["line"], width=2.2),
                customdata=stage_series.iloc[s_idx : e_idx + 1].tolist(),
                hovertemplate="날짜: %{x|%Y-%m-%d}<br>종가: %{y:,.0f}원<br>단계: %{customdata}<extra></extra>",
            ),
            row=1,
            col=1,
        )

    fig.add_trace(
        go.Scatter(
            x=ma30.index,
            y=ma30.values,
            mode="lines",
            name="30주 이동평균선",
            line=dict(color="#f97316", width=2.1, dash="dash"),
            hovertemplate="날짜: %{x|%Y-%m-%d}<br>30주선: %{y:,.0f}원<extra></extra>",
        ),
        row=1,
        col=1,
    )

    mrs_arr = mrs.to_numpy(dtype=float)
    mrs_fin = mrs_arr[np.isfinite(mrs_arr)]
    abs_b = max(abs(float(np.min(mrs_fin))), abs(float(np.max(mrs_fin))), 5.0) if mrs_fin.size > 0 else 15.0
    fig.add_hline(y=0.0, line=dict(color="#38bdf8", width=1.2), row=2, col=1)
    fig.add_trace(
        go.Scatter(
            x=mrs.index,
            y=mrs.values,
            mode="lines",
            name=f"Mansfield RS (vs {item['benchmark']})",
            line=dict(color="#eab308", width=2.0),
            hovertemplate="날짜: %{x|%Y-%m-%d}<br>Mansfield RS: %{y:+.2f}%<extra></extra>",
        ),
        row=2,
        col=1,
    )

    fig.update_layout(
        title=dict(
            text=(
                f"<b>{item['name']}</b> ({item['code']}) · [{item['sector']}]<br>"
                f"<span style='font-size:12px; color:#94a3b8;'>"
                f"{item['stage']} ({item['weeks_in_stage']}주째) | {item['setup_tag']} | "
                f"현재가: {item['curr_price']:,.0f}원 | 30주선 이격: {item['dist_ma30_pct']:+.2f}% | "
                f"Mansfield RS: {item['curr_mrs']:+.2f}%"
                f"</span>"
            ),
            font=dict(size=14, color="#f8fafc"),
            x=0.02,
            y=0.96,
        ),
        paper_bgcolor="#0f172a",
        plot_bgcolor="#0f172a",
        height=440,
        margin=dict(l=52, r=20, t=76, b=38),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1.0, font=dict(size=10, color="#e2e8f0")),
        xaxis=dict(showgrid=True, gridcolor="#1e293b", tickfont=dict(color="#cbd5e1", size=10)),
        xaxis2=dict(tickformat="%Y-%m-%d", tickangle=-25, showgrid=True, gridcolor="#1e293b", tickfont=dict(color="#cbd5e1", size=10)),
        yaxis=dict(title=dict(text="가격 (원)", font=dict(size=10, color="#94a3b8")), showgrid=True, gridcolor="#1e293b", tickformat=",", tickfont=dict(color="#cbd5e1", size=10)),
        yaxis2=dict(title=dict(text="MRS (%)", font=dict(size=10, color="#facc15")), showgrid=True, gridcolor="#1e293b", range=[-abs_b * 1.15, abs_b * 1.15], tickfont=dict(color="#facc15", size=10)),
    )
    return fig


def _extract_clicked_row_index(event) -> int | None:
    """st.dataframe 행 선택 이벤트에서 선택된 행 인덱스 추출"""
    if event is None:
        return None
    selection = getattr(event, "selection", None)
    if selection is None and isinstance(event, dict):
        selection = event.get("selection")
    rows = getattr(selection, "rows", None) if selection is not None else None
    if rows is None and isinstance(selection, dict):
        rows = selection.get("rows")
    if rows:
        return int(rows[0])
    return None


def _run_batch_analysis(universe_df: pd.DataFrame) -> tuple[list[dict], list[str]]:
    """업로드된 전체 상장종목 일괄 분석 실행"""
    total_n = len(universe_df)
    progress_bar = st.progress(0, text=f"벤치마크 및 전체 {total_n:,}개 종목 시세를 조회하는 중입니다...")
    kospi_daily, kosdaq_daily = _fetch_benchmarks_daily()

    analyzed_items: list[dict] = []
    failed_codes: list[str] = []
    completed_cnt = 0

    rows_list = list(universe_df.itertuples(index=False))
    max_workers = min(12, max(2, total_n))

    def _process_row(r):
        s_daily = _fetch_stock_daily_close(r.code, r.market)
        return r, _analyze_single_stock(
            code=r.code,
            name=r.name,
            market=r.market,
            sector=r.sector,
            s_daily=s_daily,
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
    """점검 결과 요약 및 종목별 4단계·RS 데이터를 엑셀(.xlsx)로 변환"""
    rows = [
        {
            "기준일": run_date_str,
            "종목코드": it["code"],
            "종목명": it["name"],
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
        st.markdown("## 🌙 엑셀 기반 10분 저녁 루틴 점검 (보유종목 제외)")
        st.caption(
            f"업로드한 전체 상장종목 일괄 점검: 시장 → 섹터(RRG) → 관심 종목 → 장 마감 요약 | 조회 시각: {run_timestamp}"
        )
    with col_refresh:
        if st.button("🔄 캐시 새로고침", use_container_width=True, key="refresh_evening_routine"):
            st.cache_data.clear()
            st.session_state.pop("routine_batch_cache", None)
            st.rerun()

    uploaded_file = st.file_uploader(
        "전체 상장기업 엑셀 파일 업로드 (.xlsx / .xls) — 필수: 종목코드 또는 종목명 | 선택: 시장구분, 섹터",
        type=["xlsx", "xls"],
        key="evening_routine_excel_uploader",
    )

    if uploaded_file is None:
        st.session_state.pop("routine_batch_cache", None)
        st.info(
            "상장기업 목록 엑셀 파일을 업로드하면 **업로드된 전체 종목**을 대상으로 "
            "**1. 시장 확인 → 2. 섹터 확인(RRG) → 3. 관심 종목 추리기 → 4. 장 마감 요약** 순서로 점검합니다. "
            "(엑셀 컬럼 예시: `종목코드`, `종목명`, `시장구분`, `섹터`)"
        )
        return

    file_bytes = uploaded_file.getvalue()
    file_sig = f"{uploaded_file.name}_{hashlib.md5(file_bytes).hexdigest()}"

    cached_bundle = st.session_state.get("routine_batch_cache")
    if isinstance(cached_bundle, dict) and cached_bundle.get("sig") == file_sig:
        universe_df = cached_bundle["universe_df"]
        analyzed_items = cached_bundle["analyzed_items"]
        failed_codes = cached_bundle["failed_codes"]
    else:
        universe_df, parse_err = _parse_uploaded_excel(file_bytes)
        if parse_err:
            st.error(parse_err)
            return

        analyzed_items, failed_codes = _run_batch_analysis(universe_df)
        st.session_state["routine_batch_cache"] = {
            "sig": file_sig,
            "universe_df": universe_df,
            "analyzed_items": analyzed_items,
            "failed_codes": failed_codes,
        }

    total_n = len(universe_df)
    st.caption(f"업로드 종목: **{total_n:,}개** | 분석 완료: **{len(analyzed_items):,}개** (종목 클릭 시 재분석 없이 해당 차트만 표시)")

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

    tab1, tab2, tab3, tab4 = st.tabs([
        "1️⃣ 시장 확인",
        "2️⃣ 섹터 확인",
        "3️⃣ 관심 종목 추리기",
        "4️⃣ 장 마감 요약",
    ])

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

    # --- 1단계: 시장 확인 ---
    with tab1:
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

    # --- 2단계: 섹터 확인 & RRG ---
    with tab2:
        kospi_daily, kosdaq_daily = _fetch_benchmarks_daily()
        sector_rows: list[dict] = []
        for sec_name, grp in sector_groups.items():
            cnt = len(grp)
            s2_c = sum(1 for x in grp if x["stage"] == STAGE_2)
            s2_pct = s2_c / cnt * 100.0 if cnt > 0 else 0.0
            avg_mrs = float(np.mean([x["curr_mrs"] for x in grp])) if cnt > 0 else 0.0
            avg_mrs_delta_4w = float(np.mean([x["mrs_4w_delta"] for x in grp])) if cnt > 0 else 0.0
            sector_rows.append({
                "섹터": sec_name,
                "종목 수": cnt,
                "2단계 종목 수": s2_c,
                "2단계 비중(%)": round(s2_pct, 1),
                "평균 Mansfield RS(%)": round(avg_mrs, 2),
                "4주 RS 개선폭(%p)": round(avg_mrs_delta_4w, 2),
            })

        sec_df = pd.DataFrame(sector_rows).sort_values(
            by=["2단계 비중(%)", "평균 Mansfield RS(%)", "4주 RS 개선폭(%p)"],
            ascending=[False, False, False],
        )
        top_sectors = sec_df.head(3)["섹터"].tolist() if not sec_df.empty else []
        st.markdown(f"### 자금 유입 상위 섹터: **{', '.join(top_sectors) if top_sectors else '없음'}**")
        st.dataframe(sec_df, use_container_width=True, hide_index=True)

        st.markdown("---")
        st.markdown("### 🔄 섹터 상대순환 그래프 (RRG · Relative Rotation Graph)")
        col_rrg1, col_rrg2, col_rrg3 = st.columns([2.5, 3, 4.5])
        with col_rrg1:
            trail_weeks = st.slider(
                "궤적(Trail) 표시 주수 (전체 섹터 동일 적용)",
                min_value=4,
                max_value=12,
                value=8,
                step=1,
                key="routine_tab2_rrg_trail",
            )
        with col_rrg2:
            quadrant_filter = st.selectbox(
                "RRG 사분면 조건 검색",
                options=RRG_QUADRANT_OPTIONS,
                index=0,
                key="routine_tab2_rrg_quadrant",
            )

        all_rrg_items = _compute_sector_rrg_points(sector_groups, kospi_daily, kosdaq_daily, trail_weeks=trail_weeks)
        quad_matched_items = (
            all_rrg_items
            if quadrant_filter == "전체 사분면"
            else [it for it in all_rrg_items if it["quadrant"] == quadrant_filter]
        )
        quad_sector_names = [it["sector"] for it in quad_matched_items]

        with col_rrg3:
            selected_rrg_sectors = st.multiselect(
                "표시할 섹터 선택 (선택한 사분면 기준 전체 섹터 적용)",
                options=quad_sector_names,
                default=quad_sector_names,
                key="routine_tab2_rrg_sectors",
            )

        if all_rrg_items:
            if not quad_matched_items:
                st.info(f"현재 '{quadrant_filter}' 사분면에 해당하는 섹터가 없습니다.")
            else:
                st.plotly_chart(
                    _build_rrg_figure(
                        all_rrg_items,
                        selected_rrg_sectors,
                        trail_weeks=trail_weeks,
                        quadrant_filter=quadrant_filter,
                    ),
                    use_container_width=True,
                    key="routine_tab2_rrg_chart",
                )
                shown_items = (
                    [it for it in quad_matched_items if it["sector"] in selected_rrg_sectors]
                    if selected_rrg_sectors
                    else quad_matched_items
                )
                rrg_summary_df = pd.DataFrame([
                    {
                        "섹터": it["sector"],
                        "RRG 사분면": it["quadrant"],
                        "RS-Ratio": round(it["rs_ratio"], 2),
                        "RS-Momentum": round(it["rs_momentum"], 2),
                        "2단계 비중(%)": round(it["stage2_pct"], 1),
                        "종목 수": it["stock_count"],
                    }
                    for it in shown_items
                ])
                st.dataframe(rrg_summary_df, use_container_width=True, hide_index=True)
        else:
            st.caption("RRG 산출을 위한 벤치마크 또는 섹터 주봉 데이터가 충분하지 않습니다.")

    # --- 3단계: 관심 종목 추리기 ---
    with tab3:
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

        st.markdown(f"### 관심 종목 후보 ({len(cand_items):,}개) — 표에서 종목을 클릭하면 해당 종목 차트만 표시됩니다")
        if not cand_items:
            st.info("현재 필터 조건에 해당하는 2단계 진입/관찰 후보가 없습니다. 체크박스를 해제해 전체 종목을 확인해 보세요.")
        else:
            cand_df = pd.DataFrame([
                {
                    "종목코드": it["code"],
                    "종목명": it["name"],
                    "섹터": it["sector"],
                    "현재단계": it["stage"],
                    "단계지속(주)": it["weeks_in_stage"],
                    "진입셋업": it["setup_tag"],
                    "현재가(원)": f"{it['curr_price']:,.0f}",
                    "30주선 이격(%)": f"{it['dist_ma30_pct']:+.2f}%",
                    "20주고점 대비(%)": f"{it['dist_high_20w_pct']:+.2f}%",
                    "Mansfield RS(%)": f"{it['curr_mrs']:+.2f}%",
                }
                for it in cand_items
            ])
            tab3_event = st.dataframe(
                cand_df,
                use_container_width=True,
                hide_index=True,
                on_select="rerun",
                selection_mode="single-row",
                key="routine_tab3_table",
            )

            clicked_idx = _extract_clicked_row_index(tab3_event)
            if clicked_idx is not None and 0 <= clicked_idx < len(cand_items):
                picked_item = cand_items[clicked_idx]
                st.plotly_chart(
                    _build_stock_chart(picked_item),
                    use_container_width=True,
                    key=f"routine_tab3_solo_chart_{picked_item['code']}",
                )
            else:
                st.caption("표에서 종목 행을 클릭하면 해당 종목의 차트만 표시됩니다.")

    # --- 4단계: 장 마감 요약 ---
    with tab4:
        entered_s2 = [it for it in analyzed_items if it["entered_stage2"]]
        exited_s2 = [it for it in analyzed_items if it["exited_stage2_bad"]]

        st.markdown("### 오늘의 주요 변화 요약 — 표에서 종목을 클릭하면 해당 종목 차트만 표시됩니다")
        c_left, c_right = st.columns(2)

        with c_left:
            st.markdown(f"#### 🟢 2단계(상승) 신규 편입 ({len(entered_s2):,}개)")
            if entered_s2:
                ent_df = pd.DataFrame([
                    {
                        "종목명": it["name"],
                        "코드": it["code"],
                        "섹터": it["sector"],
                        "직전단계": it["prev_stage"],
                        "현재가(원)": f"{it['curr_price']:,.0f}",
                        "Mansfield RS(%)": f"{it['curr_mrs']:+.2f}%",
                    }
                    for it in entered_s2
                ])
                ent_event = st.dataframe(
                    ent_df,
                    use_container_width=True,
                    hide_index=True,
                    on_select="rerun",
                    selection_mode="single-row",
                    key="routine_tab4_entered_table",
                )
                ent_idx = _extract_clicked_row_index(ent_event)
                if ent_idx is not None and 0 <= ent_idx < len(entered_s2):
                    ent_item = entered_s2[ent_idx]
                    st.plotly_chart(
                        _build_stock_chart(ent_item),
                        use_container_width=True,
                        key=f"routine_tab4_entered_solo_chart_{ent_item['code']}",
                    )
            else:
                st.caption("신규 2단계 진입 종목이 없습니다.")

        with c_right:
            st.markdown(f"#### 🟠 2단계 → 3·4단계 국면 전환 ({len(exited_s2):,}개)")
            if exited_s2:
                ext_df = pd.DataFrame([
                    {
                        "종목명": it["name"],
                        "코드": it["code"],
                        "섹터": it["sector"],
                        "현재단계": it["stage"],
                        "현재가(원)": f"{it['curr_price']:,.0f}",
                        "30주선 이격(%)": f"{it['dist_ma30_pct']:+.2f}%",
                    }
                    for it in exited_s2
                ])
                ext_event = st.dataframe(
                    ext_df,
                    use_container_width=True,
                    hide_index=True,
                    on_select="rerun",
                    selection_mode="single-row",
                    key="routine_tab4_exited_table",
                )
                ext_idx = _extract_clicked_row_index(ext_event)
                if ext_idx is not None and 0 <= ext_idx < len(exited_s2):
                    ext_item = exited_s2[ext_idx]
                    st.plotly_chart(
                        _build_stock_chart(ext_item),
                        use_container_width=True,
                        key=f"routine_tab4_exited_solo_chart_{ext_item['code']}",
                    )
            else:
                st.caption("2단계에서 3·4단계로 전환된 종목이 없습니다.")
