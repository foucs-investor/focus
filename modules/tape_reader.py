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
# 0. KRX 상장 종목 리스트 로드 및 기업명 -> (코드, 시장, 벤치마크) 매핑
# ---------------------------------------------------------
@st.cache_data(ttl=86400, show_spinner=False)
def load_krx_listing() -> pd.DataFrame:
    """KRX 전체 상장 종목(KOSPI/KOSDAQ) 목록을 캐시하여 로드합니다."""
    if not HAS_FDR:
        return pd.DataFrame()
    try:
        df = fdr.StockListing("KRX")
        if df is not None and not df.empty:
            cols = [c for c in ["Code", "Name", "Market"] if c in df.columns]
            df = df[cols].copy()
            df["Code"] = df["Code"].astype(str).str.zfill(6)
            return df
    except Exception:
        pass
    return pd.DataFrame()


def resolve_company_input(user_input: str) -> dict:
    """
    기업명(예: 삼성전자, 알테오젠) 또는 6자리 코드/미국 티커를 입력받아
    종목코드, 표시명, 소속 시장(KOSPI/KOSDAQ/US), 자동 벤치마크를 반환합니다.
    """
    query = user_input.strip()
    if not query:
        return {"code": "", "name": "", "market": "UNKNOWN", "benchmark": "^KS11", "bench_label": "코스피(^KS11)"}

    krx_df = load_krx_listing()

    if not krx_df.empty:
        # 1) 6자리 종목코드 직접 입력
        if query.isdigit():
            q_code = query.zfill(6)
            hit = krx_df[krx_df["Code"] == q_code]
            if not hit.empty:
                row = hit.iloc[0]
                market = str(row["Market"]).upper()
                bench, bench_label = _market_to_benchmark(market)
                return {
                    "code": row["Code"],
                    "name": row["Name"],
                    "market": market,
                    "benchmark": bench,
                    "bench_label": bench_label,
                }

        # 2) 기업명 정확 일치 우선
        hit_exact = krx_df[krx_df["Name"].str.lower() == query.lower()]
        if not hit_exact.empty:
            row = hit_exact.iloc[0]
            market = str(row["Market"]).upper()
            bench, bench_label = _market_to_benchmark(market)
            return {
                "code": row["Code"],
                "name": row["Name"],
                "market": market,
                "benchmark": bench,
                "bench_label": bench_label,
            }

        # 3) 기업명 부분 일치 (첫 번째 매칭 종목)
        hit_part = krx_df[krx_df["Name"].str.contains(query, case=False, na=False, regex=False)]
        if not hit_part.empty:
            row = hit_part.iloc[0]
            market = str(row["Market"]).upper()
            bench, bench_label = _market_to_benchmark(market)
            return {
                "code": row["Code"],
                "name": row["Name"],
                "market": market,
                "benchmark": bench,
                "bench_label": bench_label,
            }

    # KRX 목록에 없으면 미국 티커로 간주 (S&P 500 기본)
    return {
        "code": query.upper(),
        "name": query.upper(),
        "market": "US",
        "benchmark": "^GSPC",
        "bench_label": "S&P 500(^GSPC)",
    }


def _market_to_benchmark(market: str) -> tuple[str, str]:
    """소속 시장에 따라 코스피/코스닥 벤치마크를 자동 매핑합니다."""
    if "KOSDAQ" in market:
        return "^KQ11", "코스닥(^KQ11)"
    return "^KS11", "코스피(^KS11)"


# ---------------------------------------------------------
# 1. 데이터 로드 & 주봉 30주선/거래량(4주)/맨스필드 RS 지표 계산
# ---------------------------------------------------------
@st.cache_data(ttl=3600, show_spinner=False)
def load_weekly_data(ticker: str, benchmark: str = "^KS11", period_years: int = 4) -> pd.DataFrame:
    """
    일봉 데이터를 불러와 주봉(W-FRI)으로 리샘플링하고
    30주 이동평균선, 기울기, 4주 평균 거래량 대비 배수, 맨스필드 상대강도(Mansfield RS)를 계산합니다.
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
            bench_code = "KQ11" if benchmark in ("^KQ11", "KQ11") else "KS11"
            bench = fdr.DataReader(bench_code, start_str)
        except Exception:
            df = pd.DataFrame()

    if df.empty and HAS_YF:
        if ticker.isdigit():
            yf_suffix = ".KQ" if benchmark == "^KQ11" else ".KS"
            df = yf.download(f"{ticker}{yf_suffix}", start=start_str, progress=False, auto_adjust=True)
            if df.empty:
                alt_suffix = ".KS" if yf_suffix == ".KQ" else ".KQ"
                df = yf.download(f"{ticker}{alt_suffix}", start=start_str, progress=False, auto_adjust=True)
        else:
            df = yf.download(ticker, start=start_str, progress=False, auto_adjust=True)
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

    # 4주 평균 거래량 대비 배수
    weekly["Vol_MA4"] = weekly["Volume"].rolling(4).mean()
    weekly["Vol_Ratio"] = weekly["Volume"] / weekly["Vol_MA4"].replace(0, np.nan)

    # 52주 신고가 근접도
    weekly["High_52W"] = weekly["High"].rolling(52, min_periods=20).max()
    weekly["Near_52W_Pct"] = (weekly["Close"] / weekly["High_52W"] - 1) * 100

    # 벤치마크 대비 맨스필드 상대강도 (Mansfield RS = ((RP / SMA52(RP)) - 1) * 100)
    if not bench.empty and "Close" in bench.columns:
        bench = bench.rename(columns={c: c.capitalize() for c in bench.columns})
        bench_w = bench["Close"].resample("W-FRI").last().reindex(weekly.index).ffill()
        weekly["RP"] = weekly["Close"] / bench_w.replace(0, np.nan)
        rp_ma52 = weekly["RP"].rolling(52, min_periods=20).mean()
        weekly["Mansfield_RS"] = ((weekly["RP"] / rp_ma52) - 1) * 100
    else:
        weekly["Mansfield_RS"] = 0.0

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
        return "Stage 1/3 (횡보·전환)"

    weekly["Auto_Stage"] = weekly.apply(estimate_stage, axis=1)
    return weekly.dropna(subset=["MA30"]).reset_index().rename(columns={"index": "Date"})


# ---------------------------------------------------------
# 2. Plotly 주봉 + 30주선 + 거래량(4주 평균선) + 맨스필드 RS 차트 생성
# ---------------------------------------------------------
def build_tape_chart(df: pd.DataFrame, display_title: str, bench_label: str, reveal_mode: bool = False) -> go.Figure:
    fig = make_subplots(
        rows=3, cols=1,
        shared_xaxes=True,
        vertical_spacing=0.04,
        row_heights=[0.56, 0.22, 0.22],
        subplot_titles=(
            f"{display_title} 주봉 & 30주 이동평균선 ({'복기 공개' if reveal_mode else '블라인드 훈련 중'})",
            "거래량 & 4주 평균선 (1.5배 이상 돌파 시 강조)",
            f"맨스필드 RS (vs {bench_label}, 52주 기준=0)",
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

    # 거래량 막대 (4주 평균 대비 1.5배 이상 양봉 시 강조)
    vol_colors = [
        "#ffca28" if (r >= 1.5 and c >= o) else ("#ef5350" if c >= o else "#26a69a")
        for r, c, o in zip(df["Vol_Ratio"].fillna(0), df["Close"], df["Open"])
    ]
    fig.add_trace(
        go.Bar(x=df["Date"], y=df["Volume"], marker_color=vol_colors, name="거래량"),
        row=2, col=1,
    )

    # 거래량 4주 평균선
    fig.add_trace(
        go.Scatter(
            x=df["Date"], y=df["Vol_MA4"],
            mode="lines", line=dict(color="#ab47bc", width=1.8),
            name="거래량 4주 평균",
        ),
        row=2, col=1,
    )

    # 맨스필드 RS (0선 기준 양수/음수 색상 구분)
    mrs_vals = df["Mansfield_RS"].fillna(0)
    fig.add_trace(
        go.Scatter(
            x=df["Date"], y=mrs_vals,
            mode="lines", line=dict(color="#42a5f5", width=1.8),
            fill="tozeroy",
            fillcolor="rgba(66, 165, 245, 0.15)",
            name="Mansfield RS",
        ),
        row=3, col=1,
    )
    fig.add_hline(y=0, line_dash="dash", line_color="#e53935", line_width=1.2, row=3, col=1)

    fig.update_layout(
        height=740,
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
    st.caption("기업명을 입력하면 소속 시장(코스피/코스닥)을 자동 판별해 벤치마크를 맞춥니다. 우측 미래 차트를 가리고 한 주씩 전진하며 테이프를 읽습니다.")

    # 세션 상태 초기화
    if "tr_cursor" not in st.session_state:
        st.session_state.tr_cursor = 60
    if "tr_logs" not in st.session_state:
        st.session_state.tr_logs = []
    if "tr_loaded_key" not in st.session_state:
        st.session_state.tr_loaded_key = ""

    # 상단 컨트롤 바 (기업명 입력 + 자동 벤치마크 표시)
    c1, c2, c3, c4 = st.columns([2.2, 2.0, 1.3, 1.5])
    with c1:
        company_input = st.text_input("기업명 (또는 코드/미국 티커)", value="삼성전자", help="예: 삼성전자, SK하이닉스, 알테오젠, 에코프로, NVDA")

    resolved = resolve_company_input(company_input)
    ticker = resolved["code"]
    display_name = resolved["name"]
    market = resolved["market"]
    auto_benchmark = resolved["benchmark"]
    auto_bench_label = resolved["bench_label"]

    with c2:
        st.text_input(
            "자동 설정된 벤치마크",
            value=f"{auto_bench_label} ({market})",
            disabled=True,
        )
    with c3:
        period_years = st.selectbox("조회 기간(년)", [3, 4, 5], index=1)
    with c4:
        st.write("")
        load_btn = st.button("차트 불러오기", use_container_width=True, type="primary")

    current_key = f"{ticker}_{auto_benchmark}_{period_years}"
    if load_btn or (st.session_state.tr_loaded_key != current_key):
        st.session_state.tr_loaded_key = current_key
        st.session_state.tr_cursor = 60

    if not ticker:
        st.info("기업명을 입력해 주세요.")
        return

    with st.spinner(f"{display_name}({ticker}) 주봉 데이터 및 {auto_bench_label} 맨스필드 RS 계산 중..."):
        df_all = load_weekly_data(ticker, benchmark=auto_benchmark, period_years=period_years)

    if df_all.empty or len(df_all) < 70:
        st.warning(f"'{company_input}'의 데이터를 찾을 수 없거나 기간이 부족합니다. 정확한 기업명(예: 삼성전자, 알테오젠)을 입력해 주세요.")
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
    m4.metric("거래량 배수(vs 4주)", f"{last['Vol_Ratio']:.2f}x")
    m5.metric("맨스필드 RS", f"{last['Mansfield_RS']:+.2f}")

    # 차트 렌더링
    title_label = f"{display_name} ({ticker})" if display_name != ticker else ticker
    fig = build_tape_chart(
        view_df,
        display_title=title_label,
        bench_label=auto_bench_label,
        reveal_mode=(st.session_state.tr_cursor == max_idx),
    )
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
        note = st.text_input("짧은 근거 메모", placeholder="예: 4주 평균 대비 거래량 2배, MRS 0선 돌파", label_visibility="collapsed")
    with r5:
        if st.button("기록 저장", use_container_width=True):
            future_idx = min(st.session_state.tr_cursor + 4, max_idx)
            fwd_ret_4w = (df_all.iloc[future_idx]["Close"] / last["Close"] - 1) * 100
            st.session_state.tr_logs.append({
                "날짜": last["Date"].strftime("%Y-%m-%d"),
                "기업명": display_name,
                "시장": market,
                "내 판단": selected_stage,
                "자동 추정": last["Auto_Stage"],
                "거래량배수(4주)": round(last["Vol_Ratio"], 2),
                "맨스필드RS": round(last["Mansfield_RS"], 2),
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
