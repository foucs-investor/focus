from datetime import datetime, timedelta
import io
import json
import os
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import requests
import streamlit as st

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


def _get_secret(key: str, default: str = "") -> str:
    try:
        if hasattr(st, "secrets") and key in st.secrets:
            val = str(st.secrets[key]).strip()
            if val:
                return val
    except Exception:
        pass
    return str(os.environ.get(key, default)).strip()


# ==============================================================================
# 2. 지수 조회 함수 (보조 폴백: yfinance)
# ==============================================================================
@st.cache_data(ttl=3600 * 6, show_spinner=False)
def _fetch_index_series_yf(start_str: str, end_str: str, market: str) -> pd.Series:
    """yfinance로 KOSPI(^KS11) / KOSDAQ(^KQ11) 지수 일별 종가를 조회합니다."""
    if not HAS_YFINANCE:
        return pd.Series(dtype=float)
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


# ==============================================================================
# 3. 데이터 정규화 & 키움증권 MCP / REST API 조회 ([0251] 시장별 등락종목수 추이)
# ==============================================================================
def _normalize_breadth_df(
    raw_df: pd.DataFrame,
    market: str,
    start_dt: datetime,
    end_dt: datetime,
    base_value: int,
) -> pd.DataFrame:
    """MCP/API/업로드 원본 DataFrame을 표준 컬럼으로 정규화하고 누적 AD 추이를 계산합니다."""
    if raw_df is None or raw_df.empty:
        return pd.DataFrame()

    df = raw_df.copy()
    col_map: dict[str, str] = {}
    for c in df.columns:
        cn = str(c).strip().replace(" ", "").lower()
        if any(k in cn for k in ["일자", "날짜", "dt", "date", "bas_dt", "stnd_date"]):
            col_map["Date"] = c
        elif any(k in cn for k in ["상승", "adv", "up", "uplmt", "rise"]):
            if "상한" not in cn:
                col_map["ADV"] = c
        elif any(k in cn for k in ["하락", "dec", "down", "dnlmt", "fall"]):
            if "하한" not in cn:
                col_map["DEC"] = c
        elif any(k in cn for k in ["보합", "unch", "flat", "steady"]):
            col_map["UNCH"] = c
        elif any(k in cn for k in ["지수", "현재가", "종가", "index", "close"]):
            col_map["INDEX"] = c

    if "Date" not in col_map or "ADV" not in col_map or "DEC" not in col_map:
        return pd.DataFrame()

    out = pd.DataFrame()
    out["Date"] = pd.to_datetime(
        df[col_map["Date"]].astype(str).str.replace(".", "-", regex=False).str.replace("/", "-", regex=False),
        errors="coerce",
    )
    out["ADV"] = pd.to_numeric(
        df[col_map["ADV"]].astype(str).str.replace(",", "", regex=False).str.replace("+", "", regex=False),
        errors="coerce",
    )
    out["DEC"] = pd.to_numeric(
        df[col_map["DEC"]].astype(str).str.replace(",", "", regex=False).str.replace("-", "", regex=False),
        errors="coerce",
    )
    if "UNCH" in col_map:
        out["UNCH"] = pd.to_numeric(
            df[col_map["UNCH"]].astype(str).str.replace(",", "", regex=False),
            errors="coerce",
        ).fillna(0)
    else:
        out["UNCH"] = 0

    if "INDEX" in col_map:
        out["INDEX"] = pd.to_numeric(
            df[col_map["INDEX"]].astype(str).str.replace(",", "", regex=False).str.replace("+", "", regex=False).str.replace("-", "", regex=False),
            errors="coerce",
        )
    else:
        out["INDEX"] = np.nan

    out = out.dropna(subset=["Date", "ADV", "DEC"])
    out = out[(out["Date"] >= pd.Timestamp(start_dt)) & (out["Date"] <= pd.Timestamp(end_dt))]
    if out.empty:
        return pd.DataFrame()

    out = out.drop_duplicates("Date").set_index("Date").sort_index()
    out["TOTAL"] = out["ADV"] + out["DEC"] + out["UNCH"]

    if out["INDEX"].isna().all():
        bench_s = _fetch_index_series_yf(start_dt.strftime("%Y%m%d"), end_dt.strftime("%Y%m%d"), market)
        if not bench_s.empty:
            out["INDEX"] = bench_s.reindex(out.index).ffill()

    # 일별 순상승 = 상승종목수 - 하락종목수
    out["NET_AD"] = out["ADV"] - out["DEC"]
    # 기준값(기본 1000)에서 출발하는 누적 AD 추이
    out["AD_CUM_INDEX"] = base_value + out["NET_AD"].cumsum()
    out["ADV_PCT"] = np.where(out["TOTAL"] > 0, (out["ADV"] / out["TOTAL"]) * 100.0, 0.0)
    out["DEC_PCT"] = np.where(out["TOTAL"] > 0, (out["DEC"] / out["TOTAL"]) * 100.0, 0.0)
    out["ADR_20"] = (
        out["ADV"].rolling(20, min_periods=5).sum()
        / out["DEC"].rolling(20, min_periods=5).sum().replace(0, np.nan)
    ) * 100.0
    return out


def _extract_rows_from_mcp_payload(payload) -> list[dict]:
    """다양한 MCP 응답 형태(REST 래퍼, JSON-RPC 2.0, content 텍스트 JSON)에서 레코드 목록을 추출합니다."""
    if isinstance(payload, list):
        return [r for r in payload if isinstance(r, dict)]

    if not isinstance(payload, dict):
        return []

    # JSON-RPC 2.0 result 래퍼 해제
    if "result" in payload and isinstance(payload["result"], dict):
        result = payload["result"]
        if isinstance(result.get("structuredContent"), dict):
            rows = _extract_rows_from_mcp_payload(result["structuredContent"])
            if rows:
                return rows
        content = result.get("content")
        if isinstance(content, list):
            for item in content:
                if isinstance(item, dict) and isinstance(item.get("text"), str):
                    try:
                        parsed = json.loads(item["text"])
                        rows = _extract_rows_from_mcp_payload(parsed)
                        if rows:
                            return rows
                    except Exception:
                        continue

    for key in ("data", "items", "rows", "output", "records", "series", "result"):
        val = payload.get(key)
        if isinstance(val, list):
            return [r for r in val if isinstance(r, dict)]
        if isinstance(val, dict):
            rows = _extract_rows_from_mcp_payload(val)
            if rows:
                return rows

    return []


def _fetch_from_kiwoom_mcp(
    start_dt: datetime,
    end_dt: datetime,
    market: str,
    mcp_url: str,
    mcp_token: str = "",
    tool_name: str = "kiwoom_0251_breadth",
) -> tuple[pd.DataFrame, str]:
    """
    키움증권 MCP 서버에서 [0251] 시장별 등락종목수 추이를 조회합니다.
    1차: JSON-RPC 2.0 (tools/call) / 2차: 단순 REST POST / SSE 응답 모두 지원
    """
    if not mcp_url:
        return pd.DataFrame(), "KIWOOM_MCP_URL 미설정"

    mrkt_tp = "001" if market == "KOSPI" else "101"
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    if mcp_token:
        headers["Authorization"] = f"Bearer {mcp_token}"

    arguments = {
        "screen": "0251",
        "market": market,
        "mrkt_tp": mrkt_tp,
        "start_date": start_dt.strftime("%Y%m%d"),
        "end_date": end_dt.strftime("%Y%m%d"),
    }

    requests_plan = [
        (
            "JSON-RPC",
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": tool_name, "arguments": arguments},
            },
        ),
        ("REST", arguments),
    ]

    last_err = ""
    for mode, body in requests_plan:
        try:
            resp = requests.post(mcp_url, json=body, headers=headers, timeout=20)
            if resp.status_code != 200:
                last_err = f"{mode} HTTP {resp.status_code}: {resp.text[:160]}"
                continue

            text = resp.text.strip()
            if "data:" in text and not text.startswith("{"):
                data_lines = [
                    line[5:].strip()
                    for line in text.splitlines()
                    if line.startswith("data:") and line[5:].strip() != "[DONE]"
                ]
                data = json.loads(data_lines[-1]) if data_lines else {}
            else:
                data = resp.json()

            if isinstance(data, dict) and data.get("error"):
                last_err = f"{mode} error: {data['error']}"
                continue

            rows = _extract_rows_from_mcp_payload(data)
            if rows:
                return pd.DataFrame(rows), f"키움 MCP({mode}) 조회 성공"
            last_err = f"{mode} 응답에서 행 데이터를 찾지 못했습니다."
        except Exception as e:
            last_err = f"{mode} 호출 실패: {e}"

    return pd.DataFrame(), last_err


def _fetch_kiwoom_rest_token(app_key: str, app_secret: str, base_url: str) -> tuple[str, str]:
    try:
        url = f"{base_url.rstrip('/')}/oauth2/token"
        resp = requests.post(
            url,
            json={
                "grant_type": "client_credentials",
                "appkey": app_key,
                "secretkey": app_secret,
            },
            headers={"Content-Type": "application/json;charset=UTF-8"},
            timeout=15,
        )
        if resp.status_code != 200:
            return "", f"토큰 발급 실패 (HTTP {resp.status_code})"
        token = resp.json().get("token") or resp.json().get("access_token") or ""
        return token, "OK" if token else "응답에 토큰 없음"
    except Exception as e:
        return "", f"토큰 예외: {e}"


def _fetch_from_kiwoom_rest(
    start_dt: datetime,
    end_dt: datetime,
    market: str,
    app_key: str,
    app_secret: str,
    base_url: str = "https://api.kiwoom.com",
) -> tuple[pd.DataFrame, str]:
    """키움증권 REST API로 업종/시장 등락종목수 추이([0251] 대응 TR)를 조회합니다."""
    if not (app_key and app_secret):
        return pd.DataFrame(), "KIWOOM_APP_KEY / KIWOOM_APP_SECRET 미설정"

    token, t_msg = _fetch_kiwoom_rest_token(app_key, app_secret, base_url)
    if not token:
        return pd.DataFrame(), t_msg

    mrkt_tp = "001" if market == "KOSPI" else "101"
    url = f"{base_url.rstrip('/')}/api/dostk/sect"
    headers = {
        "Content-Type": "application/json;charset=UTF-8",
        "authorization": f"Bearer {token}",
        "api-id": "ka20001",
    }
    body = {
        "mrkt_tp": mrkt_tp,
        "inds_cd": mrkt_tp,
        "base_dt": end_dt.strftime("%Y%m%d"),
    }
    try:
        resp = requests.post(url, json=body, headers=headers, timeout=15)
        if resp.status_code != 200:
            return pd.DataFrame(), f"키움 REST HTTP {resp.status_code}: {resp.text[:160]}"
        data = resp.json()
        rows = None
        if isinstance(data, dict):
            for k in ("inds_cur_prc_tm", "output", "data", "list"):
                if isinstance(data.get(k), list):
                    rows = data[k]
                    break
        if not rows:
            return pd.DataFrame(), (
                f"키움 REST 응답에 일별 등락 배열이 없습니다. "
                f"({list(data.keys()) if isinstance(data, dict) else type(data).__name__})"
            )
        return pd.DataFrame(rows), "키움 REST API 조회 성공"
    except Exception as e:
        return pd.DataFrame(), f"키움 REST 호출 실패: {e}"


def fetch_market_breadth_kiwoom(
    start_dt: datetime,
    end_dt: datetime,
    market: str,
    base_value: int,
    mcp_url: str,
    mcp_token: str,
    mcp_tool_name: str,
    app_key: str,
    app_secret: str,
) -> tuple[pd.DataFrame, str]:
    # 1순위: 키움증권 MCP 서버
    if mcp_url:
        raw_df, msg = _fetch_from_kiwoom_mcp(
            start_dt, end_dt, market, mcp_url, mcp_token, tool_name=mcp_tool_name
        )
        if not raw_df.empty:
            norm = _normalize_breadth_df(raw_df, market, start_dt, end_dt, base_value)
            if not norm.empty:
                return norm, msg
        return pd.DataFrame(), msg

    # 2순위: 키움증권 REST API
    if app_key and app_secret:
        raw_df, msg = _fetch_from_kiwoom_rest(start_dt, end_dt, market, app_key, app_secret)
        if not raw_df.empty:
            norm = _normalize_breadth_df(raw_df, market, start_dt, end_dt, base_value)
            if not norm.empty:
                return norm, msg
        return pd.DataFrame(), msg

    return pd.DataFrame(), (
        "KIWOOM_MCP_URL 또는 KIWOOM_APP_KEY/KIWOOM_APP_SECRET을 설정하거나 [0251] CSV/엑셀 파일을 업로드해 주세요."
    )


# ==============================================================================
# 4. 엑셀 변환 함수
# ==============================================================================
def to_excel_bytes(df_kospi: pd.DataFrame, df_kosdaq: pd.DataFrame, base_value: int) -> io.BytesIO:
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
                f"누적AD추이(기준={base_value})",
                "ADR_20일(%)",
            ]
            exp.index = exp.index.strftime("%Y-%m-%d")
            exp.index.name = "날짜"
            exp.to_excel(writer, sheet_name=sheet_name)
    output.seek(0)
    return output


# ==============================================================================
# 5. 차트 생성 함수 (기본축: 지수 / 보조축: 기준값 1000 누적 순상승 추이)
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

    fig.add_trace(
        go.Scatter(
            x=df.index,
            y=df["AD_CUM_INDEX"],
            name=f"누적 순상승 추이 (기준 {base_value:,}, 보조축)",
            line=dict(color=ad_color, width=2.2),
            hovertemplate=f"날짜: %{{x|%Y-%m-%d}}<br>누적 순상승(기준 {base_value:,}): %{{y:,.0f}}<extra></extra>",
        ),
        row=1,
        col=1,
        secondary_y=True,
    )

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
    m1.metric(f"{market_name} 지수", f"{latest['INDEX']:,.2f}" if pd.notna(latest["INDEX"]) else "N/A")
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
# 6. Streamlit 화면 렌더링
# ==============================================================================
def render():
    st.title(f"📈 {MENU_NAME} : 키움증권 [0251] KOSPI · KOSDAQ 지수 vs 누적 순상승(AD)")
    st.caption(
        "기본 조회 기간은 **최근 3개월**, 기준값은 **1,000**입니다. "
        "**키움증권 MCP(`KIWOOM_MCP_URL`)** 또는 **키움 REST API**로 **[0251] 시장별 등락종목수 추이**를 조회하며, "
        "영웅문 `[0251]`에서 저장한 CSV/엑셀 파일 업로드도 지원합니다."
    )

    now_kst = datetime.now(KST).replace(tzinfo=None)
    default_start = (pd.Timestamp(now_kst) - pd.DateOffset(months=3)).date()
    default_end = now_kst.date()

    mcp_url_default = _get_secret("KIWOOM_MCP_URL", "")
    mcp_token_default = _get_secret("KIWOOM_MCP_TOKEN", "")
    mcp_tool_default = _get_secret("KIWOOM_MCP_TOOL", "kiwoom_0251_breadth")
    app_key_default = _get_secret("KIWOOM_APP_KEY", "")
    app_secret_default = _get_secret("KIWOOM_APP_SECRET", "")

    with st.expander("⚙️ 조회 기간 · 기준값 · 키움증권 MCP 설정", expanded=True):
        c1, c2, c3, c4 = st.columns([1.3, 1.3, 1.1, 1.0])
        with c1:
            start_date = st.date_input("시작일", value=default_start, max_value=default_end, key="lt_start_date")
        with c2:
            end_date = st.date_input("종료일", value=default_end, min_value=start_date, max_value=default_end, key="lt_end_date")
        with c3:
            base_value = int(
                st.number_input("기준값 (기본 1000)", min_value=0, max_value=100000, value=BASE_AD_VALUE, step=100, key="lt_base_val")
            )
        with c4:
            st.write("")
            st.write("")
            run_btn = st.button("🔄 [0251] 조회 실행", type="primary", use_container_width=True)

        u1, u2 = st.columns([1, 1])
        with u1:
            kospi_file = st.file_uploader("KOSPI [0251] 파일 업로드 (선택, .csv/.xlsx)", type=["csv", "xlsx"], key="lt_kospi_up")
        with u2:
            kosdaq_file = st.file_uploader("KOSDAQ [0251] 파일 업로드 (선택, .csv/.xlsx)", type=["csv", "xlsx"], key="lt_kosdaq_up")

    if start_date >= end_date:
        st.warning("시작일은 종료일보다 이전이어야 합니다.")
        return

    df_kospi = pd.DataFrame()
    df_kosdaq = pd.DataFrame()
    status_msgs: list[str] = []

    if kospi_file is not None:
        raw_kp = pd.read_csv(kospi_file) if kospi_file.name.lower().endswith(".csv") else pd.read_excel(kospi_file)
        df_kospi = _normalize_breadth_df(
            raw_kp, "KOSPI",
            datetime.combine(start_date, datetime.min.time()),
            datetime.combine(end_date, datetime.min.time()),
            base_value,
        )
        status_msgs.append("KOSPI: 업로드 파일 반영 완료")

    if kosdaq_file is not None:
        raw_kd = pd.read_csv(kosdaq_file) if kosdaq_file.name.lower().endswith(".csv") else pd.read_excel(kosdaq_file)
        df_kosdaq = _normalize_breadth_df(
            raw_kd, "KOSDAQ",
            datetime.combine(start_date, datetime.min.time()),
            datetime.combine(end_date, datetime.min.time()),
            base_value,
        )
        status_msgs.append("KOSDAQ: 업로드 파일 반영 완료")

    if run_btn or ("lt_kiwoom_initialized" not in st.session_state and kospi_file is None and kosdaq_file is None):
        st.session_state["lt_kiwoom_initialized"] = True
        s_dt = datetime.combine(start_date, datetime.min.time())
        e_dt = datetime.combine(end_date, datetime.min.time())

        if df_kospi.empty:
            df_kospi, m_kp = fetch_market_breadth_kiwoom(
                s_dt, e_dt, "KOSPI", base_value,
                mcp_url_default, mcp_token_default, mcp_tool_default,
                app_key_default, app_secret_default,
            )
            status_msgs.append(f"KOSPI: {m_kp}")

        if df_kosdaq.empty:
            df_kosdaq, m_kd = fetch_market_breadth_kiwoom(
                s_dt, e_dt, "KOSDAQ", base_value,
                mcp_url_default, mcp_token_default, mcp_tool_default,
                app_key_default, app_secret_default,
            )
            status_msgs.append(f"KOSDAQ: {m_kd}")

        st.session_state["lt_kw_kospi_df"] = df_kospi
        st.session_state["lt_kw_kosdaq_df"] = df_kosdaq
        st.session_state["lt_kw_msgs"] = status_msgs
    else:
        if df_kospi.empty:
            df_kospi = st.session_state.get("lt_kw_kospi_df", pd.DataFrame())
        if df_kosdaq.empty:
            df_kosdaq = st.session_state.get("lt_kw_kosdaq_df", pd.DataFrame())
        if not status_msgs:
            status_msgs = st.session_state.get("lt_kw_msgs", [])

    if (df_kospi is None or df_kospi.empty) and (df_kosdaq is None or df_kosdaq.empty):
        st.warning("조회된 데이터가 없습니다. 아래 연결 상태를 확인하거나 영웅문 [0251] CSV/엑셀 파일을 업로드해 주세요.")
        for msg in status_msgs:
            st.caption(f"• {msg}")
        return

    st.download_button(
        label="📥 KOSPI · KOSDAQ 통합 엑셀 다운로드 (.xlsx)",
        data=to_excel_bytes(df_kospi, df_kosdaq, base_value=base_value),
        file_name=f"market_0251_ad_{start_date}_{end_date}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )

    tab_kospi, tab_kosdaq = st.tabs([
        "📊 KOSPI (기본축: 지수 / 보조축: 누적 순상승)",
        "📊 KOSDAQ (기본축: 지수 / 보조축: 누적 순상승)",
    ])
    with tab_kospi:
        _render_market_section(df_kospi, "KOSPI", base_value=base_value, index_color="#38bdf8", ad_color="#f59e0b")
    with tab_kosdaq:
        _render_market_section(df_kosdaq, "KOSDAQ", base_value=base_value, index_color="#22c55e", ad_color="#f97316")


if __name__ == "__main__":
    st.set_page_config(page_title=MENU_NAME, layout="wide")
    render()
