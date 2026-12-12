import streamlit as st
import pandas as pd
import numpy as np
import requests
from bs4 import BeautifulSoup
from datetime import datetime, timedelta
import plotly.graph_objects as go
from plotly.subplots import make_subplots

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

MENU_NAME = "시장분석"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Referer": "https://finance.naver.com/",
}


def _fetch_money_trend_from_naver(start_dt: datetime, years: int = 3) -> pd.DataFrame:
    """
    첨부된 신용잔고_예탁금.py의 파싱 구조를 반영한 네이버 증시자금동향 크롤러
    - 대상 URL: https://finance.naver.com/sise/sise_deposit.nhn?&page=
    - 추출 항목: 고객예탁금(col 1), 신용잔고(col 3), 주식형 펀드(col 5), 혼합형 펀드(col 7), 채권형 펀드(col 9)
    """
    url = "https://finance.naver.com/sise/sise_deposit.nhn?&page="
    dictionary = {
        "DEPOSIT": [],      # 고객예탁금
        "CREDIT": [],       # 신용잔고
        "EQUITY_FUND": [],  # 주식형 펀드
        "MIXED_FUND": [],   # 혼합형 펀드
        "BOND_FUND": [],    # 채권형 펀드
    }
    keys = list(dictionary.keys())
    date_list = []
    mask = [0, 1, 3, 5, 7, 9]
    max_pages = max(years * 15, 25)  # 1페이지당 약 20영업일

    for page in range(1, max_pages + 1):
        try:
            res = requests.get(url + str(page), headers=HEADERS, timeout=6)
            html = BeautifulSoup(res.content, "html.parser")
            wrap = html.find("div", {"id": "wrap"})
            if not wrap:
                break
            box = wrap.find("div", {"class": "box_type_m"})
            if not box:
                break

            trs = box.find_all("tr")
            page_oldest_dt = None

            for tr in trs:
                tds = tr.find_all("td")
                count = 0
                row_added_date = False

                for td in tds:
                    txt = td.text.strip()
                    if txt != "0" and len(txt) >= 4:
                        if count == 0:
                            date_str = txt.replace(".", "-")
                            if len(date_str.split("-")[0]) == 2:
                                date_str = f"20{date_str}"
                            if date_str not in date_list:
                                date_list.append(date_str)
                                row_added_date = True
                                try:
                                    page_oldest_dt = datetime.strptime(date_str, "%Y-%m-%d")
                                except ValueError:
                                    pass
                        elif count in mask and row_added_date:
                            temp = int((count - 1) / 2)
                            clean_val = txt.replace("원", "").replace(",", "").strip()
                            try:
                                dictionary[keys[temp]].append(float(clean_val))
                            except ValueError:
                                dictionary[keys[temp]].append(np.nan)
                    count += 1

                # 행 단위 열 개수 불일치 시 해당 행 롤백
                if row_added_date:
                    target_len = len(date_list)
                    if any(len(dictionary[k]) != target_len for k in keys):
                        date_list.pop(-1)
                        for k in keys:
                            if len(dictionary[k]) >= target_len:
                                dictionary[k].pop(-1)

            if page_oldest_dt and page_oldest_dt < start_dt:
                break
        except Exception:
            break

    if not date_list:
        return pd.DataFrame(columns=keys)

    df_money = pd.DataFrame(dictionary, index=pd.to_datetime(date_list))
    df_money = df_money[~df_money.index.duplicated(keep="first")].sort_index()
    return df_money


def _fetch_index_from_pykrx(start_str: str, end_str: str) -> tuple[pd.DataFrame, pd.Series | None]:
    """pykrx로 KOSPI/KOSDAQ 및 KOSPI PBR 조회 (KRX 차단 시 빈 값 반환)"""
    if not HAS_PYKRX:
        return pd.DataFrame(), None

    df_out = pd.DataFrame()
    pbr_series = None

    try:
        kospi = stock.get_index_ohlcv(start_str, end_str, "1001")
        if kospi is not None and not kospi.empty and {"종가", "거래대금"}.issubset(kospi.columns):
            kospi_sub = kospi[["종가", "거래대금"]].copy()
            kospi_sub.columns = ["KOSPI", "KOSPI_TV"]
            kospi_sub.index = pd.to_datetime(kospi_sub.index)
            df_out = kospi_sub
    except Exception:
        pass

    try:
        kosdaq = stock.get_index_ohlcv(start_str, end_str, "2001")
        if kosdaq is not None and not kosdaq.empty and "종가" in kosdaq.columns:
            kosdaq_sub = kosdaq[["종가"]].copy()
            kosdaq_sub.columns = ["KOSDAQ"]
            kosdaq_sub.index = pd.to_datetime(kosdaq_sub.index)
            df_out = kosdaq_sub if df_out.empty else df_out.join(kosdaq_sub, how="outer")
    except Exception:
        pass

    try:
        fund = stock.get_index_fundamental(start_str, end_str, "1001")
        if fund is not None and not fund.empty and "PBR" in fund.columns:
            pbr_series = pd.to_numeric(fund["PBR"], errors="coerce")
            pbr_series.index = pd.to_datetime(pbr_series.index)
    except Exception:
        pbr_series = None

    return df_out, pbr_series


def _fetch_index_from_yfinance(start_dt: datetime, end_dt: datetime) -> pd.DataFrame:
    """pykrx 실패 시 yfinance(^KS11, ^KQ11) 폴백 조회"""
    if not HAS_YFINANCE:
        return pd.DataFrame()

    frames = []
    tickers = {"^KS11": ("KOSPI", "KOSPI_TV"), "^KQ11": ("KOSDAQ", None)}

    for symbol, (close_col, vol_col) in tickers.items():
        try:
            hist = yf.download(
                symbol,
                start=start_dt.strftime("%Y-%m-%d"),
                end=(end_dt + timedelta(days=1)).strftime("%Y-%m-%d"),
                progress=False,
                auto_adjust=False,
            )
            if hist is None or hist.empty:
                continue

            if isinstance(hist.columns, pd.MultiIndex):
                hist.columns = hist.columns.get_level_values(0)

            idx = pd.to_datetime(hist.index).tz_localize(None)
            sub = pd.DataFrame(index=idx)
            sub[close_col] = pd.to_numeric(hist["Close"], errors="coerce").values
            if vol_col and "Volume" in hist.columns:
                sub[vol_col] = (
                    pd.to_numeric(hist["Volume"], errors="coerce").values
                    * pd.to_numeric(hist["Close"], errors="coerce").values
                )
            frames.append(sub)
        except Exception:
            continue

    if not frames:
        return pd.DataFrame()

    merged = frames[0]
    for extra in frames[1:]:
        merged = merged.join(extra, how="outer")
    return merged.sort_index()


@st.cache_data(ttl=3600 * 6, show_spinner=False)
def fetch_market_bottom_data(years: int = 5) -> tuple[pd.DataFrame, str]:
    """시장 저점 지수 산출용 시계열 통합 수집"""
    end_dt = datetime.today()
    start_dt = end_dt - timedelta(days=365 * (years + 1))
    start_str = start_dt.strftime("%Y%m%d")
    end_str = end_dt.strftime("%Y%m%d")

    sources = []
    df, pbr_series = _fetch_index_from_pykrx(start_str, end_str)

    if not df.empty and "KOSPI" in df.columns and df["KOSPI"].notna().any():
        sources.append("KRX(pykrx)")
    else:
        yf_df = _fetch_index_from_yfinance(start_dt, end_dt)
        if not yf_df.empty:
            df = yf_df if df.empty else yf_df.combine_first(df)
            sources.append("Yahoo Finance")

    if df.empty:
        return pd.DataFrame(), "데이터 조회 실패"

    df.index = pd.to_datetime(df.index)
    df = df.sort_index()

    for col in ["KOSPI", "KOSDAQ", "KOSPI_TV"]:
        if col not in df.columns:
            df[col] = np.nan

    # PBR 병합 (없을 경우 500일 이격도 근사치)
    if pbr_series is not None and not pbr_series.dropna().empty:
        df = df.join(pbr_series.rename("PBR"), how="left")
        df["PBR"] = df["PBR"].ffill()
    else:
        kospi_base = df["KOSPI"].rolling(500, min_periods=60).mean()
        df["PBR"] = (df["KOSPI"] / kospi_base).replace([np.inf, -np.inf], np.nan)
        sources.append("PBR 근사치")

    # 20일 실현변동성 및 20일 평균 거래대금
    df["RET"] = df["KOSPI"].pct_change()
    df["RVOL_20"] = df["RET"].rolling(20).std() * np.sqrt(252) * 100
    df["TV_MA20"] = df["KOSPI_TV"].rolling(20, min_periods=5).mean()

    # 첨부 코드 기반 네이버 증시자금동향 병합
    df_money = _fetch_money_trend_from_naver(start_dt, years=years)
    if not df_money.empty:
        df = df.join(df_money, how="left")
        for col in ["DEPOSIT", "CREDIT", "EQUITY_FUND", "MIXED_FUND", "BOND_FUND"]:
            df[col] = df[col].ffill()
        sources.append("네이버 증시자금(예탁금·신용잔고)")
    else:
        for col in ["DEPOSIT", "CREDIT", "EQUITY_FUND", "MIXED_FUND", "BOND_FUND"]:
            df[col] = np.nan

    return df, " / ".join(sources) if sources else "기본"


def calculate_bottom_index(df: pd.DataFrame, window: int = 500, weights: dict = None) -> pd.DataFrame:
    """각 지표를 과거 window 거래일 기준 백분위 순위(0~100점)로 변환 후 가중 평균"""
    if df.empty:
        return df

    if weights is None:
        weights = {
            "TV_MA20": 0.20,
            "DEPOSIT": 0.20,
            "CREDIT": 0.25,
            "RVOL_20": 0.15,
            "PBR": 0.20,
        }

    res = df.copy()
    min_p = min(60, max(10, window // 5))

    def _low_is_bottom(s: pd.Series) -> pd.Series:
        s_num = pd.to_numeric(s, errors="coerce")
        if s_num.notna().sum() < min_p:
            return pd.Series(np.nan, index=s.index)
        return (1.0 - s_num.rolling(window, min_periods=min_p).rank(pct=True)) * 100.0

    def _high_is_bottom(s: pd.Series) -> pd.Series:
        s_num = pd.to_numeric(s, errors="coerce")
        if s_num.notna().sum() < min_p:
            return pd.Series(np.nan, index=s.index)
        return s_num.rolling(window, min_periods=min_p).rank(pct=True) * 100.0

    res["SCORE_TV"] = _low_is_bottom(res["TV_MA20"])
    res["SCORE_DEPOSIT"] = _low_is_bottom(res["DEPOSIT"])
    res["SCORE_CREDIT"] = _low_is_bottom(res["CREDIT"])
    res["SCORE_PBR"] = _low_is_bottom(res["PBR"])
    res["SCORE_VOL"] = _high_is_bottom(res["RVOL_20"])

    # 신용잔고 바닥 대비 증가율 (%) 계산 (첨부 파일 기준: 바닥 대비 +15% 이상 시 시장 조심)
    rolling_credit_min = res["CREDIT"].rolling(window, min_periods=20).min()
    res["CREDIT_FROM_MIN_PCT"] = ((res["CREDIT"] - rolling_credit_min) / rolling_credit_min) * 100.0

    score_cols = {
        "TV_MA20": "SCORE_TV",
        "DEPOSIT": "SCORE_DEPOSIT",
        "CREDIT": "SCORE_CREDIT",
        "RVOL_20": "SCORE_VOL",
        "PBR": "SCORE_PBR",
    }

    weighted_sum = pd.Series(0.0, index=res.index)
    valid_weight_sum = pd.Series(0.0, index=res.index)

    for key, col in score_cols.items():
        w = weights.get(key, 0.0)
        valid_mask = res[col].notna()
        weighted_sum += res[col].fillna(0.0) * w
        valid_weight_sum += valid_mask.astype(float) * w

    res["BOTTOM_INDEX"] = np.where(valid_weight_sum > 0, weighted_sum / valid_weight_sum, np.nan)
    return res


def render():
    """app.py에서 호출하는 메인 렌더링 함수"""
    st.title(f"📊 {MENU_NAME} : 한국 증시 저점 신호 지수")
    st.caption("고객예탁금, 신용잔고, 거래대금, 변동성, PBR을 결합해 시장의 과매도(저점) 및 신용 과열 구간을 진단합니다.")

    with st.expander("⚙️ 분석 기간 및 기준선 설정", expanded=False):
        col1, col2, col3, col4 = st.columns(4)
        with col1:
            target_market = st.selectbox("비교 기준 지수", ["KOSPI", "KOSDAQ"], index=0)
        with col2:
            lookback_years = st.slider("차트 조회 기간 (년)", min_value=1, max_value=5, value=2)
        with col3:
            norm_window = st.selectbox("백분위/바닥 산출 기준 (거래일)", [250, 500, 750], index=0)
        with col4:
            buy_threshold = st.slider("강력 매수(저점) 기준선", min_value=65, max_value=90, value=78)

    with st.spinner("시장 지수 및 증시자금(예탁금·신용잔고) 데이터를 불러오는 중입니다..."):
        raw_df, data_source = fetch_market_bottom_data(years=5)
        full_df = calculate_bottom_index(raw_df, window=norm_window)

    st.caption(f"데이터 소스: {data_source}")

    if full_df.empty or target_market not in full_df.columns:
        st.warning("지수 시계열 데이터를 가져오지 못했습니다. 네트워크 상태를 확인해주세요.")
        return

    cutoff_date = datetime.today() - timedelta(days=365 * lookback_years)
    plot_df = full_df[full_df.index >= cutoff_date].dropna(subset=[target_market, "BOTTOM_INDEX"])

    if len(plot_df) < 2:
        st.warning("선택한 기간에 표시할 유효 데이터가 부족합니다.")
        return

    latest = plot_df.iloc[-1]
    prev = plot_df.iloc[-2]
    latest_date = plot_df.index[-1].strftime("%Y-%m-%d")

    # 신용잔고 바닥 대비 증가율 경고 배너 (첨부 코드 주석 기준 반영)
    credit_inc = latest.get("CREDIT_FROM_MIN_PCT", np.nan)
    if pd.notna(credit_inc) and credit_inc >= 15.0:
        st.warning(
            f"⚠️ **신용잔고 과열 경계:** 현재 신용잔고가 기준 기간 최저점 대비 **+{credit_inc:.1f}%** 상승했습니다. "
            "(바닥 대비 +15% 이상 구간은 레버리지 부담에 따른 시장 조정 주의 구간입니다.)"
        )

    st.subheader(f"📌 현재 시장 저점 지수 진단 ({latest_date} 기준)")
    m1, m2, m3, m4, m5, m6 = st.columns(6)

    curr_score = float(latest["BOTTOM_INDEX"])
    diff_score = curr_score - float(prev["BOTTOM_INDEX"])

    if curr_score >= buy_threshold:
        status_label = "🟢 강력 매수 구간"
    elif curr_score >= 60:
        status_label = "🟡 관심/분할매수"
    elif curr_score <= 25:
        status_label = "🔴 과열/경계 구간"
    else:
        status_label = "⚪ 중립 구간"

    def _fmt_metric(val, fmt_str, suffix=""):
        return f"{fmt_str.format(val)}{suffix}" if pd.notna(val) else "N/A"

    # 네이버 증시자금동향 단위는 '억원'이므로 10,000으로 나누어 '조원' 표시
    deposit_tril = latest["DEPOSIT"] / 10000 if pd.notna(latest["DEPOSIT"]) else np.nan
    credit_tril = latest["CREDIT"] / 10000 if pd.notna(latest["CREDIT"]) else np.nan
    credit_delta_str = (
        f"{credit_tril:.1f}조 (바닥+{credit_inc:.1f}%)"
        if pd.notna(credit_tril) and pd.notna(credit_inc)
        else _fmt_metric(credit_tril, "{:.1f}", "조원")
    )

    m1.metric("통합 저점 지수", f"{curr_score:.1f} 점", f"{diff_score:+.1f}p ({status_label})")
    m2.metric("① 예탁금 점수", _fmt_metric(latest["SCORE_DEPOSIT"], "{:.0f}", "점"), _fmt_metric(deposit_tril, "{:.1f}", "조원"), delta_color="off")
    m3.metric("② 거래대금 점수", _fmt_metric(latest["SCORE_TV"], "{:.0f}", "점"), _fmt_metric(latest["TV_MA20"] / 1e12 if pd.notna(latest["TV_MA20"]) else np.nan, "{:.1f}", "조(20일)"), delta_color="off")
    m4.metric("③ 신용잔고 점수", _fmt_metric(latest["SCORE_CREDIT"], "{:.0f}", "점"), credit_delta_str, delta_color="off")
    m5.metric("④ 변동성 점수", _fmt_metric(latest["SCORE_VOL"], "{:.0f}", "점"), _fmt_metric(latest["RVOL_20"], "{:.1f}", "%"), delta_color="off")
    m6.metric("⑩ PBR 점수", _fmt_metric(latest["SCORE_PBR"], "{:.0f}", "점"), _fmt_metric(latest["PBR"], "{:.2f}", "배"), delta_color="off")

    # --- 메인 2단 비교 차트 ---
    fig = make_subplots(
        rows=2,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.06,
        row_heights=[0.58, 0.42],
        subplot_titles=(
            f"{target_market} 지수 추이 및 저점 신호 발생 시점",
            "한국 증시 저점 신호 지수 (0~100점, 높을수록 공포/바닥 근접)",
        ),
    )

    fig.add_trace(
        go.Scatter(x=plot_df.index, y=plot_df[target_market], name=target_market, line=dict(color="#38bdf8", width=2)),
        row=1, col=1,
    )

    fig.add_trace(
        go.Scatter(
            x=plot_df.index,
            y=plot_df["BOTTOM_INDEX"],
            name="저점 신호 지수",
            line=dict(color="#f59e0b", width=1.8),
            fill="tozeroy",
            fillcolor="rgba(245, 158, 11, 0.15)",
        ),
        row=2, col=1,
    )

    fig.add_hline(y=buy_threshold, line_dash="dash", line_color="#ef4444", annotation_text=f"저점 매수선 ({buy_threshold}점)", row=2, col=1)
    fig.add_hline(y=25, line_dash="dot", line_color="#22c55e", annotation_text="과열 경계선 (25점)", row=2, col=1)

    buy_signals = plot_df[plot_df["BOTTOM_INDEX"] >= buy_threshold]
    if not buy_signals.empty:
        fig.add_trace(
            go.Scatter(
                x=buy_signals.index,
                y=buy_signals[target_market],
                mode="markers",
                name=f"저점 신호 ({buy_threshold}점↑)",
                marker=dict(color="#ef4444", size=6, symbol="circle"),
            ),
            row=1, col=1,
        )

    fig.update_layout(
        height=680,
        template="plotly_dark",
        hovermode="x unified",
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
        margin=dict(l=20, r=20, t=50, b=20),
    )
    fig.update_yaxes(title_text="지수 (pt)", row=1, col=1)
    fig.update_yaxes(title_text="저점 점수 (0~100)", range=[0, 105], row=2, col=1)
    st.plotly_chart(fig, use_container_width=True)

    # --- 하단 탭: 신용잔고·예탁금 직접 추이 포함 ---
    tab1, tab2, tab3 = st.tabs(["💰 신용잔고·예탁금 vs 지수", "📈 개별 신호 점수 추이", "📋 최근 일별 데이터 테이블"])

    with tab1:
        fig_money = make_subplots(specs=[[{"secondary_y": True}]])
        if plot_df["CREDIT"].notna().any():
            fig_money.add_trace(
                go.Scatter(x=plot_df.index, y=plot_df["CREDIT"] / 10000, name="신용잔고 (조원)", line=dict(color="#60a5fa", width=2)),
                secondary_y=False,
            )
        if plot_df["DEPOSIT"].notna().any():
            fig_money.add_trace(
                go.Scatter(x=plot_df.index, y=plot_df["DEPOSIT"] / 10000, name="고객예탁금 (조원)", line=dict(color="#34d399", width=1.8, dash="dot")),
                secondary_y=False,
            )
        fig_money.add_trace(
            go.Scatter(x=plot_df.index, y=plot_df[target_market], name=target_market, line=dict(color="#f87171", width=1.8)),
            secondary_y=True,
        )
        fig_money.update_layout(
            height=420,
            template="plotly_dark",
            hovermode="x unified",
            legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
            margin=dict(l=20, r=20, t=30, b=20),
        )
        fig_money.update_yaxes(title_text="자금 규모 (조원)", secondary_y=False)
        fig_money.update_yaxes(title_text=f"{target_market} 지수", secondary_y=True)
        st.plotly_chart(fig_money, use_container_width=True)

    with tab2:
        fig_sub = go.Figure()
        sub_items = [
            ("SCORE_DEPOSIT", "① 예탁금 감소 점수"),
            ("SCORE_TV", "② 거래대금 감소 점수"),
            ("SCORE_CREDIT", "③ 신용잔고 감소 점수"),
            ("SCORE_VOL", "④ 변동성 상승 점수"),
            ("SCORE_PBR", "⑩ PBR 점수"),
        ]
        for col, label in sub_items:
            if col in plot_df.columns and plot_df[col].notna().any():
                fig_sub.add_trace(go.Scatter(x=plot_df.index, y=plot_df[col], name=label, mode="lines"))

        fig_sub.update_layout(
            height=400,
            template="plotly_dark",
            hovermode="x unified",
            yaxis=dict(title="점수 (0~100)", range=[0, 105]),
            margin=dict(l=20, r=20, t=30, b=20),
        )
        st.plotly_chart(fig_sub, use_container_width=True)

    with tab3:
        display_cols = [
            c for c in ["KOSPI", "KOSDAQ", "BOTTOM_INDEX", "DEPOSIT", "CREDIT", "CREDIT_FROM_MIN_PCT", "EQUITY_FUND", "PBR", "RVOL_20"]
            if c in plot_df.columns
        ]
        display_df = plot_df[display_cols].sort_index(ascending=False).head(30).copy()

        rename_map = {
            "KOSPI": "코스피",
            "KOSDAQ": "코스닥",
            "BOTTOM_INDEX": "저점지수(점)",
            "DEPOSIT": "예탁금(억)",
            "CREDIT": "신용잔고(억)",
            "CREDIT_FROM_MIN_PCT": "신용바닥대비(%)",
            "EQUITY_FUND": "주식형펀드(억)",
            "PBR": "코스피PBR",
            "RVOL_20": "변동성(%)",
        }
        display_df = display_df.rename(columns=rename_map)

        fmt_dict = {
            "코스피": "{:,.2f}",
            "코스닥": "{:,.2f}",
            "저점지수(점)": "{:.1f}",
            "예탁금(억)": "{:,.0f}",
            "신용잔고(억)": "{:,.0f}",
            "신용바닥대비(%)": "{:+.1f}%",
            "주식형펀드(억)": "{:,.0f}",
            "코스피PBR": "{:.2f}",
            "변동성(%)": "{:.1f}",
        }
        active_fmt = {k: v for k, v in fmt_dict.items() if k in display_df.columns}
        st.dataframe(display_df.style.format(active_fmt, na_rep="-"), use_container_width=True)


if __name__ == "__main__":
    st.set_page_config(page_title=MENU_NAME, layout="wide")
    render()
