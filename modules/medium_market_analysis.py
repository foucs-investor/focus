# modules/medium_market_analysis.py
from datetime import datetime, timedelta
from io import BytesIO
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import requests
import streamlit as st
import yfinance as yf

# 사이드바 라디오 버튼에 표시될 메뉴명
MENU_NAME = "시장분석(중장기)"
KST = ZoneInfo("Asia/Seoul")

# 한국은행 ECOS API 기본 설정 (st.secrets["ECOS_API_KEY"]가 있으면 자동 사용)
ECOS_BASE_URL = "https://ecos.bok.or.kr/api/StatisticSearch"
# M2(광의통화, 평잔, 계절조정계열 / 십억원) - 101Y004 (구계열) 또는 101Y018
ECOS_M2_CANDIDATES = [
    ("101Y004", "M", "BBHA00"),  # 광의통화(M2, 평잔, 계절조정, 십억원)
    ("101Y003", "M", "BBHS00"),  # 광의통화(M2, 평잔, 원계열, 십억원)
    ("101Y004", "M", "BBGA00"),  # M2(말잔, 계절조정)
]

# FRED 한국 M2 월별 시계열 (단위: 원화, 십억원/조원 환산 자동 처리)
FRED_KR_M2_SERIES = [
    "MABMM201KRM189S",  # M2 for Korea, Seasonally Adjusted (National Currency)
    "MYAGM2KRM189N",    # M2 for Korea, Not Seasonally Adjusted
]

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
}


def _get_ecos_api_key() -> str:
    try:
        key = st.secrets.get("ECOS_API_KEY", "")
        if key:
            return str(key).strip()
    except Exception:
        pass
    import os
    return os.environ.get("ECOS_API_KEY", "").strip()


# ==============================================================================
# 1. M2 (광의통화) 월별 시계열 수집 (단위: 조원)
# ==============================================================================
@st.cache_data(ttl=3600, show_spinner=False)
def _fetch_m2_ecos(api_key: str, start_ym: str, end_ym: str) -> pd.Series:
    """한국은행 ECOS API로 M2 월별 시계열 조회 -> 단위: 조원"""
    if not api_key:
        return pd.Series(dtype=float)

    for stat_code, cycle, item_code in ECOS_M2_CANDIDATES:
        url = (
            f"{ECOS_BASE_URL}/{api_key}/json/kr/1/500/"
            f"{stat_code}/{cycle}/{start_ym}/{end_ym}/{item_code}"
        )
        try:
            resp = requests.get(url, headers=HEADERS, timeout=10)
            if resp.status_code != 200:
                continue
            data = resp.json()
            rows = data.get("StatisticSearch", {}).get("row", [])
            if not rows:
                continue

            dates = []
            vals = []
            for r in rows:
                t_str = str(r.get("TIME", "")).strip()
                v_str = str(r.get("DATA_VALUE", "")).replace(",", "").strip()
                if len(t_str) == 6 and v_str:
                    dt = pd.to_datetime(t_str + "01", format="%Y%m%d") + pd.offsets.MonthEnd(0)
                    dates.append(dt)
                    vals.append(float(v_str) / 1000.0)  # 십억원 -> 조원
            if dates:
                s = pd.Series(vals, index=pd.DatetimeIndex(dates), name="M2_조원")
                s = s[~s.index.duplicated(keep="last")].sort_index()
                if len(s) >= 6:
                    return s
        except Exception:
            continue
    return pd.Series(dtype=float)


@st.cache_data(ttl=3600, show_spinner=False)
def _fetch_m2_fred(start_date: str, end_date: str) -> pd.Series:
    """FRED 공개 CSV에서 한국 M2 월별 시계열 조회 -> 단위: 조원"""
    for sid in FRED_KR_M2_SERIES:
        url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={sid}&cosd={start_date}&coed={end_date}"
        try:
            resp = requests.get(url, headers=HEADERS, timeout=12)
            if resp.status_code != 200 or not resp.text.strip():
                continue
            df = pd.read_csv(BytesIO(resp.content))
            if df.shape[1] < 2:
                continue
            d_col, v_col = df.columns[0], df.columns[1]
            df[d_col] = pd.to_datetime(df[d_col], errors="coerce") + pd.offsets.MonthEnd(0)
            df[v_col] = pd.to_numeric(df[v_col], errors="coerce")
            df = df.dropna(subset=[d_col, v_col])
            if df.empty:
                continue

            vals = df[v_col].astype(float)
            # 단위 자동 정규화 -> 조원 (한국 M2는 약 1,000 ~ 5,000조원 수준)
            med = float(vals.median())
            if med > 1e14:       # 원(KRW)
                vals = vals / 1e12
            elif med > 1e11:     # 천원
                vals = vals / 1e9
            elif med > 1e8:      # 백만원
                vals = vals / 1e6
            elif med > 1e5:      # 십억원
                vals = vals / 1e3

            s = pd.Series(vals.values, index=pd.DatetimeIndex(df[d_col]), name="M2_조원")
            s = s[~s.index.duplicated(keep="last")].sort_index()
            if len(s) >= 6:
                return s
        except Exception:
            continue
    return pd.Series(dtype=float)


def _get_m2_series(start_dt: pd.Timestamp, end_dt: pd.Timestamp) -> tuple[pd.Series, str]:
    api_key = _get_ecos_api_key()
    start_ym = start_dt.strftime("%Y%m")
    end_ym = end_dt.strftime("%Y%m")
    if api_key:
        s_ecos = _fetch_m2_ecos(api_key, start_ym, end_ym)
        if not s_ecos.empty:
            return s_ecos, "한국은행 ECOS API (M2)"

    s_fred = _fetch_m2_fred(start_dt.strftime("%Y-%m-%d"), end_dt.strftime("%Y-%m-%d"))
    if not s_fred.empty:
        return s_fred, "FRED (한국 M2 월별 시계열)"

    return pd.Series(dtype=float), "조회 실패"


# ==============================================================================
# 2. KOSPI 시가총액 월별 시계열 수집 (단위: 조원)
# ==============================================================================
@st.cache_data(ttl=3600, show_spinner=False)
def _fetch_kospi_index_monthly(start_str: str, end_str: str) -> pd.Series:
    """FinanceDataReader -> yfinance 순으로 KOSPI 월말 지수 조회"""
    try:
        import FinanceDataReader as fdr

        df = fdr.DataReader("KS11", start_str, end_str)
        if isinstance(df, pd.DataFrame) and not df.empty and "Close" in df.columns:
            df.index = pd.to_datetime(df.index)
            s = pd.to_numeric(df["Close"], errors="coerce").dropna()
            s_m = s.resample("ME").last().dropna()
            if len(s_m) >= 6:
                return s_m
    except Exception:
        pass

    try:
        yf_df = yf.download("^KS11", start=start_str, end=end_str, auto_adjust=True, progress=False)
        if isinstance(yf_df, pd.DataFrame) and not yf_df.empty:
            if isinstance(yf_df.columns, pd.MultiIndex):
                yf_df.columns = yf_df.columns.get_level_values(0)
            yf_df.index = pd.to_datetime(yf_df.index)
            s = pd.to_numeric(yf_df["Close"], errors="coerce").dropna()
            s_m = s.resample("ME").last().dropna()
            if len(s_m) >= 6:
                return s_m
    except Exception:
        pass

    return pd.Series(dtype=float)


@st.cache_data(ttl=3600, show_spinner=False)
def _fetch_kospi_mcap_anchor_krx() -> tuple[float, float] | None:
    """
    최근 기준 KOSPI 전체 시가총액(조원)과 지수(pt) 비율(pt당 조원) 산출 시도.
    pykrx 또는 네이버 증권 현재가 기준 앵커 사용.
    """
    try:
        from pykrx import stock

        today = datetime.now(KST)
        for delta in range(0, 10):
            d_str = (today - timedelta(days=delta)).strftime("%Y%m%d")
            cap_df = stock.get_market_cap_by_ticker(d_str, market="KOSPI")
            idx_df = stock.get_index_ohlcv_by_date(d_str, d_str, "1001")
            if cap_df is not None and not cap_df.empty and idx_df is not None and not idx_df.empty:
                total_mcap_tril = float(cap_df["시가총액"].sum()) / 1e12  # 조원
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
) -> tuple[pd.Series, pd.Series, str]:
    start_str = start_dt.strftime("%Y-%m-%d")
    end_str = (end_dt + timedelta(days=7)).strftime("%Y-%m-%d")
    idx_m = _fetch_kospi_index_monthly(start_str, end_str)
    if idx_m.empty:
        return pd.Series(dtype=float), pd.Series(dtype=float), "KOSPI 지수 조회 실패"

    # KRX 실제 시가총액 앵커 확보 시 사용, 실패 시 근사 환산계수(약 0.85조원/pt, 지수 2,500 ≈ 2,125조원)
    if mcap_per_pt_override and mcap_per_pt_override > 0:
        ratio = mcap_per_pt_override
        src_desc = f"KOSPI 지수 × 사용자 지정 환산계수 ({ratio:.3f}조원/pt)"
    else:
        anchor = _fetch_kospi_mcap_anchor_krx()
        if anchor is not None:
            mcap_tril, idx_pt = anchor
            ratio = mcap_tril / idx_pt
            src_desc = f"KOSPI 지수 × KRX 최근 시총 앵커 ({ratio:.3f}조원/pt)"
        else:
            ratio = 0.85
            src_desc = "KOSPI 지수 × 기본 환산계수 (0.850조원/pt)"

    mcap_m = (idx_m * ratio).rename("KOSPI_시가총액_조원")
    return mcap_m, idx_m.rename("KOSPI_지수"), src_desc


# ==============================================================================
# 3. Plotly 차트 생성 (평균선 점선 + ±1σ 밴드 + 시가총액/M2 보조 차트)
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

    # 1) 상단: 시가총액 / M2 (%)
    fig.add_trace(
        go.Scatter(
            x=df.index,
            y=df["Ratio_pct"],
            mode="lines",
            name="KOSPI 시가총액 / M2 (%)",
            line=dict(color="#38bdf8", width=2.5),
            hovertemplate=(
                "기준월: %{x|%Y-%m}<br>"
                "시총 / M2: <b>%{y:.2f}%</b><extra></extra>"
            ),
        ),
        row=1,
        col=1,
    )

    # 조회 기간 평균선 (점선)
    fig.add_hline(
        y=avg_ratio,
        line=dict(color="#facc15", width=2.0, dash="dash"),
        annotation_text=f"기간 평균: {avg_ratio:.1f}%",
        annotation_position="top right",
        annotation_font=dict(color="#facc15", size=12),
        row=1,
        col=1,
    )

    # ±1 표준편차 영역 (옅은 밴드)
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

    # 기사 언급 장기평균 58% 참고선 (선택)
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

    # 2) 하단: 시가총액(조원) vs M2 통화량(조원)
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

    if "mma_start_date" not in st.session_state:
        st.session_state["mma_start_date"] = default_start
    if "mma_end_date" not in st.session_state:
        st.session_state["mma_end_date"] = now_kst

    col_title, col_ref = st.columns([8, 2])
    with col_title:
        st.markdown("## 🏛️ 시장분석(중장기) — KOSPI 시가총액 / M2 비율")
        st.caption(
            "시가총액을 광의통화(M2)로 나눈 중장기 유동성 대비 증시 밸류에이션 지표입니다. (기본 조회 기간: 10년)"
        )
    with col_ref:
        if st.button("🔄 데이터 새로고침", key="mma_refresh_btn", use_container_width=True):
            st.cache_data.clear()
            st.rerun()

    # 간편 기간 버튼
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

    # 기간 직접 입력 + 옵션
    c_in1, c_in2, c_in3 = st.columns([2.5, 2.5, 5.0])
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

    with st.spinner("KOSPI 시가총액 및 M2 통화량 데이터를 불러오는 중입니다..."):
        m2_s, m2_src = _get_m2_series(start_ts, end_ts)
        mcap_s, idx_s, mcap_src = _get_kospi_mcap_series(start_ts, end_ts)

    if m2_s.empty or mcap_s.empty:
        st.error(
            f"데이터 조회에 실패했습니다. (M2: {m2_src} / KOSPI: {mcap_src})\n\n"
            "한국은행 ECOS API 키(`ECOS_API_KEY`)를 Secrets에 등록하거나 네트워크 연결을 확인해 주세요."
        )
        return

    # 월말 기준으로 병합 (M2는 최근 발표치가 늦을 수 있어 forward-fill 허용)
    combined = pd.DataFrame({
        "KOSPI_지수": idx_s,
        "KOSPI_시가총액_조원": mcap_s,
        "M2_조원": m2_s,
    }).sort_index()
    combined["M2_조원"] = combined["M2_조원"].ffill()
    combined = combined.dropna(subset=["KOSPI_시가총액_조원", "M2_조원"])
    combined = combined.loc[(combined.index >= start_ts) & (combined.index <= end_ts + pd.offsets.MonthEnd(0))]

    if combined.empty or len(combined) < 2:
        st.warning("선택한 기간에 겹치는 데이터가 부족합니다. 기간을 넓혀 주세요.")
        return

    combined["Ratio_pct"] = (combined["KOSPI_시가총액_조원"] / combined["M2_조원"]) * 100.0

    # 핵심 통계
    curr_ratio = float(combined["Ratio_pct"].iloc[-1])
    avg_ratio = float(combined["Ratio_pct"].mean())
    std_ratio = float(combined["Ratio_pct"].std(ddof=0))
    max_ratio = float(combined["Ratio_pct"].max())
    min_ratio = float(combined["Ratio_pct"].min())
    max_dt = combined["Ratio_pct"].idxmax().strftime("%Y-%m")
    min_dt = combined["Ratio_pct"].idxmin().strftime("%Y-%m")
    diff_vs_avg = curr_ratio - avg_ratio
    latest_dt_str = combined.index.max().strftime("%Y-%m")

    # 요약 지표 카드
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

    # 차트 출력
    fig = _build_mcap_m2_chart(
        df=combined,
        avg_ratio=avg_ratio,
        std_ratio=std_ratio,
        show_article_ref=show_article_ref,
    )
    st.plotly_chart(fig, use_container_width=True, key="mma_main_plotly_chart")

    # 하단 데이터 테이블 (접이식)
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