from datetime import datetime, timedelta
import io
import os
import re
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import streamlit as st

try:
    from pykrx import stock
    HAS_PYKRX = True
except Exception:
    HAS_PYKRX = False

try:
    import yfinance as yf
    HAS_YFINANCE = True
except Exception:
    HAS_YFINANCE = False

# ==============================================================================
# 1. 메뉴명 정의 (자동 로더 인식용)
# ==============================================================================
MENU_NAME = "시장분석(장기)"
KST = ZoneInfo("Asia/Seoul")


# ==============================================================================
# 2. 데이터 수집 함수 (KRX 전 종목 일별 상승/하락/보합 종목수)
# ==============================================================================
@st.cache_data(ttl=3600 * 6, show_spinner=False)
def _fetch_index_series(start_str: str, end_str: str, market: str) -> pd.Series:
    """시장 기준지수(KOSPI: 1001, KOSDAQ: 2001) 일별 종가를 조회합니다."""
    if HAS_PYKRX:
        try:
            idx_code = "2001" if market == "KOSDAQ" else "1001"
            df_idx = stock.get_index_ohlcv(start_str, end_str, idx_code)
            if df_idx is not None and not df_idx.empty and "종가" in df_idx.columns:
                s = pd.to_numeric(df_idx["종가"], errors="coerce").dropna()
                s.index = pd.to_datetime(s.index)
                return s.sort_index()
        except Exception:
            pass

    if HAS_YFINANCE:
        try:
            sym = "^KQ11" if market == "KOSDAQ" else "^KS11"
            s_dt = datetime.strptime(start_str, "%Y%m%d")
            e_dt = datetime.strptime(end_str, "%Y%m%d") + timedelta(days=1)
            hist = yf.download(
                sym,
                start=s_dt.strftime("%Y-%m-%d"),
                end=e_dt.strftime("%Y-%m-%d"),
                progress=False,
                auto_adjust=False,
            )
            if hist is not None and not hist.empty and "Close" in hist.columns:
                if isinstance(hist.columns, pd.MultiIndex):
                    hist.columns = hist.columns.get_level_values(0)
                s = pd.to_numeric(hist["Close"], errors="coerce").dropna()
                s.index = pd.to_datetime(s.index).tz_localize(None)
                return s.sort_index()
        except Exception:
            pass

    return pd.Series(dtype=float)


@st.cache_data(ttl=3600 * 6, show_spinner=False)
def _fetch_trading_dates(start_str: str, end_str: str) -> list[str]:
    """조회 기간 내 KRX 거래일(YYYYMMDD) 목록을 반환합니다."""
    s_kospi = _fetch_index_series(start_str, end_str, "KOSPI")
    if not s_kospi.empty:
        return [dt.strftime("%Y%m%d") for dt in s_kospi.index]

    # 폴백: 평일 기준 날짜 생성
    dates = pd.bdate_range(
        start=datetime.strptime(start_str, "%Y%m%d"),
        end=datetime.strptime(end_str, "%Y%m%d"),
    )
    return [dt.strftime("%Y%m%d") for dt in dates]


@st.cache_data(ttl=3600 * 24, show_spinner=False)
def _fetch_single_day_breadth(date_str: str, market: str) -> dict | None:
    """
    단일 거래일(YYYYMMDD)의 상승/하락/보합 종목수를 pykrx로 조회합니다.
    market: "ALL", "KOSPI", "KOSDAQ"
    """
    if not HAS_PYKRX:
        return None
    try:
        df = stock.get_market_ohlcv_by_ticker(date_str, market=market)
        if df is None or df.empty or "등락률" not in df.columns:
            return None

        # 거래량 0(거래정지 등) 제외 여부와 무관하게 등락률이 유효한 상장종목 기준 집계
        chg = pd.to_numeric(df["등락률"], errors="coerce").dropna()
        if chg.empty:
            return None

        adv = int((chg > 0).sum())
        dec = int((chg < 0).sum())
        unch = int((chg == 0).sum())
        total = adv + dec + unch
        if total == 0:
            return None

        return {
            "Date": datetime.strptime(date_str, "%Y%m%d"),
            "ADV": adv,
            "DEC": dec,
            "UNCH": unch,
            "TOTAL": total,
        }
    except Exception:
        return None


def fetch_market_breadth_history(
    start_dt: datetime,
    end_dt: datetime,
    market: str = "ALL",
    progress_bar=None,
    status_placeholder=None,
) -> pd.DataFrame:
    """기간 내 모든 거래일의 상승/하락/보합 종목수 및 등락비율(ADR), AD Line을 계산합니다."""
    start_str = start_dt.strftime("%Y%m%d")
    end_str = end_dt.strftime("%Y%m%d")

    trading_dates = _fetch_trading_dates(start_str, end_str)
    if not trading_dates:
        return pd.DataFrame()

    rows: list[dict] = []
    total_days = len(trading_dates)

    for idx, d_str in enumerate(trading_dates):
        if status_placeholder is not None and (idx % 10 == 0 or idx == total_days - 1):
            status_placeholder.text(
                f"KRX 일별 등락 종목수 수집 중... ({idx + 1}/{total_days} 거래일 · {d_str})"
            )
        if progress_bar is not None:
            progress_bar.progress(min(1.0, (idx + 1) / total_days))

        rec = _fetch_single_day_breadth(d_str, market=market)
        if rec is not None:
            rows.append(rec)

    if not rows:
        return pd.DataFrame()

    df = pd.DataFrame(rows).drop_duplicates("Date").set_index("Date").sort_index()

    # 기준지수 결합
    bench_mkt = "KOSDAQ" if market == "KOSDAQ" else "KOSPI"
    bench_s = _fetch_index_series(start_str, end_str, bench_mkt)
    if not bench_s.empty:
        df["INDEX"] = bench_s.reindex(df.index).ffill()
    else:
        df["INDEX"] = np.nan

    # 핵심 시장 폭(Market Breadth) 파생지표
    df["NET_AD"] = df["ADV"] - df["DEC"]
    df["AD_LINE"] = df["NET_AD"].cumsum()
    df["ADV_PCT"] = (df["ADV"] / df["TOTAL"]) * 100.0
    df["DEC_PCT"] = (df["DEC"] / df["TOTAL"]) * 100.0
    df["ADR_20"] = (
        df["ADV"].rolling(20, min_periods=5).sum()
        / df["DEC"].rolling(20, min_periods=5).sum().replace(0, np.nan)
    ) * 100.0
    df["ADR_60"] = (
        df["ADV"].rolling(60, min_periods=10).sum()
        / df["DEC"].rolling(60, min_periods=10).sum().replace(0, np.nan)
    ) * 100.0
    df["ADV_MA20"] = df["ADV"].rolling(20, min_periods=5).mean()
    df["DEC_MA20"] = df["DEC"].rolling(20, min_periods=5).mean()

    return df


# ==============================================================================
# 3. 엑셀 변환 함수
# ==============================================================================
def to_excel_bytes(df: pd.DataFrame) -> io.BytesIO:
    output = io.BytesIO()
    export_df = df.copy()
    export_df.index = export_df.index.strftime("%Y-%m-%d")
    export_df.index.name = "날짜"
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        export_df.to_excel(writer, sheet_name="일별상승하락종목수")
    output.seek(0)
    return output


# ==============================================================================
# 4. 차트 생성 함수
# ==============================================================================
def build_breadth_charts(df: pd.DataFrame, market_label: str) -> tuple[go.Figure, go.Figure]:
    bench_name = "KOSDAQ" if market_label == "KOSDAQ" else "KOSPI"

    # 차트 1: 상승 vs 하락 종목수 (누적/라인 + 순상승) & ADR
    fig_main = make_subplots(
        rows=3,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.07,
        row_heights=[0.42, 0.30, 0.28],
        subplot_titles=(
            f"일별 상승·하락 종목수 추이 ({market_label})",
            "등락비율 (ADR 20일 · 60일, %)",
            f"AD Line (누적 순상승) vs {bench_name} 지수",
        ),
        specs=[[{"secondary_y": False}], [{"secondary_y": False}], [{"secondary_y": True}]],
    )

    # 일별 상승/하락 종목수 (20일 이동평균 + 원본 연한 막대)
    fig_main.add_trace(
        go.Bar(
            x=df.index,
            y=df["ADV"],
            name="상승 종목수",
            marker_color="rgba(239, 68, 68, 0.35)",
            hovertemplate="날짜: %{x|%Y-%m-%d}<br>상승: %{y:,.0f}종목<extra></extra>",
        ),
        row=1, col=1,
    )
    fig_main.add_trace(
        go.Bar(
            x=df.index,
            y=-df["DEC"],
            name="하락 종목수(-)",
            marker_color="rgba(59, 130, 246, 0.35)",
            customdata=df["DEC"],
            hovertemplate="날짜: %{x|%Y-%m-%d}<br>하락: %{customdata:,.0f}종목<extra></extra>",
        ),
        row=1, col=1,
    )
    fig_main.add_trace(
        go.Scatter(
            x=df.index,
            y=df["ADV_MA20"],
            name="상승(20일 평균)",
            line=dict(color="#ef4444", width=1.8),
        ),
        row=1, col=1,
    )
    fig_main.add_trace(
        go.Scatter(
            x=df.index,
            y=-df["DEC_MA20"],
            name="하락(20일 평균, -)",
            line=dict(color="#3b82f6", width=1.8),
        ),
        row=1, col=1,
    )
    fig_main.add_hline(y=0, line_color="#94a3b8", line_width=1, row=1, col=1)

    # ADR (20일, 60일)
    fig_main.add_trace(
        go.Scatter(
            x=df.index,
            y=df["ADR_20"],
            name="ADR 20일 (%)",
            line=dict(color="#f59e0b", width=1.8),
        ),
        row=2, col=1,
    )
    fig_main.add_trace(
        go.Scatter(
            x=df.index,
            y=df["ADR_60"],
            name="ADR 60일 (%)",
            line=dict(color="#a855f7", width=1.8),
        ),
        row=2, col=1,
    )
    fig_main.add_hline(y=120, line_dash="dash", line_color="#ef4444", annotation_text="과열 (120%)", row=2, col=1)
    fig_main.add_hline(y=100, line_dash="dot", line_color="#94a3b8", row=2, col=1)
    fig_main.add_hline(y=75, line_dash="dash", line_color="#22c55e", annotation_text="침체/저점 (75%)", row=2, col=1)

    # AD Line vs 지수
    fig_main.add_trace(
        go.Scatter(
            x=df.index,
            y=df["AD_LINE"],
            name="AD Line (누적)",
            line=dict(color="#10b981", width=2.0),
        ),
        row=3, col=1, secondary_y=False,
    )
    if df["INDEX"].notna().any():
        fig_main.add_trace(
            go.Scatter(
                x=df.index,
                y=df["INDEX"],
                name=f"{bench_name} 지수",
                line=dict(color="#38bdf8", width=1.8, dash="solid"),
            ),
            row=3, col=1, secondary_y=True,
        )

    fig_main.update_layout(
        height=820,
        barmode="overlay",
        template="plotly_dark",
        hovermode="x unified",
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
        margin=dict(l=40, r=40, t=60, b=30),
    )
    fig_main.update_yaxes(title_text="종목수", row=1, col=1)
    fig_main.update_yaxes(title_text="ADR (%)", row=2, col=1)
    fig_main.update_yaxes(title_text="AD Line", row=3, col=1, secondary_y=False)
    fig_main.update_yaxes(title_text=f"{bench_name} (pt)", row=3, col=1, secondary_y=True, showgrid=False)

    # 차트 2: 월별 평균 상승/하락 비율
    monthly = df.resample("ME")[["ADV", "DEC", "UNCH"]].mean().dropna()
    fig_monthly = go.Figure()
    fig_monthly.add_trace(go.Bar(x=monthly.index, y=monthly["ADV"], name="월평균 상승", marker_color="#ef4444"))
    fig_monthly.add_trace(go.Bar(x=monthly.index, y=monthly["UNCH"], name="월평균 보합", marker_color="#94a3b8"))
    fig_monthly.add_trace(go.Bar(x=monthly.index, y=monthly["DEC"], name="월평균 하락", marker_color="#3b82f6"))
    fig_monthly.update_layout(
        height=380,
        barmode="stack",
        template="plotly_dark",
        hovermode="x unified",
        title="월별 평균 상승 / 보합 / 하락 종목수 분포",
        yaxis_title="평균 종목수",
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
        margin=dict(l=40, r=20, t=60, b=30),
    )

    return fig_main, fig_monthly


# ==============================================================================
# 5. Streamlit 화면 렌더링
# ==============================================================================
def render():
    st.title(f"📈 {MENU_NAME} : 한국 상장기업 일별 상승·하락 종목수")
    st.caption(
        "KRX 상장기업의 일별 상승·하락·보합 종목수와 등락비율(ADR), AD Line(누적 순상승)을 장기 시계열로 분석합니다. "
        "조회 기간은 **최근 3년**이 기본값이며, 자유롭게 수정할 수 있습니다."
    )

    if not HAS_PYKRX:
        st.error("`pykrx` 라이브러리가 설치되어 있지 않습니다. `pip install pykrx` 후 다시 실행해 주세요.")
        return

    now_kst = datetime.now(KST).replace(tzinfo=None)
    default_start = (pd.Timestamp(now_kst) - pd.DateOffset(years=3)).date()
    default_end = now_kst.date()

    with st.expander("⚙️ 조회 기간 및 시장 설정", expanded=True):
        c1, c2, c3, c4 = st.columns([1.4, 1.4, 1.2, 1.0])
        with c1:
            start_date = st.date_input(
                "시작일",
                value=default_start,
                max_value=default_end,
                key="long_term_start_date",
            )
        with c2:
            end_date = st.date_input(
                "종료일",
                value=default_end,
                min_value=start_date,
                max_value=default_end,
                key="long_term_end_date",
            )
        with c3:
            market = st.selectbox(
                "대상 시장",
                options=["ALL", "KOSPI", "KOSDAQ"],
                index=0,
                format_func=lambda x: {"ALL": "전체 (KOSPI + KOSDAQ)", "KOSPI": "KOSPI", "KOSDAQ": "KOSDAQ"}[x],
                key="long_term_market",
            )
        with c4:
            st.write("")
            st.write("")
            run_btn = st.button("🔄 조회 실행", type="primary", use_container_width=True)

    if start_date >= end_date:
        st.warning("시작일은 종료일보다 이전이어야 합니다.")
        return

    query_sig = f"{start_date}_{end_date}_{market}"
    should_fetch = run_btn or ("long_term_breadth_sig" not in st.session_state)

    if should_fetch:
        status_ph = st.empty()
        prog_bar = st.progress(0)
        df_breadth = fetch_market_breadth_history(
            start_dt=datetime.combine(start_date, datetime.min.time()),
            end_dt=datetime.combine(end_date, datetime.min.time()),
            market=market,
            progress_bar=prog_bar,
            status_placeholder=status_ph,
        )
        status_ph.empty()
        prog_bar.empty()
        st.session_state["long_term_breadth_df"] = df_breadth
        st.session_state["long_term_breadth_sig"] = query_sig
        st.session_state["long_term_breadth_market"] = market
    else:
        df_breadth = st.session_state.get("long_term_breadth_df", pd.DataFrame())
        if st.session_state.get("long_term_breadth_sig") != query_sig:
            st.info("기간 또는 시장 설정이 변경되었습니다. **[🔄 조회 실행]** 버튼을 눌러 새로 불러오세요.")

    if df_breadth is None or df_breadth.empty:
        st.warning("조회된 데이터가 없습니다. 기간을 조정하거나 네트워크/KRX 응답 상태를 확인해 주세요.")
        return

    active_market = st.session_state.get("long_term_breadth_market", market)
    latest = df_breadth.iloc[-1]
    latest_date = df_breadth.index[-1].strftime("%Y-%m-%d")

    st.subheader(f"📌 최신 거래일 요약 ({latest_date} · {active_market})")
    m1, m2, m3, m4, m5 = st.columns(5)
    m1.metric("상승 종목수", f"{int(latest['ADV']):,}개", f"{latest['ADV_PCT']:.1f}%")
    m2.metric("하락 종목수", f"{int(latest['DEC']):,}개", f"{latest['DEC_PCT']:.1f}%", delta_color="inverse")
    m3.metric("보합 종목수", f"{int(latest['UNCH']):,}개", f"총 {int(latest['TOTAL']):,}개", delta_color="off")
    m4.metric(
        "순상승 (상승-하락)",
        f"{int(latest['NET_AD']):+,}개",
        f"누적 {int(latest['AD_LINE']):+,}",
    )
    adr20 = latest["ADR_20"]
    adr_status = "과열" if pd.notna(adr20) and adr20 >= 120 else ("침체" if pd.notna(adr20) and adr20 <= 75 else "중립")
    m5.metric(
        "ADR 20일",
        f"{adr20:.1f}%" if pd.notna(adr20) else "N/A",
        adr_status,
        delta_color="off",
    )

    fig_main, fig_monthly = build_breadth_charts(df_breadth, active_market)
    st.plotly_chart(fig_main, use_container_width=True)

    tab1, tab2 = st.tabs(["📊 월별 평균 분포", "📋 일별 데이터 테이블 & 다운로드"])
    with tab1:
        st.plotly_chart(fig_monthly, use_container_width=True)

    with tab2:
        display_df = df_breadth[
            ["ADV", "DEC", "UNCH", "TOTAL", "NET_AD", "AD_LINE", "ADR_20", "ADR_60", "INDEX"]
        ].sort_index(ascending=False).copy()
        display_df.columns = [
            "상승종목수", "하락종목수", "보합종목수", "전체종목수",
            "순상승(상승-하락)", "AD_Line(누적)", "ADR_20일(%)", "ADR_60일(%)", "기준지수",
        ]
        st.download_button(
            label="📥 엑셀 다운로드 (.xlsx)",
            data=to_excel_bytes(display_df),
            file_name=f"market_breadth_{active_market}_{start_date}_{end_date}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        st.dataframe(
            display_df.style.format(
                {
                    "상승종목수": "{:,.0f}",
                    "하락종목수": "{:,.0f}",
                    "보합종목수": "{:,.0f}",
                    "전체종목수": "{:,.0f}",
                    "순상승(상승-하락)": "{:+,.0f}",
                    "AD_Line(누적)": "{:+,.0f}",
                    "ADR_20일(%)": "{:.1f}",
                    "ADR_60일(%)": "{:.1f}",
                    "기준지수": "{:,.2f}",
                },
                na_rep="-",
            ),
            use_container_width=True,
        )


if __name__ == "__main__":
    st.set_page_config(page_title=MENU_NAME, layout="wide")
    render()
