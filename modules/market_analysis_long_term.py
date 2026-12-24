from datetime import datetime, timedelta
import io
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
# 1. 메뉴명 및 기본 설정
# ==============================================================================
MENU_NAME = "시장분석(장기)"
KST = ZoneInfo("Asia/Seoul")
BASE_AD_VALUE = 1000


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

    dates = pd.bdate_range(
        start=datetime.strptime(start_str, "%Y%m%d"),
        end=datetime.strptime(end_str, "%Y%m%d"),
    )
    return [dt.strftime("%Y%m%d") for dt in dates]


@st.cache_data(ttl=3600 * 24, show_spinner=False)
def _fetch_single_day_breadth(date_str: str, market: str) -> dict | None:
    """단일 거래일(YYYYMMDD)의 상승/하락/보합 종목수를 pykrx로 조회합니다."""
    if not HAS_PYKRX:
        return None
    try:
        df = stock.get_market_ohlcv_by_ticker(date_str, market=market)
        if df is None or df.empty or "등락률" not in df.columns:
            return None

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
    market: str = "KOSPI",
    base_value: int = BASE_AD_VALUE,
    progress_bar=None,
    status_placeholder=None,
) -> pd.DataFrame:
    """
    기간 내 모든 거래일의 상승/하락/보합 종목수와
    기준값(기본 1000)에서 누적 (상승종목수 - 하락종목수) 추이를 계산합니다.
    """
    start_str = start_dt.strftime("%Y%m%d")
    end_str = end_dt.strftime("%Y%m%d")

    trading_dates = _fetch_trading_dates(start_str, end_str)
    if not trading_dates:
        return pd.DataFrame()

    rows: list[dict] = []
    total_days = len(trading_dates)

    for idx, d_str in enumerate(trading_dates):
        if status_placeholder is not None and (idx % 5 == 0 or idx == total_days - 1):
            status_placeholder.text(
                f"{market} 일별 등락 종목수 수집 중... ({idx + 1}/{total_days} 거래일 · {d_str})"
            )
        if progress_bar is not None:
            progress_bar.progress(min(1.0, (idx + 1) / total_days))

        rec = _fetch_single_day_breadth(d_str, market=market)
        if rec is not None:
            rows.append(rec)

    if not rows:
        return pd.DataFrame()

    df = pd.DataFrame(rows).drop_duplicates("Date").set_index("Date").sort_index()

    bench_s = _fetch_index_series(start_str, end_str, market)
    if not bench_s.empty:
        df["INDEX"] = bench_s.reindex(df.index).ffill()
    else:
        df["INDEX"] = np.nan

    # 일별 순상승 = 상승종목수 - 하락종목수
    df["NET_AD"] = df["ADV"] - df["DEC"]
    # 기준값(기본 1000)에서 출발하는 누적 AD 추이
    df["AD_CUM_INDEX"] = base_value + df["NET_AD"].cumsum()
    df["ADV_PCT"] = (df["ADV"] / df["TOTAL"]) * 100.0
    df["DEC_PCT"] = (df["DEC"] / df["TOTAL"]) * 100.0
    df["ADR_20"] = (
        df["ADV"].rolling(20, min_periods=5).sum()
        / df["DEC"].rolling(20, min_periods=5).sum().replace(0, np.nan)
    ) * 100.0

    return df


# ==============================================================================
# 3. 엑셀 변환 함수
# ==============================================================================
def to_excel_bytes(df_kospi: pd.DataFrame, df_kosdaq: pd.DataFrame) -> io.BytesIO:
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        for sheet_name, df_src in [("KOSPI", df_kospi), ("KOSDAQ", df_kosdaq)]:
            if df_src is None or df_src.empty:
                continue
            exp = df_src[["INDEX", "ADV", "DEC", "UNCH", "TOTAL", "NET_AD", "AD_CUM_INDEX", "ADR_20"]].copy()
            exp.columns = [
                f"{sheet_name}_지수",
                "상승종목수",
                "하락종목수",
                "보합종목수",
                "전체종목수",
                "일별순상승(상승-하락)",
                f"누적AD추이(기준={BASE_AD_VALUE})",
                "ADR_20일(%)",
            ]
            exp.index = exp.index.strftime("%Y-%m-%d")
            exp.index.name = "날짜"
            exp.to_excel(writer, sheet_name=sheet_name)
    output.seek(0)
    return output


# ==============================================================================
# 4. 차트 생성 함수 (기본축: 지수 / 보조축: 기준값 1000 누적 순상승 추이)
# ==============================================================================
def build_index_vs_ad_chart(
    df: pd.DataFrame,
    market_name: str,
    base_value: int = BASE_AD_VALUE,
    index_color: str = "#38bdf8",
    ad_color: str = "#f59e0b",
) -> go.Figure:
    fig = make_subplots(
        rows=2,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.10,
        row_heights=[0.70, 0.30],
        subplot_titles=(
            f"{market_name} 지수(기본축) vs 누적 순상승 추이(보조축, 기준={base_value:,})",
            f"{market_name} 일별 순상승 (상승종목수 - 하락종목수)",
        ),
        specs=[[{"secondary_y": True}], [{"secondary_y": False}]],
    )

    # 기본축(좌측): 지수
    if df["INDEX"].notna().any():
        fig.add_trace(
            go.Scatter(
                x=df.index,
                y=df["INDEX"],
                name=f"{market_name} 지수 (기본축)",
                line=dict(color=index_color, width=2.2),
                hovertemplate=f"날짜: %{{x|%Y-%m-%d}}<br>{market_name} 지수: %{{y:,.2f}}<extra></extra>",
            ),
            row=1,
            col=1,
            secondary_y=False,
        )

    # 보조축(우측): 기준값 1000 + 누적(상승 - 하락)
    fig.add_trace(
        go.Scatter(
            x=df.index,
            y=df["AD_CUM_INDEX"],
            name=f"누적 순상승 추이 (기준 {base_value:,}, 보조축)",
            line=dict(color=ad_color, width=2.2, dash="solid"),
            hovertemplate=(
                "날짜: %{x|%Y-%m-%d}<br>"
                f"누적 순상승(기준 {base_value:,}): %{{y:,.0f}}<extra></extra>"
            ),
        ),
        row=1,
        col=1,
        secondary_y=True,
    )

    # 보조축 기준선 (1000)
    fig.add_hline(
        y=base_value,
        line_dash="dot",
        line_color="rgba(245, 158, 11, 0.65)",
        annotation_text=f"기준값 {base_value:,}",
        annotation_position="top right",
        row=1,
        col=1,
        secondary_y=True,
    )

    # 하단 패널: 일별 순상승 막대
    bar_colors = ["#ef4444" if v >= 0 else "#3b82f6" for v in df["NET_AD"]]
    fig.add_trace(
        go.Bar(
            x=df.index,
            y=df["NET_AD"],
            name="일별 순상승(상승-하락)",
            marker_color=bar_colors,
            hovertemplate="날짜: %{x|%Y-%m-%d}<br>순상승: %{y:+,.0f}종목<extra></extra>",
        ),
        row=2,
        col=1,
    )
    fig.add_hline(y=0, line_color="#94a3b8", line_width=1, row=2, col=1)

    fig.update_layout(
        height=600,
        template="plotly_dark",
        hovermode="x unified",
        legend=dict(orientation="h", yanchor="bottom", y=1.04, xanchor="right", x=1),
        margin=dict(l=55, r=55, t=65, b=35),
    )
    fig.update_yaxes(title_text=f"{market_name} 지수 (기본축)", row=1, col=1, secondary_y=False)
    fig.update_yaxes(
        title_text=f"누적 순상승 (기준 {base_value:,}, 보조축)",
        row=1,
        col=1,
        secondary_y=True,
        showgrid=False,
    )
    fig.update_yaxes(title_text="일별 순상승 (종목수)", row=2, col=1)
    return fig


def _render_market_section(df: pd.DataFrame, market_name: str, base_value: int, index_color: str, ad_color: str):
    if df is None or df.empty:
        st.warning(f"{market_name} 조회 데이터가 없습니다.")
        return

    latest = df.iloc[-1]
    latest_date = df.index[-1].strftime("%Y-%m-%d")

    st.subheader(f"📌 {market_name} 요약 ({latest_date})")
    m1, m2, m3, m4, m5 = st.columns(5)
    m1.metric(
        f"{market_name} 지수",
        f"{latest['INDEX']:,.2f}" if pd.notna(latest["INDEX"]) else "N/A",
    )
    m2.metric(
        "누적 순상승 추이",
        f"{int(latest['AD_CUM_INDEX']):,}",
        f"기준 {base_value:,} 대비 {int(latest['AD_CUM_INDEX'] - base_value):+,}",
    )
    m3.metric("당일 상승 종목수", f"{int(latest['ADV']):,}개", f"{latest['ADV_PCT']:.1f}%")
    m4.metric("당일 하락 종목수", f"{int(latest['DEC']):,}개", f"{latest['DEC_PCT']:.1f}%", delta_color="inverse")
    m5.metric("당일 순상승(상승-하락)", f"{int(latest['NET_AD']):+,}개", f"보합 {int(latest['UNCH']):,}개", delta_color="off")

    fig = build_index_vs_ad_chart(df, market_name, base_value=base_value, index_color=index_color, ad_color=ad_color)
    st.plotly_chart(fig, use_container_width=True)

    with st.expander(f"📋 {market_name} 일별 데이터 테이블 보기"):
        disp = df[["INDEX", "ADV", "DEC", "UNCH", "TOTAL", "NET_AD", "AD_CUM_INDEX", "ADR_20"]].sort_index(ascending=False).copy()
        disp.columns = [
            f"{market_name} 지수",
            "상승종목수",
            "하락종목수",
            "보합종목수",
            "전체종목수",
            "일별순상승(상승-하락)",
            f"누적AD추이(기준 {base_value:,})",
            "ADR 20일(%)",
        ]
        st.dataframe(
            disp.style.format(
                {
                    f"{market_name} 지수": "{:,.2f}",
                    "상승종목수": "{:,.0f}",
                    "하락종목수": "{:,.0f}",
                    "보합종목수": "{:,.0f}",
                    "전체종목수": "{:,.0f}",
                    "일별순상승(상승-하락)": "{:+,.0f}",
                    f"누적AD추이(기준 {base_value:,})": "{:,.0f}",
                    "ADR 20일(%)": "{:.1f}",
                },
                na_rep="-",
            ),
            use_container_width=True,
        )


# ==============================================================================
# 5. Streamlit 화면 렌더링
# ==============================================================================
def render():
    st.title(f"📈 {MENU_NAME} : KOSPI · KOSDAQ 지수 vs 누적 순상승(AD) 추이")
    st.caption(
        "기본 조회 기간은 **최근 3개월**이며, **KOSPI**와 **KOSDAQ** 모두 기준값 **1,000**에서 시작해 "
        "일별 **(상승종목수 - 하락종목수)**를 누적 산출하여 **기본축(지수)** · **보조축(누적 순상승 추이)**으로 비교합니다."
    )

    if not HAS_PYKRX:
        st.error("`pykrx` 라이브러리가 설치되어 있지 않습니다. `pip install pykrx` 후 다시 실행해 주세요.")
        return

    now_kst = datetime.now(KST).replace(tzinfo=None)
    default_start = (pd.Timestamp(now_kst) - pd.DateOffset(months=3)).date()
    default_end = now_kst.date()

    with st.expander("⚙️ 조회 기간 및 기준값 설정", expanded=True):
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
            base_value = int(
                st.number_input(
                    "기준값 (기본 1000)",
                    min_value=0,
                    max_value=100000,
                    value=BASE_AD_VALUE,
                    step=100,
                    key="long_term_base_value",
                )
            )
        with c4:
            st.write("")
            st.write("")
            run_btn = st.button("🔄 조회 실행", type="primary", use_container_width=True)

    if start_date >= end_date:
        st.warning("시작일은 종료일보다 이전이어야 합니다.")
        return

    query_sig = f"{start_date}_{end_date}_{base_value}"
    should_fetch = run_btn or ("long_term_ad_sig" not in st.session_state)

    if should_fetch:
        status_ph = st.empty()
        prog_bar = st.progress(0)

        df_kospi = fetch_market_breadth_history(
            start_dt=datetime.combine(start_date, datetime.min.time()),
            end_dt=datetime.combine(end_date, datetime.min.time()),
            market="KOSPI",
            base_value=base_value,
            progress_bar=prog_bar,
            status_placeholder=status_ph,
        )
        df_kosdaq = fetch_market_breadth_history(
            start_dt=datetime.combine(start_date, datetime.min.time()),
            end_dt=datetime.combine(end_date, datetime.min.time()),
            market="KOSDAQ",
            base_value=base_value,
            progress_bar=prog_bar,
            status_placeholder=status_ph,
        )

        status_ph.empty()
        prog_bar.empty()

        st.session_state["long_term_kospi_df"] = df_kospi
        st.session_state["long_term_kosdaq_df"] = df_kosdaq
        st.session_state["long_term_ad_sig"] = query_sig
        st.session_state["long_term_ad_base"] = base_value
    else:
        df_kospi = st.session_state.get("long_term_kospi_df", pd.DataFrame())
        df_kosdaq = st.session_state.get("long_term_kosdaq_df", pd.DataFrame())
        if st.session_state.get("long_term_ad_sig") != query_sig:
            st.info("조회 기간 또는 기준값이 변경되었습니다. **[🔄 조회 실행]** 버튼을 눌러 새로 불러오세요.")

    active_base = int(st.session_state.get("long_term_ad_base", base_value))

    if (df_kospi is None or df_kospi.empty) and (df_kosdaq is None or df_kosdaq.empty):
        st.warning("조회된 데이터가 없습니다. 기간을 조정하거나 네트워크/KRX 응답 상태를 확인해 주세요.")
        return

    st.download_button(
        label="📥 KOSPI · KOSDAQ 통합 엑셀 다운로드 (.xlsx)",
        data=to_excel_bytes(df_kospi, df_kosdaq),
        file_name=f"market_ad_kospi_kosdaq_{start_date}_{end_date}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )

    tab_kospi, tab_kosdaq = st.tabs(["📊 KOSPI (기본축: 지수 / 보조축: 누적 순상승)", "📊 KOSDAQ (기본축: 지수 / 보조축: 누적 순상승)"])
    with tab_kospi:
        _render_market_section(df_kospi, "KOSPI", base_value=active_base, index_color="#38bdf8", ad_color="#f59e0b")
    with tab_kosdaq:
        _render_market_section(df_kosdaq, "KOSDAQ", base_value=active_base, index_color="#22c55e", ad_color="#f97316")


if __name__ == "__main__":
    st.set_page_config(page_title=MENU_NAME, layout="wide")
    render()
