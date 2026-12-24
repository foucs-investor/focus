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
# 1. 메뉴명 및 기본 설정 정의
# ==============================================================================
MENU_NAME = "시장분석(단기·등락추이)"
KST = ZoneInfo("Asia/Seoul")
DEFAULT_BASE_VALUE = 1000


# ==============================================================================
# 2. 데이터 수집 함수 (KOSPI · KOSDAQ 지수 및 일별 상승/하락/보합 종목수)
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
    market: str,
    base_value: int = DEFAULT_BASE_VALUE,
    progress_bar=None,
    status_placeholder=None,
    step_offset: int = 0,
    total_steps: int = 1,
) -> pd.DataFrame:
    """특정 시장(KOSPI 또는 KOSDAQ)의 지수 및 기준값 기반 누적 등락추이를 계산합니다."""
    start_str = start_dt.strftime("%Y%m%d")
    end_str = end_dt.strftime("%Y%m%d")

    trading_dates = _fetch_trading_dates(start_str, end_str)
    if not trading_dates:
        return pd.DataFrame()

    rows: list[dict] = []
    days_len = len(trading_dates)

    for idx, d_str in enumerate(trading_dates):
        cur_step = step_offset + idx + 1
        if status_placeholder is not None and (idx % 5 == 0 or idx == days_len - 1):
            status_placeholder.text(
                f"[{market}] 일별 등락 종목수 수집 중... ({idx + 1}/{days_len} 거래일 · {d_str})"
            )
        if progress_bar is not None:
            progress_bar.progress(min(1.0, cur_step / max(1, total_steps)))

        rec = _fetch_single_day_breadth(d_str, market=market)
        if rec is not None:
            rows.append(rec)

    if not rows:
        return pd.DataFrame()

    df = pd.DataFrame(rows).drop_duplicates("Date").set_index("Date").sort_index()

    # 기준지수 결합 (기본축)
    bench_s = _fetch_index_series(start_str, end_str, market)
    if not bench_s.empty:
        df["INDEX"] = bench_s.reindex(df.index).ffill()
    else:
        df["INDEX"] = np.nan

    # 기준값(1,000) 기반 일별 순등락 누적 추이 산출 (보조축)
    df["NET_AD"] = df["ADV"] - df["DEC"]
    df["AD_LINE_BASE"] = base_value + df["NET_AD"].cumsum()
    df["ADV_PCT"] = (df["ADV"] / df["TOTAL"]) * 100.0
    df["DEC_PCT"] = (df["DEC"] / df["TOTAL"]) * 100.0

    return df


# ==============================================================================
# 3. 엑셀 변환 함수 (KOSPI · KOSDAQ 시트 분리 저장)
# ==============================================================================
def to_excel_bytes(df_kospi: pd.DataFrame, df_kosdaq: pd.DataFrame, base_value: int) -> io.BytesIO:
    output = io.BytesIO()

    def _format_export(df: pd.DataFrame, mkt_name: str) -> pd.DataFrame:
        exp = df[["INDEX", "ADV", "DEC", "UNCH", "TOTAL", "NET_AD", "AD_LINE_BASE"]].copy()
        exp.index = exp.index.strftime("%Y-%m-%d")
        exp.index.name = "날짜"
        exp.columns = [
            f"{mkt_name}_지수",
            "상승종목수",
            "하락종목수",
            "보합종목수",
            "전체종목수",
            "일별순등락(상승-하락)",
            f"누적추이(기준={base_value:,})",
        ]
        return exp

    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        if df_kospi is not None and not df_kospi.empty:
            _format_export(df_kospi, "KOSPI").to_excel(writer, sheet_name="KOSPI")
        if df_kosdaq is not None and not df_kosdaq.empty:
            _format_export(df_kosdaq, "KOSDAQ").to_excel(writer, sheet_name="KOSDAQ")

    output.seek(0)
    return output


# ==============================================================================
# 4. 이중축 차트 생성 함수 (기본축: 지수 / 보조축: 기준값 1,000 누적 등락추이)
# ==============================================================================
def build_dual_axis_chart(df: pd.DataFrame, market_name: str, base_value: int) -> go.Figure:
    fig = make_subplots(
        rows=2,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.10,
        row_heights=[0.72, 0.28],
        subplot_titles=(
            f"{market_name} 지수(기본축) vs 누적 등락주선 추이(보조축 · 기준={base_value:,})",
            f"{market_name} 일별 순등락 종목수 (상승 - 하락)",
        ),
        specs=[[{"secondary_y": True}], [{"secondary_y": False}]],
    )

    # [상단 차트 - 기본축(왼쪽)]: 시장 지수
    if df["INDEX"].notna().any():
        fig.add_trace(
            go.Scatter(
                x=df.index,
                y=df["INDEX"],
                name=f"{market_name} 지수 (기본축)",
                line=dict(color="#38bdf8", width=2.4),
                hovertemplate="날짜: %{x|%Y-%m-%d}<br>지수: %{y:,.2f} pt<extra></extra>",
            ),
            row=1, col=1, secondary_y=False,
        )

    # [상단 차트 - 보조축(오른쪽)]: 기준값 1,000 누적 등락추이
    fig.add_trace(
        go.Scatter(
            x=df.index,
            y=df["AD_LINE_BASE"],
            name=f"누적 등락추이 (보조축 · 기준 {base_value:,})",
            line=dict(color="#f97316", width=2.2),
            hovertemplate="날짜: %{x|%Y-%m-%d}<br>누적추이: %{y:,.0f}<extra></extra>",
        ),
        row=1, col=1, secondary_y=True,
    )

    # 보조축 기준선(1,000) 표시
    fig.add_hline(
        y=base_value,
        line_dash="dot",
        line_color="#94a3b8",
        line_width=1.2,
        annotation_text=f"기준선 ({base_value:,})",
        annotation_position="bottom right",
        row=1, col=1, secondary_y=True,
    )

    # [하단 차트]: 일별 순등락(상승 - 하락) 막대
    bar_colors = ["#ef4444" if v >= 0 else "#3b82f6" for v in df["NET_AD"]]
    fig.add_trace(
        go.Bar(
            x=df.index,
            y=df["NET_AD"],
            name="일별 순등락 (상승-하락)",
            marker_color=bar_colors,
            hovertemplate="날짜: %{x|%Y-%m-%d}<br>순등락: %{y:+,.0f}종목<extra></extra>",
        ),
        row=2, col=1,
    )
    fig.add_hline(y=0, line_color="#64748b", line_width=1, row=2, col=1)

    fig.update_layout(
        height=600,
        template="plotly_dark",
        hovermode="x unified",
        legend=dict(orientation="h", yanchor="bottom", y=1.03, xanchor="right", x=1),
        margin=dict(l=45, r=45, t=65, b=30),
    )

    # 축 라벨 설정 (기본축 = 지수, 보조축 = 누적 등락추이)
    fig.update_yaxes(
        title_text=f"{market_name} 지수 (pt)",
        title_font=dict(color="#38bdf8"),
        tickfont=dict(color="#38bdf8"),
        row=1, col=1, secondary_y=False,
    )
    fig.update_yaxes(
        title_text=f"누적 등락추이 (기준={base_value:,})",
        title_font=dict(color="#f97316"),
        tickfont=dict(color="#f97316"),
        showgrid=False,
        row=1, col=1, secondary_y=True,
    )
    fig.update_yaxes(title_text="순등락(종목수)", row=2, col=1)

    return fig


코드를 사용할 때는 주의가 필요합니다.

==============================================================================


5. 시장별 요약 카드 및 차트/테이블 렌더링 헬퍼


==============================================================================

def _render_market_section(df: pd.DataFrame, market_name: str, base_value: int):
if df is None or df.empty:
st.warning(f"{market_name} 데이터를 불러오지 못했습니다.")
return
latest = df.iloc[-1]
latest_date = df.index[-1].strftime("%Y-%m-%d")
cum_diff = int(latest["AD_LINE_BASE"] - base_value)
st.subheader(f"📌 {market_name} 요약 ({latest_date} 기준)")
m1, m2, m3, m4, m5 = st.columns(5)
m1.metric(
f"{market_name} 지수",
f"{latest['INDEX']:,.2f}" if pd.notna(latest["INDEX"]) else "N/A",
)
m2.metric("상승 종목수", f"{int(latest['ADV']):,}개", f"{latest['ADV_PCT']:.1f}%")
m3.metric("하락 종목수", f"{int(latest['DEC']):,}개", f"{latest['DEC_PCT']:.1f}%", delta_color="inverse")
m4.metric("일별 순등락 (상승-하락)", f"{int(latest['NET_AD']):+,}개", f"보합 {int(latest['UNCH']):,}개", delta_color="off")
m5.metric(
f"누적 추이 (기준 {base_value:,})",
f"{int(latest['AD_LINE_BASE']):,}",
f"{cum_diff:+,} (기준 대비)",
)
fig = build_dual_axis_chart(df, market_name, base_value)
st.plotly_chart(fig, use_container_width=True)
with st.expander(f"📋 {market_name} 일별 상세 데이터 보기"):
disp = df[["INDEX", "ADV", "DEC", "UNCH", "NET_AD", "AD_LINE_BASE"]].sort_index(ascending=False).copy()
disp.columns = [
f"{market_name} 지수",
"상승종목수",
"하락종목수",
"보합종목수",
"순등락(상승-하락)",
f"누적추이(기준={base_value:,})",
]
st.dataframe(
disp.style.format(
{
f"{market_name} 지수": "{:,.2f}",
"상승종목수": "{:,.0f}",
"하락종목수": "{:,.0f}",
"보합종목수": "{:,.0f}",
"순등락(상승-하락)": "{:+,.0f}",
f"누적추이(기준={base_value:,})": "{:,.0f}",
},
na_rep="-",
),
use_container_width=True,
)

==============================================================================


6. Streamlit 메인 화면 렌더링


==============================================================================

def render():
st.title(f"📈 {MENU_NAME} : 코스피 · 코스닥 누적 등락주선")
st.caption(
"기본 조회 기간은 최근 3개월이며, 코스피와 코스닥 각각 기준값 1,000에서 출발해 "
"상승종목수 - 하락종목수를 일별로 누적 산출하고 각 지수(기본축)와 이중축(보조축)으로 비교합니다."
)
if not HAS_PYKRX:
st.error("pykrx 라이브러리가 설치되어 있지 않습니다. pip install pykrx 후 다시 실행해 주세요.")
return
now_kst = datetime.now(KST).replace(tzinfo=None)
# 기본값: 최근 3개월
default_start = (pd.Timestamp(now_kst) - pd.DateOffset(months=3)).date()
default_end = now_kst.date()
with st.expander("⚙️ 조회 기간 및 기준값 설정", expanded=True):
c1, c2, c3, c4 = st.columns([1.4, 1.4, 1.2, 1.0])
with c1:
start_date = st.date_input(
"시작일 (기본: 3개월 전)",
value=default_start,
max_value=default_end,
key="breadth_3m_start_date",
)
with c2:
end_date = st.date_input(
"종료일",
value=default_end,
min_value=start_date,
max_value=default_end,
key="breadth_3m_end_date",
)
with c3:
base_value = st.number_input(
"시작 기준값 (기본: 1,000)",
min_value=0,
max_value=100000,
value=DEFAULT_BASE_VALUE,
step=100,
key="breadth_3m_base_value",
)
with c4:
st.write("")
st.write("")
run_btn = st.button("🔄 조회 실행", type="primary", use_container_width=True)
if start_date >= end_date:
st.warning("시작일은 종료일보다 이전이어야 합니다.")
return
query_sig = f"{start_date}{end_date}{base_value}"
should_fetch = run_btn or ("breadth_3m_sig" not in st.session_state)
if should_fetch:
start_dt = datetime.combine(start_date, datetime.min.time())
end_dt = datetime.combine(end_date, datetime.min.time())
t_dates = _fetch_trading_dates(start_dt.strftime("%Y%m%d"), end_dt.strftime("%Y%m%d"))
total_steps = max(1, len(t_dates) * 2)
status_ph = st.empty()
prog_bar = st.progress(0)
df_kospi = fetch_market_breadth_history(
start_dt=start_dt,
end_dt=end_dt,
market="KOSPI",
base_value=int(base_value),
progress_bar=prog_bar,
status_placeholder=status_ph,
step_offset=0,
total_steps=total_steps,
)
df_kosdaq = fetch_market_breadth_history(
start_dt=start_dt,
end_dt=end_dt,
market="KOSDAQ",
base_value=int(base_value),
progress_bar=prog_bar,
status_placeholder=status_ph,
step_offset=len(t_dates),
total_steps=total_steps,
)
status_ph.empty()
prog_bar.empty()
st.session_state["breadth_3m_kospi"] = df_kospi
st.session_state["breadth_3m_kosdaq"] = df_kosdaq
st.session_state["breadth_3m_sig"] = query_sig
st.session_state["breadth_3m_active_base"] = int(base_value)
else:
df_kospi = st.session_state.get("breadth_3m_kospi", pd.DataFrame())
df_kosdaq = st.session_state.get("breadth_3m_kosdaq", pd.DataFrame())
if st.session_state.get("breadth_3m_sig") != query_sig:
st.info("설정이 변경되었습니다. [🔄 조회 실행] 버튼을 눌러 새로 불러오세요.")
active_base = st.session_state.get("breadth_3m_active_base", int(base_value))
if (df_kospi is None or df_kospi.empty) and (df_kosdaq is None or df_kosdaq.empty):
st.warning("조회된 데이터가 없습니다. 기간을 조정하거나 네트워크/KRX 응답 상태를 확인해 주세요.")
return
# 코스피 · 코스닥 통합 엑셀 다운로드 버튼
st.download_button(
label="📥 코스피·코스닥 일별 데이터 엑셀 다운로드 (.xlsx)",
data=to_excel_bytes(df_kospi, df_kosdaq, active_base),
file_name=f"kospi_kosdaq_adline_{start_date}_{end_date}.xlsx",
mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
)
st.divider()
_render_market_section(df_kospi, "KOSPI", active_base)
st.divider()
_render_market_section(df_kosdaq, "KOSDAQ", active_base)
if name == "main":
st.set_page_config(page_title=MENU_NAME, layout="wide")
render()
