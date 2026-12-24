"""
tape_reader.py
스탠 와인스타인(Stan Weinstein) 4단계 사이클 & 블라인드 테이프 읽기(Bar Replay) 훈련 모듈
Streamlit 대시보드(focus-investor.streamlit.app) 연동용
"""

import streamlit as st
import pandas as pd
import numpy as np
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from datetime import datetime, timedelta

try:
    import yfinance as yf
    HAS_YF = True
except ImportError:
    HAS_YF = False

try:
    import FinanceDataReader as fdr
    HAS_FDR = True
except ImportError:
    HAS_FDR = False


MENU_NAME = "테이프 읽기"


# ---------------------------------------------------------
# 1. 데이터 로드 & 주봉 30주선/거래량/RS 지표 계산
# ---------------------------------------------------------
@st.cache_data(ttl=3600, show_spinner=False)
def load_weekly_data(ticker: str, benchmark: str = "^KS11", period_years: int = 4) -> pd.DataFrame:
    """
    일봉 데이터를 불러와 주봉(W-FRI)으로 리샘플링하고
    30주 이동평균선, 기울기, 거래량 배수, 벤치마크 대비 상대강도(RS)를 계산합니다.
    """
    end_dt = datetime.today()
    start_dt = end_dt - timedelta(days=365 * period_years)
    start_str = start_dt.strftime("%Y-%m-%d")

    df = pd.DataFrame()
    bench = pd.DataFrame()

    # 한국 종목(6자리 숫자)은 FinanceDataReader 우선, 그 외 또는 실패 시 yfinance
    if ticker.isdigit() and HAS_FDR:
        try:
            df = fdr.DataReader(ticker, start_str)
            bench_code = "KS11" if benchmark in ("^KS11", "KS11") else "KQ11"
            bench = fdr.DataReader(bench_code, start_str)
        except Exception:
            df = pd.DataFrame()

    if df.empty and HAS_YF:
        yf_ticker = f"{ticker}.KS" if ticker.isdigit() else ticker
        df = yf.download(yf_ticker, start=start_str, progress=False, auto_adjust=True)
        if df.empty and ticker.isdigit():
            df = yf.download(f"{ticker}.KQ", start=start_str, progress=False, auto_adjust=True)
        bench = yf.download(benchmark, start=start_str, progress=False, auto_adjust=True)

    if df.empty:
        return pd.DataFrame()

    # yfinance MultiIndex 컬럼 정리
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    if not bench.empty and isinstance(bench.columns, pd.MultiIndex):
        bench.columns = bench.columns.get_level_values(0)

    df = df.rename(columns={c: c.capitalize() for c in df.columns})
    weekly = df.resample("W-FRI").agg({
        "Open": "first",
        "High": "max",
        "Low": "min",
        "Close": "last",
        "Volume": "sum",
    }).dropna()

    # 30주 이동평균선 & 기울기 (4주 변화율)
    weekly["MA30"] = weekly["Close"].rolling(30).mean()
    weekly["MA30_Slope"] = weekly["MA30"].pct_change(4) * 100

    # 10주 평균 거래량 대비 배수
    weekly["Vol_MA10"] = weekly["Volume"].rolling(10).mean()
    weekly["Vol_Ratio"] = weekly["Volume"] / weekly["Vol_MA10"].replace(0, np.nan)

    # 52주 신고가 근접도
    weekly["High_52W"] = weekly["High"].rolling(52, min_periods=20).max()
    weekly["Near_52W_Pct"] = (weekly["Close"] / weekly["High_52W"] - 1) * 100

    # 벤치마크 대비 상대강도(RS Line = Close / Bench_Close)
    if not bench.empty and "Close" in bench.columns:
        bench = bench.rename(columns={c: c.capitalize() for c in bench.columns})
        bench_w = bench["Close"].resample("W-FRI").last().reindex(weekly.index).ffill()
        weekly["RS_Line"] = (weekly["Close"] / bench_w)
        weekly["RS_Norm"] = (weekly["RS_Line"] / weekly["RS_Line"].rolling(30).mean()) * 100
    else:
        weekly["RS_Norm"] = 100.0

    # 자동 참고용 단계(Stage) 추정 (블라인드 해제 시 비교용)
    def estimate_stage(row):
        if pd.isna(row["MA30"]) or pd.isna(row["MA30_Slope"]):
            return "데이터 부족"
        price_vs_ma = row["Close"] / row["MA30"] - 1
        slope = row["MA30_Slope"]
        if price_vs_ma > 0.02 and slope > 0.5:
            return "Stage 2 (상승)"
        elif price_vs_ma < -0.02 and slope < -0.5:
            return "Stage 4 (하락)"
        elif slope >= -0.5 and row["Close"] >= row["MA30"] * 0.95:
            return "Stage 1/3 (횡보·전환)"
        return "Stage 1/3 (횡보·전환)"

    weekly["Auto_Stage"] = weekly.apply(estimate_stage, axis=1)
    return weekly.dropna(subset=["MA30"]).reset_index().rename(columns={"index": "Date"})


# ---------------------------------------------------------
# 2. Plotly 주봉 + 30주선 + 거래량 + RS 차트 생성
# ---------------------------------------------------------
def build_tape_chart(df: pd.DataFrame, ticker: str, reveal_mode: bool = False) -> go.Figure:
    fig = make_subplots(
        rows=3, cols=1,
        shared_xaxes=True,
        vertical_spacing=0.04,
        row_heights=[0.58, 0.22, 0.20],
        subplot_titles=(
            f"{ticker} 주봉 & 30주 이동평균선 ({'복기 공개' if reveal_mode else '블라인드 훈련 중'})",
            "거래량 (10주 평균 대비 배수)",
            "상대강도 (RS, 30주 평균=100)",
        ),
    )

    # 캔들차트
    fig.add_trace(
        go.Candlestick(
            x=df["Date"],
            open=df["Open"], high=df["High"], low=df["Low"], close=df["Close"],
            increasing_line_color="#ef5350", decreasing_line_color="#26a69a",
            name="주봉",
        ),
        row=1, col=1,
    )

    # 30주선
    fig.add_trace(
        go.Scatter(
            x=df["Date"], y=df["MA30"],
            mode="lines", line=dict(color="#ffa726", width=2),
            name="30주선",
        ),
        row=1, col=1,
    )

    # 거래량 막대 (1.5배 이상 돌파 시 강조)
    vol_colors = [
        "#ffca28" if (r >= 1.5 and c >= o) else ("#ef5350" if c >= o else "#26a69a")
        for r, c, o in zip(df["Vol_Ratio"].fillna(0), df["Close"], df["Open"])
    ]
    fig.add_trace(
        go.Bar(x=df["Date"], y=df["Volume"], marker_color=vol_colors, name="거래량"),
        row=2, col=1,
    )

    # 상대강도(RS)
    fig.add_trace(
        go.Scatter(
            x=df["Date"], y=df["RS_Norm"],
            mode="lines", line=dict(color="#42a5f5", width=1.8),
            name="RS Norm",
        ),
        row=3, col=1,
    )
    fig.add_hline(y=100, line_dash="dash", line_color="gray", row=3, col=1)

    fig.update_layout(
        height=720,
        template="plotly_dark",
        xaxis_rangeslider_visible=False,
        showlegend=False,
        margin=dict(l=20, r=20, t=40, b=20),
    )
    return fig


# ---------------------------------------------------------
# 3. Streamlit 메인 렌더 함수
# ---------------------------------------------------------
def render():
    st.title(f"🎞️ {MENU_NAME} — 와인스타인 4단계 블라인드 훈련")
    st.caption("우측 미래 차트를 가린 상태에서 주봉 30주선·거래량·RS만으로 단계를 판별하고, 한 주씩 전진하며 테이프를 읽습니다.")

    # 세션 상태 초기화
    if "tr_cursor" not in st.session_state:
        st.session_state.tr_cursor = 60
    if "tr_logs" not in st.session_state:
        st.session_state.tr_logs = []
    if "tr_loaded_ticker" not in st.session_state:
        st.session_state.tr_loaded_ticker = ""

    # 상단 컨트롤 바
    c1, c2, c3, c4 = st.columns([2, 2, 1.5, 1.5])
    with c1:
        ticker = st.text_input("종목코드 / 티커", value="005930", help="예: 005930(삼성전자), NVDA, AAPL")
    with c2:
        benchmark = st.selectbox("벤치마크 지수", ["^KS11", "^KQ11", "^GSPC", "^IXIC"], index=0)
    with c3:
        period_years = st.selectbox("조회 기간(년)", [3, 4, 5], index=1)
    with c4:
        st.write("")
        load_btn = st.button("차트 불러오기", use_container_width=True, type="primary")

    if load_btn or (st.session_state.tr_loaded_ticker != ticker):
        st.session_state.tr_loaded_ticker = ticker
        st.session_state.tr_cursor = 60

    with st.spinner("주봉 데이터 및 상대강도 계산 중..."):
        df_all = load_weekly_data(ticker.strip(), benchmark=benchmark, period_years=period_years)

    if df_all.empty or len(df_all) < 70:
        st.warning("데이터가 부족하거나 종목코드를 찾을 수 없습니다. (한국 종목은 6자리 숫자, 미국 종목은 영문 티커)")
        return

    max_idx = len(df_all) - 1
    st.session_state.tr_cursor = min(max(st.session_state.tr_cursor, 40), max_idx)

    # 현재 시점까지의 블라인드 데이터
    view_df = df_all.iloc[: st.session_state.tr_cursor + 1].copy()
    last = view_df.iloc[-1]

    # 핵심 수치 요약
    m1, m2, m3, m4, m5 = st.columns(5)
    m1.metric("현재 주봉 날짜", last["Date"].strftime("%Y-%m-%d"))
    m2.metric("종가", f"{last['Close']:,.0f}" if ticker.isdigit() else f"{last['Close']:,.2f}")
    m3.metric("30주선 기울기(4주)", f"{last['MA30_Slope']:+.2f}%")
    m4.metric("거래량 배수(vs 10주)", f"{last['Vol_Ratio']:.2f}x")
    m5.metric("52주 신고가 대비", f"{last['Near_52W_Pct']:+.1f}%")

    # 차트 렌더링
    fig = build_tape_chart(view_df, ticker, reveal_mode=(st.session_state.tr_cursor == max_idx))
    st.plotly_chart(fig, use_container_width=True)

    # 바 리플레이(Bar Replay) 컨트롤 & 단계 태깅
    st.markdown("---")
    r1, r2, r3, r4, r5 = st.columns([1.2, 1.2, 2.2, 1.6, 1.2])
    with r1:
        if st.button("◀ 1주 뒤로", use_container_width=True):
            st.session_state.tr_cursor = max(40, st.session_state.tr_cursor - 1)
            st.rerun()
    with r2:
        if st.button("1주 전진 ▶", use_container_width=True, type="primary"):
            st.session_state.tr_cursor = min(max_idx, st.session_state.tr_cursor + 1)
            st.rerun()
    with r3:
        selected_stage = st.selectbox(
            "현재 구간 내 판단",
            ["Stage 1 (바닥·횡보)", "Stage 2 (상승 돌파)", "Stage 3 (고점 분포)", "Stage 4 (하락 전환)"],
            label_visibility="collapsed",
        )
    with r4:
        note = st.text_input("짧은 근거 메모", placeholder="예: 거래량 2배 돌파, RS 선행", label_visibility="collapsed")
    with r5:
        if st.button("기록 저장", use_container_width=True):
            # 4주 후 실제 수익률 계산 (사후 복기용)
            future_idx = min(st.session_state.tr_cursor + 4, max_idx)
            fwd_ret_4w = (df_all.iloc[future_idx]["Close"] / last["Close"] - 1) * 100
            st.session_state.tr_logs.append({
                "날짜": last["Date"].strftime("%Y-%m-%d"),
                "종목": ticker,
                "내 판단": selected_stage,
                "자동 추정": last["Auto_Stage"],
                "거래량배수": round(last["Vol_Ratio"], 2),
                "MA30기울기(%)": round(last["MA30_Slope"], 2),
                "4주후 수익률(%)": round(fwd_ret_4w, 2),
                "메모": note,
            })
            st.success("태깅 기록 완료!")

    # 복기 로그 테이블 & CSV 다운로드
    if st.session_state.tr_logs:
        st.subheader("📋 블라인드 테이프 읽기 복기 로그")
        log_df = pd.DataFrame(st.session_state.tr_logs)
        st.dataframe(log_df, use_container_width=True, hide_index=True)

        csv_bytes = log_df.to_csv(index=False).encode("utf-8-sig")
        b1, b2 = st.columns([1.5, 5])
        with b1:
            st.download_button(
                "📥 복기 로그 CSV 다운로드",
                data=csv_bytes,
                file_name=f"tape_reading_log_{datetime.today().strftime('%Y%m%d')}.csv",
                mime="text/csv",
                use_container_width=True,
            )
        with b2:
            if st.button("로그 초기화"):
                st.session_state.tr_logs = []
                st.rerun()


if __name__ == "__main__":
    st.set_page_config(page_title=MENU_NAME, layout="wide")
    render()
