# modules/medium_market_analysis.py
from datetime import datetime, timedelta
from io import BytesIO
import os
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import requests
import streamlit as st
import yfinance as yf

MENU_NAME = "시장분석(중장기)"
KST = ZoneInfo("Asia/Seoul")

ECOS_STAT_SEARCH_URL = "https://ecos.bok.or.kr/api/StatisticSearch"
ECOS_ITEM_LIST_URL = "https://ecos.bok.or.kr/api/StatisticItemList"

# M2(광의통화) 통계표 후보: (통계표코드, 주기, 항목코드1, 항목코드2_또는_None, 설명)
# 출처: [참고]_통계표_및_항목_등_변경내역_001.xlsx (신구 통계표 매핑 / 삭제되는 테이블에 따른 조치)
ECOS_M2_CANDIDATES = [
    ("101Y003", "M", "BBHS00", None, "M2 상품별 구성내역(평잔, 계절조정계열, 십억원)"),
    ("101Y004", "M", "BBHA00", None, "M2 상품별 구성내역(평잔, 원계열, 십억원)"),
    ("101Y001", "M", "BBGS00", None, "M2 상품별 구성내역(말잔, 계절조정계열, 십억원)"),
    ("101Y002", "M", "BBGA00", None, "M2 상품별 구성내역(말잔, 원계열, 십억원)"),
    # 구 통계표(010Y002 주요 통화금융지표) 폴백 후보
    ("010Y002", "M", "AAAA1K", None, "구계열 주요통화금융지표 계절조정 M2(평잔, 십억원)"),
    ("010Y002", "M", "AAAA18", None, "구계열 주요통화금융지표 M2(평잔, 원계열, 십억원)"),
    ("010Y002", "M", "AAAA1J", None, "구계열 주요통화금융지표 계절조정 M2(말잔, 십억원)"),
    ("010Y002", "M", "AAAA17", None, "구계열 주요통화금융지표 M2(말잔, 원계열, 십억원)"),
]

M2_SERIES_PRESETS = {
    "자동 (평잔 계절조정 우선)": None,
    "평잔 계절조정 (101Y003 / BBHS00)": ("101Y003", "M", "BBHS00", None, "M2 평잔 계절조정"),
    "평잔 원계열 (101Y004 / BBHA00)": ("101Y004", "M", "BBHA00", None, "M2 평잔 원계열"),
    "말잔 계절조정 (101Y001 / BBGS00)": ("101Y001", "M", "BBGS00", None, "M2 말잔 계절조정"),
    "말잔 원계열 (101Y002 / BBGA00)": ("101Y002", "M", "BBGA00", None, "M2 말잔 원계열"),
}

FRED_KR_M2_SERIES = [
    "MABMM201KRM189S",
    "MYAGM2KRM189N",
]

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
}


def _get_ecos_api_key() -> tuple[str, str]:
    """Secrets(`st.secrets["ECOS_API_KEY"]`) 또는 환경변수에서 한국은행 API 키 조회"""
    try:
        if "ECOS_API_KEY" in st.secrets:
            raw = st.secrets["ECOS_API_KEY"]
            if raw is not None and str(raw).strip():
                return str(raw).strip(), "Secrets (`ECOS_API_KEY`)"
    except Exception as e:
        return "", f"Secrets 읽기 오류 ({e})"

    env_key = os.environ.get("ECOS_API_KEY", "").strip()
    if env_key:
        return env_key, "환경변수 (`ECOS_API_KEY`)"

    return "", "미등록"


def _parse_ecos_rows_to_series(rows: list[dict]) -> pd.Series:
    dates = []
    vals = []
    for r in rows:
        t_str = str(r.get("TIME", "")).strip()
        v_str = str(r.get("DATA_VALUE", "")).replace(",", "").strip()
        if len(t_str) == 6 and v_str:
            try:
                dt = pd.to_datetime(t_str + "01", format="%Y%m%d") + pd.offsets.MonthEnd(0)
                vals.append(float(v_str) / 1000.0)  # 십억원 -> 조원
                dates.append(dt)
            except ValueError:
                continue
    if not dates:
        return pd.Series(dtype=float)
    s = pd.Series(vals, index=pd.DatetimeIndex(dates), name="M2_조원")
    return s[~s.index.duplicated(keep="last")].sort_index()


# ==============================================================================
# 1. M2 (광의통화) 월별 시계열 수집 (단위: 조원)
# ==============================================================================
@st.cache_data(ttl=86400, show_spinner=False)
def _fetch_ecos_item_codes(api_key: str, stat_code: str) -> list[str]:
    """ECOS StatisticItemList로 통계표의 실제 ITEM_CODE 목록 조회"""
    url = f"{ECOS_ITEM_LIST_URL}/{api_key}/json/kr/1/200/{stat_code}"
    try:
        resp = requests.get(url, headers=HEADERS, timeout=15)
        if resp.status_code != 200:
            return []
        data = resp.json()
        rows = data.get("StatisticItemList", {}).get("row", [])
        codes: list[str] = []
        for r in rows:
            code = str(r.get("ITEM_CODE", "")).strip()
            name = str(r.get("ITEM_NAME", "")).strip()
            if code and ("M2" in name.upper() or "광의통화" in name or code.startswith(("BB", "AA", "1"))):
                if code not in codes:
                    codes.append(code)
        return codes[:8]
    except Exception:
        return []


def _request_ecos_search(
    api_key: str,
    stat_code: str,
    cycle: str,
    start_ym: str,
    end_ym: str,
    item_path: str,
) -> tuple[pd.Series, str]:
    url = (
        f"{ECOS_STAT_SEARCH_URL}/{api_key}/json/kr/1/1000/"
        f"{stat_code}/{cycle}/{start_ym}/{end_ym}/{item_path}"
    )
    resp = requests.get(url, headers=HEADERS, timeout=20)
    if resp.status_code != 200:
        return pd.Series(dtype=float), f"HTTP {resp.status_code}"
    data = resp.json()
    if "StatisticSearch" in data:
        rows = data["StatisticSearch"].get("row", [])
        s = _parse_ecos_rows_to_series(rows)
        if len(s) >= 2:
            return s, f"OK ({len(s)}개월)"
        return pd.Series(dtype=float), f"행 부족 ({len(rows)}행)"
    if "RESULT" in data:
        res = data["RESULT"]
        return pd.Series(dtype=float), f"{res.get('CODE', '')}: {res.get('MESSAGE', '')}"
    return pd.Series(dtype=float), f"알 수 없는 응답: {str(data)[:100]}"


@st.cache_data(ttl=1800, show_spinner=False)
def _fetch_m2_ecos(
    api_key: str,
    start_ym: str,
    end_ym: str,
    preferred_candidate: tuple[str, str, str, str | None, str] | None = None,
) -> tuple[pd.Series, list[str]]:
    """한국은행 ECOS API로 M2 월별 시계열 조회 (항목 자동 탐색 + 와일드카드 폴백)"""
    logs: list[str] = []
    if not api_key:
        return pd.Series(dtype=float), ["ECOS API 키가 비어 있습니다."]

    candidates = (
        [preferred_candidate] + [c for c in ECOS_M2_CANDIDATES if c != preferred_candidate]
        if preferred_candidate is not None
        else list(ECOS_M2_CANDIDATES)
    )

    for stat_code, cycle, item1, item2, desc in candidates:
        paths_to_try: list[tuple[str, str]] = []
        if item2:
            paths_to_try.append((f"{item1}/{item2}", "고정 item1/item2"))
            paths_to_try.append((f"{item1}/{item2}/?", "item3 와일드카드"))
        else:
            paths_to_try.append((item1, "고정 item1"))
            paths_to_try.append((f"{item1}/?", "item2 와일드카드"))
            paths_to_try.append((f"{item1}/?/?" , "item2/item3 와일드카드"))

        matched = False
        for path, mode in paths_to_try:
            try:
                s, status = _request_ecos_search(api_key, stat_code, cycle, start_ym, end_ym, path)
                if not s.empty:
                    matched = True
                    return s, [f"[{desc} | {mode} | {path}] {status}"]
                logs.append(f"[{desc} | {mode}] {status}")
            except Exception as e:
                logs.append(f"[{desc} | {mode}] 예외: {e}")

        if not matched and stat_code.startswith("101Y"):
            discovered = _fetch_ecos_item_codes(api_key, stat_code)
            for code in discovered:
                for path in (code, f"{code}/?"):
                    try:
                        s, status = _request_ecos_search(api_key, stat_code, cycle, start_ym, end_ym, path)
                        if not s.empty:
                            return s, [f"[{desc} | 자동탐색 {path}] {status}"]
                    except Exception:
                        pass
            if discovered:
                logs.append(f"[{stat_code}] 자동탐색 코드 시도 완료: {discovered}")

    return pd.Series(dtype=float), logs


@st.cache_data(ttl=1800, show_spinner=False)
def _fetch_m2_fred(start_date: str, end_date: str) -> tuple[pd.Series, list[str]]:
    """FRED 공개 CSV에서 한국 M2 월별 시계열 조회 (타임아웃 확대 + 재시도)"""
    logs: list[str] = []
    for sid in FRED_KR_M2_SERIES:
        url = (
            f"https://fred.stlouisfed.org/graph/fredgraph.csv"
            f"?id={sid}&cosd={start_date}&coed={end_date}"
        )
        for attempt in range(1, 3):
            try:
                resp = requests.get(url, headers=HEADERS, timeout=(10, 30))
                if resp.status_code != 200 or not resp.text.strip():
                    logs.append(f"[FRED {sid} #{attempt}] HTTP {resp.status_code}")
                    break
                df = pd.read_csv(BytesIO(resp.content))
                if df.shape[1] < 2:
                    logs.append(f"[FRED {sid} #{attempt}] 컬럼 부족")
                    break
                d_col, v_col = df.columns[0], df.columns[1]
                df[d_col] = pd.to_datetime(df[d_col], errors="coerce") + pd.offsets.MonthEnd(0)
                df[v_col] = pd.to_numeric(df[v_col], errors="coerce")
                df = df.dropna(subset=[d_col, v_col])
                if df.empty:
                    logs.append(f"[FRED {sid} #{attempt}] 유효 숫자 데이터 없음")
                    break

                vals = df[v_col].astype(float)
                med = float(vals.median())
                if med > 1e14:
                    vals = vals / 1e12
                elif med > 1e11:
                    vals = vals / 1e9
                elif med > 1e8:
                    vals = vals / 1e6
                elif med > 1e5:
                    vals = vals / 1e3

                s = pd.Series(vals.values, index=pd.DatetimeIndex(df[d_col]), name="M2_조원")
                s = s[~s.index.duplicated(keep="last")].sort_index()
                if len(s) >= 2:
                    return s, [f"[FRED {sid}] {len(s)}개월 조회 성공"]
                logs.append(f"[FRED {sid} #{attempt}] 데이터 부족 ({len(s)}개월)")
                break
            except Exception as e:
                logs.append(f"[FRED {sid} #{attempt}] 예외: {e}")

    return pd.Series(dtype=float), logs


def _get_m2_series(
    start_dt: pd.Timestamp,
    end_dt: pd.Timestamp,
    preferred_candidate: tuple[str, str, str, str | None, str] | None = None,
) -> tuple[pd.Series, str, list[str]]:
    api_key, key_source = _get_ecos_api_key()
    start_ym = start_dt.strftime("%Y%m")
    end_ym = end_dt.strftime("%Y%m")
    all_logs: list[str] = [f"키 소스: {key_source} (길이: {len(api_key)}자)"]

    if api_key:
        s_ecos, ecos_logs = _fetch_m2_ecos(api_key, start_ym, end_ym, preferred_candidate)
        all_logs.extend(ecos_logs)
        if not s_ecos.empty:
            return s_ecos, f"한국은행 ECOS API ({key_source})", all_logs

    s_fred, fred_logs = _fetch_m2_fred(start_dt.strftime("%Y-%m-%d"), end_dt.strftime("%Y-%m-%d"))
    all_logs.extend(fred_logs)
    if not s_fred.empty:
        return s_fred, "FRED 한국 M2 (ECOS 폴백)", all_logs

    return pd.Series(dtype=float), "조회 실패", all_logs


# ==============================================================================
# 2. KOSPI 시가총액 월별 시계열 수집 (단위: 조원)
# ==============================================================================
@st.cache_data(ttl=1800, show_spinner=False)
def _fetch_kospi_index_monthly(start_str: str, end_str: str) -> tuple[pd.Series, list[str]]:
    """FinanceDataReader -> yfinance 순으로 KOSPI 월말 지수 조회"""
    logs: list[str] = []
    try:
        import FinanceDataReader as fdr

        df = fdr.DataReader("KS11", start_str, end_str)
        if isinstance(df, pd.DataFrame) and not df.empty and "Close" in df.columns:
            df.index = pd.to_datetime(df.index)
            s = pd.to_numeric(df["Close"], errors="coerce").dropna()
            s_m = s.resample("ME").last().dropna()
            if len(s_m) >= 2:
                return s_m, [f"[FDR KS11] {len(s_m)}개월 조회 성공"]
        logs.append("[FDR KS11] 데이터 비어 있음")
    except Exception as e:
        logs.append(f"[FDR KS11] 예외: {e}")

    try:
        yf_df = yf.download("^KS11", start=start_str, end=end_str, auto_adjust=True, progress=False)
        if isinstance(yf_df, pd.DataFrame) and not yf_df.empty:
            if isinstance(yf_df.columns, pd.MultiIndex):
                yf_df.columns = yf_df.columns.get_level_values(0)
            yf_df.index = pd.to_datetime(yf_df.index)
            s = pd.to_numeric(yf_df["Close"], errors="coerce").dropna()
            s_m = s.resample("ME").last().dropna()
            if len(s_m) >= 2:
                return s_m, [f"[yfinance ^KS11] {len(s_m)}개월 조회 성공"]
        logs.append("[yfinance ^KS11] 데이터 비어 있음")
    except Exception as e:
        logs.append(f"[yfinance ^KS11] 예외: {e}")

    return pd.Series(dtype=float), logs


@st.cache_data(ttl=1800, show_spinner=False)
def _fetch_kospi_mcap_anchor_krx() -> tuple[float, float] | None:
    try:
        from pykrx import stock

        today = datetime.now(KST)
        for delta in range(0, 10):
            d_str = (today - timedelta(days=delta)).strftime("%Y%m%d")
            cap_df = stock.get_market_cap_by_ticker(d_str, market="KOSPI")
            idx_df = stock.get_index_ohlcv_by_date(d_str, d_str, "1001")
            if cap_df is not None and not cap_df.empty and idx_df is not None and not idx_df.empty:
                total_mcap_tril = float(cap_df["시가총액"].sum()) / 1e12
                idx_close = float(idx_df["종가"].iloc[-1])
                if total_mcap_tril > 500 and idx_close > 500:
                    return total_mcap_tril, idx_close
    except Exception:
        pass
    return None


def _get_kospi_mcap_series(
    start_dt: pd.Timestamp,
    end_dt: pd.Timestamp,
    mcap_per_pt_override: float | None = None,
) -> tuple[pd.Series, pd.Series, str, list[str]]:
    start_str = start_dt.strftime("%Y-%m-%d")
    end_str = (end_dt + timedelta(days=7)).strftime("%Y-%m-%d")
    idx_m, idx_logs = _fetch_kospi_index_monthly(start_str, end_str)
    if idx_m.empty:
        return pd.Series(dtype=float), pd.Series(dtype=float), "KOSPI 지수 조회 실패", idx_logs

    if mcap_per_pt_override and mcap_per_pt_override > 0:
        ratio = mcap_per_pt_override
        src_desc = f"KOSPI 지수 × 사용자 환산계수 ({ratio:.3f}조원/pt)"
    else:
        anchor = _fetch_kospi_mcap_anchor_krx()
        if anchor is not None:
            mcap_tril, idx_pt = anchor
            ratio = mcap_tril / idx_pt
            src_desc = f"KOSPI 지수 × KRX 시총 앵커 ({ratio:.3f}조원/pt)"
        else:
            ratio = 0.85
            src_desc = "KOSPI 지수 × 기본 환산계수 (0.850조원/pt)"

    mcap_m = (idx_m * ratio).rename("KOSPI_시가총액_조원")
    return mcap_m, idx_m.rename("KOSPI_지수"), src_desc, idx_logs


# ==============================================================================
# 3. Plotly 차트 생성 (평균선 점선)
# ==============================================================================
def _build_mcap_m2_chart(
    df: pd.DataFrame,
    avg_ratio: float,
    std_ratio: float,
    show_article_ref: bool = True,
) -> go.Figure:
    fig = make_subplots(
        rows=2,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.08,
        row_heights=[0.62, 0.38],
        specs=[[{"secondary_y": False}], [{"secondary_y": True}]],
    )

    fig.add_trace(
        go.Scatter(
            x=df.index,
            y=df["Ratio_pct"],
            mode="lines",
            name="KOSPI 시가총액 / M2 (%)",
            line=dict(color="#38bdf8", width=2.5),
            hovertemplate="기준월: %{x|%Y-%m}<br>시총 / M2: <b>%{y:.2f}%</b><extra></extra>",
        ),
        row=1,
        col=1,
    )

    fig.add_hline(
        y=avg_ratio,
        line=dict(color="#facc15", width=2.0, dash="dash"),
        annotation_text=f"기간 평균: {avg_ratio:.1f}%",
        annotation_position="top right",
        annotation_font=dict(color="#facc15", size=12),
        row=1,
        col=1,
    )

    upper_1s = avg_ratio + std_ratio
    lower_1s = max(0.0, avg_ratio - std_ratio)
    fig.add_hrect(
        y0=lower_1s,
        y1=upper_1s,
        fillcolor="rgba(250, 204, 21, 0.08)",
        line_width=0,
        row=1,
        col=1,
    )

    if show_article_ref:
        fig.add_hline(
            y=58.0,
            line=dict(color="#f97316", width=1.4, dash="dot"),
            annotation_text="기사 참고 (2005~2025 평균: 58%)",
            annotation_position="bottom right",
            annotation_font=dict(color="#fb923c", size=10.5),
            row=1,
            col=1,
        )

    fig.add_trace(
        go.Scatter(
            x=df.index,
            y=df["KOSPI_시가총액_조원"],
            mode="lines",
            name="KOSPI 시가총액 (조원)",
            line=dict(color="#22c55e", width=2.0),
            hovertemplate="기준월: %{x|%Y-%m}<br>시가총액: %{y:,.1f}조원<extra></extra>",
        ),
        row=2,
        col=1,
        secondary_y=False,
    )
    fig.add_trace(
        go.Scatter(
            x=df.index,
            y=df["M2_조원"],
            mode="lines",
            name="M2 광의통화 (조원, 우측축)",
            line=dict(color="#e879f9", width=2.0, dash="dot"),
            hovertemplate="기준월: %{x|%Y-%m}<br>M2 통화량: %{y:,.1f}조원<extra></extra>",
        ),
        row=2,
        col=1,
        secondary_y=True,
    )

    fig.update_yaxes(
        title_text="시가총액 / M2 (%)",
        ticksuffix="%",
        gridcolor="#1e293b",
        tickfont=dict(color="#cbd5e1", size=10.5),
        row=1,
        col=1,
    )
    fig.update_yaxes(
        title_text="시가총액 (조원)",
        tickformat=",",
        gridcolor="#1e293b",
        tickfont=dict(color="#86efac", size=10),
        row=2,
        col=1,
        secondary_y=False,
    )
    fig.update_yaxes(
        title_text="M2 (조원)",
        tickformat=",",
        showgrid=False,
        tickfont=dict(color="#f0abfc", size=10),
        row=2,
        col=1,
        secondary_y=True,
    )
    fig.update_xaxes(
        tickformat="%Y-%m",
        gridcolor="#1e293b",
        tickfont=dict(color="#cbd5e1", size=10.5),
        row=2,
        col=1,
    )

    fig.update_layout(
        title=dict(
            text="<b>KOSPI 시가총액 / M2 비율 추이</b> (노란 점선 = 조회 기간 평균선)",
            font=dict(size=16, color="#f8fafc"),
            x=0.02,
            y=0.97,
        ),
        paper_bgcolor="#0f172a",
        plot_bgcolor="#0f172a",
        height=640,
        margin=dict(l=60, r=60, t=70, b=46),
        legend=dict(
            orientation="h",
            yanchor="bottom",
            y=1.01,
            xanchor="right",
            x=1.0,
            font=dict(size=11, color="#e2e8f0"),
        ),
        hovermode="x unified",
    )
    return fig


# ==============================================================================
# 4. 메인 렌더링
# ==============================================================================
def render():
    now_kst = datetime.now(KST).date()
    default_start = now_kst - timedelta(days=365 * 10)
    _, key_source = _get_ecos_api_key()

    if "mma_start_date" not in st.session_state:
        st.session_state["mma_start_date"] = default_start
    if "mma_end_date" not in st.session_state:
        st.session_state["mma_end_date"] = now_kst

    col_title, col_ref = st.columns([8, 2])
    with col_title:
        st.markdown("## 🏛️ 시장분석(중장기) — KOSPI 시가총액 / M2 비율")
        st.caption(
            f"시가총액을 광의통화(M2)로 나눈 중장기 유동성 대비 증시 밸류에이션 지표입니다. "
            f"(기본 조회 기간: 10년 | 키 상태: **{key_source}**)"
        )
    with col_ref:
        if st.button("🔄 데이터 새로고침", key="mma_refresh_btn", use_container_width=True):
            st.cache_data.clear()
            st.rerun()

    q_cols = st.columns([1.1, 1.1, 1.1, 1.8, 4.9])
    with q_cols[0]:
        if st.button("최근 5년", use_container_width=True, key="mma_q5"):
            st.session_state["mma_start_date"] = now_kst - timedelta(days=365 * 5)
            st.session_state["mma_end_date"] = now_kst
            st.rerun()
    with q_cols[1]:
        if st.button("최근 10년 (기본)", use_container_width=True, key="mma_q10"):
            st.session_state["mma_start_date"] = now_kst - timedelta(days=365 * 10)
            st.session_state["mma_end_date"] = now_kst
            st.rerun()
    with q_cols[2]:
        if st.button("최근 20년", use_container_width=True, key="mma_q20"):
            st.session_state["mma_start_date"] = now_kst - timedelta(days=365 * 20)
            st.session_state["mma_end_date"] = now_kst
            st.rerun()
    with q_cols[3]:
        if st.button("2005~2025 (기사 기준)", use_container_width=True, key="mma_q_art"):
            st.session_state["mma_start_date"] = datetime(2005, 1, 1).date()
            st.session_state["mma_end_date"] = datetime(2025, 12, 31).date()
            st.rerun()

    c_in1, c_in2, c_in3, c_in4 = st.columns([2.0, 2.0, 3.0, 3.0])
    with c_in1:
        start_date = st.date_input(
            "시작일",
            value=st.session_state["mma_start_date"],
            key="mma_start_date_input",
        )
    with c_in2:
        end_date = st.date_input(
            "종료일",
            value=st.session_state["mma_end_date"],
            key="mma_end_date_input",
        )
    with c_in3:
        m2_preset_label = st.selectbox(
            "ECOS M2 계열",
            options=list(M2_SERIES_PRESETS.keys()),
            index=0,
            key="mma_m2_preset",
        )
    with c_in4:
        st.markdown("<div style='height:28px;'></div>", unsafe_allow_html=True)
        show_article_ref = st.checkbox(
            "기사 참고선(2005~2025 장기평균 58%) 함께 표시",
            value=True,
            key="mma_show_ref_58",
        )

    st.session_state["mma_start_date"] = start_date
    st.session_state["mma_end_date"] = end_date

    if start_date >= end_date:
        st.error("시작일은 종료일보다 이전 날짜여야 합니다.")
        return

    start_ts = pd.Timestamp(start_date)
    end_ts = pd.Timestamp(end_date)
    preferred_candidate = M2_SERIES_PRESETS[m2_preset_label]

    with st.spinner("KOSPI 시가총액 및 M2 통화량 데이터를 불러오는 중입니다..."):
        m2_s, m2_src, m2_logs = _get_m2_series(start_ts, end_ts, preferred_candidate)
        mcap_s, idx_s, mcap_src, mcap_logs = _get_kospi_mcap_series(start_ts, end_ts)

    if m2_s.empty or mcap_s.empty:
        st.error(f"데이터 조회에 실패했습니다. (M2: {m2_src} / KOSPI: {mcap_src})")
        with st.expander("🔍 상세 진단 로그 보기", expanded=True):
            st.markdown("**[M2 조회 로그]**")
            for line in m2_logs:
                st.code(line, language="text")
            st.markdown("**[KOSPI 조회 로그]**")
            for line in mcap_logs:
                st.code(line, language="text")
        return

    combined = pd.DataFrame({
        "KOSPI_지수": idx_s,
        "KOSPI_시가총액_조원": mcap_s,
        "M2_조원": m2_s,
    }).sort_index()
    combined["M2_조원"] = combined["M2_조원"].ffill()
    combined = combined.dropna(subset=["KOSPI_시가총액_조원", "M2_조원"])
    combined = combined.loc[
        (combined.index >= start_ts) & (combined.index <= end_ts + pd.offsets.MonthEnd(0))
    ]

    if combined.empty or len(combined) < 2:
        st.warning("선택한 기간에 겹치는 데이터가 부족합니다. 기간을 넓혀 주세요.")
        return

    combined["Ratio_pct"] = (combined["KOSPI_시가총액_조원"] / combined["M2_조원"]) * 100.0

    curr_ratio = float(combined["Ratio_pct"].iloc[-1])
    avg_ratio = float(combined["Ratio_pct"].mean())
    std_ratio = float(combined["Ratio_pct"].std(ddof=0))
    max_ratio = float(combined["Ratio_pct"].max())
    min_ratio = float(combined["Ratio_pct"].min())
    max_dt = combined["Ratio_pct"].idxmax().strftime("%Y-%m")
    min_dt = combined["Ratio_pct"].idxmin().strftime("%Y-%m")
    diff_vs_avg = curr_ratio - avg_ratio
    latest_dt_str = combined.index.max().strftime("%Y-%m")

    m1, m2, m3, m4 = st.columns(4)
    m1.metric(
        label=f"현재 시총/M2 ({latest_dt_str})",
        value=f"{curr_ratio:.1f}%",
        delta=f"기간 평균 대비 {diff_vs_avg:+.1f}%p",
        delta_color="inverse" if diff_vs_avg > 0 else "normal",
    )
    m2.metric(
        label="조회 기간 평균 (점선)",
        value=f"{avg_ratio:.1f}%",
        help="차트에 노란색 점선으로 표시되는 평균값입니다.",
    )
    m3.metric(
        label=f"기간 최고 ({max_dt})",
        value=f"{max_ratio:.1f}%",
    )
    m4.metric(
        label=f"기간 최저 ({min_dt})",
        value=f"{min_ratio:.1f}%",
    )

    st.caption(
        f"데이터 출처: **{mcap_src}**  |  **{m2_src}**  |  "
        f"표본 수: **{len(combined)}개월** ({combined.index.min().strftime('%Y-%m')} ~ {latest_dt_str})"
    )

    fig = _build_mcap_m2_chart(
        df=combined,
        avg_ratio=avg_ratio,
        std_ratio=std_ratio,
        show_article_ref=show_article_ref,
    )
    st.plotly_chart(fig, use_container_width=True, key="mma_main_plotly_chart")

    with st.expander("📋 월별 상세 데이터 보기"):
        disp_df = combined.copy().sort_index(ascending=False)
        disp_df.index = disp_df.index.strftime("%Y-%m")
        disp_df = disp_df.rename(
            columns={
                "KOSPI_지수": "KOSPI 지수(pt)",
                "KOSPI_시가총액_조원": "KOSPI 시가총액(조원)",
                "M2_조원": "M2 광의통화(조원)",
                "Ratio_pct": "시총/M2 비율(%)",
            }
        )
        disp_df["평균 대비(%p)"] = disp_df["시총/M2 비율(%)"] - avg_ratio
        st.dataframe(
            disp_df.style.format(
                {
                    "KOSPI 지수(pt)": "{:,.2f}",
                    "KOSPI 시가총액(조원)": "{:,.1f}",
                    "M2 광의통화(조원)": "{:,.1f}",
                    "시총/M2 비율(%)": "{:.2f}%",
                    "평균 대비(%p)": "{:+.2f}%p",
                }
            ),
            use_container_width=True,
        )
