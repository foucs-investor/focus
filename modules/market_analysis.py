import streamlit as st
import pandas as pd
import numpy as np
import requests
from bs4 import BeautifulSoup
from datetime import datetime, timedelta
from pykrx import stock
import plotly.graph_objects as go
from plotly.subplots import make_subplots

# 앱 라우팅 연동을 위한 상수 및 진입 함수명 규칙
MENU_NAME = "시장분석"


@st.cache_data(ttl=3600 * 6)  # 6시간 캐싱 (불필요한 반복 크롤링 방지)
def fetch_market_bottom_data(years: int = 4) -> pd.DataFrame:
    """
    1. 코스피/코스닥 지수 및 거래대금 (pykrx)
    2. 코스피 PBR (pykrx)
    3. 투자자예탁금 & 신용거래융자 잔고 (네이버 금융 증시자금동향 크롤링)
    4. VKOSPI 대체/보완 지표: 코스피 20일 실현변동성(연율화) (pykrx 기반 자체 산출)
    """
    end_dt = datetime.today()
    # 롤링 백분위(250일) 계산을 위해 조회 기간보다 1년 여유 있게 수집
    start_dt = end_dt - timedelta(days=365 * (years + 1))
    start_str = start_dt.strftime("%Y%m%d")
    end_str = end_dt.strftime("%Y%m%d")

    # 1. 코스피 & 코스닥 OHLCV
    kospi = stock.get_index_ohlcv(start_str, end_str, "1001")[["종가", "거래대금"]]
    kospi.columns = ["KOSPI", "KOSPI_TV"]

    kosdaq = stock.get_index_ohlcv(start_str, end_str, "2001")[["종가"]]
    kosdaq.columns = ["KOSDAQ"]

    # 2. 코스피 펀더멘털 (PBR)
    kospi_fund = stock.get_index_fundamental(start_str, end_str, "1001")[["PBR"]]

    df = kospi.join(kosdaq, how="left").join(kospi_fund, how="left")
    df.index = pd.to_datetime(df.index)

    # 3. 실현 변동성 (VKOSPI 대용: 일간 수익률 20일 표준편차 * sqrt(252) * 100)
    df["RET"] = df["KOSPI"].pct_change()
    df["RVOL_20"] = df["RET"].rolling(20).std() * np.sqrt(252) * 100

    # 4. 거래대금 20일 이동평균 (노이즈 제거)
    df["TV_MA20"] = df["KOSPI_TV"].rolling(20).mean()

    # 5. 네이버 금융 증시자금동향 크롤링 (투자자예탁금, 신용융자잔고)
    funds_records = []
    headers = {"User-Agent": "Mozilla/5.0"}
    max_pages = years * 15  # 1페이지당 약 20영업일

    for page in range(1, max_pages + 1):
        url = f"https://finance.naver.com/sise/sise_deposit.naver?&page={page}"
        try:
            res = requests.get(url, headers=headers, timeout=5)
            res.encoding = "euc-kr"
            soup = BeautifulSoup(res.text, "html.parser")
            rows = soup.select("table.type_1 tr")

            page_oldest_date = None
            for tr in rows:
                tds = [td.get_text(strip=True) for td in tr.find_all("td")]
                if len(tds) >= 5 and "." in tds[0]:
                    try:
                        dt = datetime.strptime("20" + tds[0], "%Y.%m.%d")
                        deposit = float(tds[1].replace(",", ""))  # 고객예탁금(억원)
                        credit = float(tds[3].replace(",", ""))   # 신용잔고(억원)
                        funds_records.append({"Date": dt, "DEPOSIT": deposit, "CREDIT": credit})
                        page_oldest_date = dt
                    except ValueError:
                        continue

            if page_oldest_date and page_oldest_date < start_dt:
                break
        except Exception:
            break

    if funds_records:
        df_funds = pd.DataFrame(funds_records).drop_duplicates("Date").set_index("Date").sort_index()
        df = df.join(df_funds, how="left")
        df["DEPOSIT"] = df["DEPOSIT"].ffill()
        df["CREDIT"] = df["CREDIT"].ffill()
    else:
        df["DEPOSIT"] = np.nan
        df["CREDIT"] = np.nan

    return df


def calculate_bottom_index(df: pd.DataFrame, window: int = 500, weights: dict = None) -> pd.DataFrame:
    """
    각 지표를 과거 N거래일(window) 기준 백분위 순위(0~100점)로 변환 후 가중 평균 산출
    점수가 높을수록(100점에 가까울수록) '극단적 공포 / 매수 저점'을 의미함
    """
    if weights is None:
        weights = {
            "TV_MA20": 0.20,   # ② 거래대금 감소 (낮을수록 고점수)
            "DEPOSIT": 0.20,   # ① 투자자예탁금 감소 (낮을수록 고점수)
            "CREDIT": 0.25,    # ③ 신용융자 잔고 감소 (낮을수록 고점수)
            "RVOL_20": 0.15,   # ④ 공포/변동성 상승 (높을수록 고점수)
            "PBR": 0.20,       # ⑩ 코스피 PBR 저평가 (낮을수록 고점수)
        }

    res = df.copy()

    # 낮을수록 저점 신호인 지표 -> (1 - 백분위) * 100
    res["SCORE_TV"] = (1 - res["TV_MA20"].rolling(window, min_periods=60).rank(pct=True)) * 100
    res["SCORE_DEPOSIT"] = (1 - res["DEPOSIT"].rolling(window, min_periods=60).rank(pct=True)) * 100
    res["SCORE_CREDIT"] = (1 - res["CREDIT"].rolling(window, min_periods=60).rank(pct=True)) * 100
    res["SCORE_PBR"] = (1 - res["PBR"].rolling(window, min_periods=60).rank(pct=True)) * 100

    # 높을수록 저점 신호인 지표 -> 백분위 * 100
    res["SCORE_VOL"] = res["RVOL_20"].rolling(window, min_periods=60).rank(pct=True) * 100

    score_cols = {
        "TV_MA20": "SCORE_TV",
        "DEPOSIT": "SCORE_DEPOSIT",
        "CREDIT": "SCORE_CREDIT",
        "RVOL_20": "SCORE_VOL",
        "PBR": "SCORE_PBR",
    }

    # 결측치(예탁금 크롤링 지연 등)가 있어도 유효 지표끼리 가중치 재보정하여 합산
    weighted_sum = pd.Series(0.0, index=res.index)
    valid_weight_sum = pd.Series(0.0, index=res.index)

    for key, col in score_cols.items():
        w = weights.get(key, 0)
        valid_mask = res[col].notna()
        weighted_sum += res[col].fillna(0) * w
        valid_weight_sum += valid_mask.astype(float) * w

    res["BOTTOM_INDEX"] = np.where(valid_weight_sum > 0, weighted_sum / valid_weight_sum, np.nan)
    # 단기 노이즈 완화를 위한 3일 지수이동평균(EMA)
    res["BOTTOM_INDEX_EMA"] = res["BOTTOM_INDEX"].ewm(span=3).mean()

    return res


def render():
    """app.py에서 호출하는 메인 렌더링 함수"""
    st.title(f"📊 {MENU_NAME} : 한국 증시 저점 신호 지수")
    st.caption("투자자예탁금, 신용융자, 거래대금, 변동성, 코스피 PBR을 결합하여 시장의 과매도(저점) 구간을 정량화합니다.")

    # --- 사이드바 / 상단 컨트롤 옵션 ---
    with st.expander("⚙️ 분석 기간 및 저점 기준선 설정", expanded=False):
        col1, col2, col3, col4 = st.columns(4)
        with col1:
            target_market = st.selectbox("비교 기준 지수", ["KOSPI", "KOSDAQ"], index=0)
        with col2:
            lookback_years = st.slider("차트 조회 기간 (년)", min_value=1, max_value=5, value=3)
        with col3:
            norm_window = st.selectbox("백분위 산출 기준 (거래일)", [250, 500, 750], index=1, help="250일=약 1년, 500일=약 2년")
        with col4:
            buy_threshold = st.slider("강력 매수(저점) 기준선", min_value=65, max_value=90, value=78)

    with st.spinner("KRX 및 증시자금 데이터를 불러오는 중입니다..."):
        raw_df = fetch_market_bottom_data(years=lookback_years)
        df = calculate_bottom_index(raw_df, window=norm_window)

    # 조회 기간 필터링
    cutoff_date = datetime.today() - timedelta(days=365 * lookback_years)
    plot_df = df[df.index >= cutoff_date].dropna(subset=["BOTTOM_INDEX"])

    if plot_df.empty:
        st.error("데이터를 충분히 불러오지 못했습니다. 잠시 후 다시 시도해주세요.")
        return

    latest = plot_df.iloc[-1]
    prev = plot_df.iloc[-2]
    latest_date = plot_df.index[-1].strftime("%Y-%m-%d")

    # --- 상단 요약 메트릭 카드 ---
    st.subheader(f"📌 현재 시장 저점 지수 진단 ({latest_date} 기준)")
    m1, m2, m3, m4, m5, m6 = st.columns(6)

    curr_score = latest["BOTTOM_INDEX"]
    diff_score = curr_score - prev["BOTTOM_INDEX"]

    if curr_score >= buy_threshold:
        status_label = "🟢 강력 매수 구간"
    elif curr_score >= 60:
        status_label = "🟡 관심/분할매수"
    elif curr_score <= 25:
        status_label = "🔴 과열/경계 구간"
    else:
        status_label = "⚪ 중립 구간"

    m1.metric("통합 저점 지수", f"{curr_score:.1f} 점", f"{diff_score:+.1f}p ({status_label})")
    m2.metric("① 예탁금 점수", f"{latest['SCORE_DEPOSIT']:.0f}점", f"{latest['DEPOSIT']/10000:.1f}조원", delta_color="off")
    m3.metric("② 거래대금 점수", f"{latest['SCORE_TV']:.0f}점", f"{latest['TV_MA20']/1e12:.1f}조(20일)", delta_color="off")
    m4.metric("③ 신용잔고 점수", f"{latest['SCORE_CREDIT']:.0f}점", f"{latest['CREDIT']/10000:.1f}조원", delta_color="off")
    m5.metric("④ 변동성 점수", f"{latest['SCORE_VOL']:.0f}점", f"{latest['RVOL_20']:.1f}%", delta_color="off")
    m6.metric("⑩ 코스피 PBR 점수", f"{latest['SCORE_PBR']:.0f}점", f"{latest['PBR']:.2f}배", delta_color="off")

    # --- 메인 2단 비교 차트 (Plotly) ---
    fig = make_subplots(
        rows=2, cols=1,
        shared_xaxes=True,
        vertical_spacing=0.06,
        row_heights=[0.58, 0.42],
        subplot_titles=(
            f"{target_market} 지수 추이 및 저점 신호 발생 시점 (붉은 점선)",
            "한국 증시 저점 신호 지수 (0~100점, 높을수록 공포/바닥 근접)"
        )
    )

    # 상단: 코스피 또는 코스닥 차트
    fig.add_trace(
        go.Scatter(
            x=plot_df.index,
            y=plot_df[target_market],
            name=target_market,
            line=dict(color="#38bdf8", width=2),
        ),
        row=1, col=1
    )

    # 하단: 통합 저점 지수 차트
    fig.add_trace(
        go.Scatter(
            x=plot_df.index,
            y=plot_df["BOTTOM_INDEX"],
            name="저점 신호 지수",
            line=dict(color="#f59e0b", width=1.8),
            fill="tozeroy",
            fillcolor="rgba(245, 158, 11, 0.15)"
        ),
        row=2, col=1
    )

    # 기준선 추가 (강력 매수선 & 과열선)
    fig.add_hline(y=buy_threshold, line_dash="dash", line_color="#ef4444", annotation_text=f"저점 매수선 ({buy_threshold}점)", row=2, col=1)
    fig.add_hline(y=25, line_dash="dot", line_color="#22c55e", annotation_text="과열 경계선 (25점)", row=2, col=1)

    # 저점 신호 돌파 구간 마커 표시 (상단 주가 차트에 매수 타이밍 점 찍기)
    buy_signals = plot_df[plot_df["BOTTOM_INDEX"] >= buy_threshold]
    if not buy_signals.empty:
        fig.add_trace(
            go.Scatter(
                x=buy_signals.index,
                y=buy_signals[target_market],
                mode="markers",
                name=f"저점 신호 ({buy_threshold}점↑)",
                marker=dict(color="#ef4444", size=6, symbol="circle")
            ),
            row=1, col=1
        )

    fig.update_layout(
        height=680,
        template="plotly_dark",
        hovermode="x unified",
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
        margin=dict(l=20, r=20, t=50, b=20)
    )
    fig.update_yaxes(title_text="지수 (pt)", row=1, col=1)
    fig.update_yaxes(title_text="저점 점수 (0~100)", range=[0, 105], row=2, col=1)

    st.plotly_chart(fig, use_container_width=True)

    # --- 하단 상세 데이터 및 지표별 추이 탭 ---
    tab1, tab2 = st.tabs(["📈 개별 신호 점수 추이", "📋 최근 일별 데이터 테이블"])

    with tab1:
        fig_sub = go.Figure()
        sub_items = [
            ("SCORE_DEPOSIT", "① 예탁금 감소 점수"),
            ("SCORE_TV", "② 거래대금 감소 점수"),
            ("SCORE_CREDIT", "③ 신용잔고 감소 점수"),
            ("SCORE_VOL", "④ 변동성 상승 점수"),
            ("SCORE_PBR", "⑩ 코스피 PBR 점수"),
        ]
        for col, label in sub_items:
            fig_sub.add_trace(go.Scatter(x=plot_df.index, y=plot_df[col], name=label, mode="lines"))

        fig_sub.update_layout(
            height=400,
            template="plotly_dark",
            hovermode="x unified",
            yaxis=dict(title="점수 (0~100)", range=[0, 105]),
            margin=dict(l=20, r=20, t=30, b=20)
        )
        st.plotly_chart(fig_sub, use_container_width=True)

    with tab2:
        display_df = plot_df[[
            "KOSPI", "KOSDAQ", "BOTTOM_INDEX",
            "DEPOSIT", "CREDIT", "PBR", "RVOL_20"
        ]].sort_index(ascending=False).head(30).copy()

        display_df.columns = [
            "코스피", "코스닥", "저점지수(점)",
            "예탁금(억)", "신용잔고(억)", "코스피PBR", "변동성(%)"
        ]
        st.dataframe(
            display_df.style.format({
                "코스피": "{:,.2f}",
                "코스닥": "{:,.2f}",
                "저점지수(점)": "{:.1f}",
                "예탁금(억)": "{:,.0f}",
                "신용잔고(억)": "{:,.0f}",
                "코스피PBR": "{:.2f}",
                "변동성(%)": "{:.1f}",
            }),
            use_container_width=True
        )


# 단독 실행 테스트용
if __name__ == "__main__":
    st.set_page_config(page_title=MENU_NAME, layout="wide")
    render()