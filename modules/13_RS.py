# modules/12_RS.py
from datetime import datetime
from io import BytesIO
from pathlib import Path
import re
import subprocess
import sys
from zoneinfo import ZoneInfo

import matplotlib.dates as mdates
import matplotlib.font_manager as fm
from matplotlib.backends.backend_pdf import PdfPages
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import requests
import streamlit as st
import yfinance as yf

# 사이드바 라디오 버튼에 표시될 메뉴명
MENU_NAME = "기업별 RS"
KST = ZoneInfo("Asia/Seoul")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Referer": "https://m.stock.naver.com/",
}

# 주식 단계 오름차순 정렬 우선순위
STAGE_SORT_ORDER: dict[str, int] = {
    "1단계 (바닥/기초)": 1,
    "2단계 (상승 국면)": 2,
    "3단계 (천장/횡보)": 3,
    "4단계 (하락 국면)": 4,
    "데이터 부족": 99,
}

# KRX 목록 조회 실패 시 활용할 주요 한국 상장기업 폴백 목록
FALLBACK_KR_STOCKS: list[dict[str, str]] = [
    {"Code": "005930", "Name": "삼성전자", "Market": "KOSPI"},
    {"Code": "000660", "Name": "SK하이닉스", "Market": "KOSPI"},
    {"Code": "373220", "Name": "LG에너지솔루션", "Market": "KOSPI"},
    {"Code": "207940", "Name": "삼성바이오로직스", "Market": "KOSPI"},
    {"Code": "005380", "Name": "현대차", "Market": "KOSPI"},
    {"Code": "000270", "Name": "기아", "Market": "KOSPI"},
    {"Code": "068270", "Name": "셀트리온", "Market": "KOSPI"},
    {"Code": "035420", "Name": "NAVER", "Market": "KOSPI"},
    {"Code": "035720", "Name": "카카오", "Market": "KOSPI"},
    {"Code": "012450", "Name": "한화에어로스페이스", "Market": "KOSPI"},
    {"Code": "042660", "Name": "한화오션", "Market": "KOSPI"},
    {"Code": "009540", "Name": "HD한국조선해양", "Market": "KOSPI"},
    {"Code": "267260", "Name": "HD현대일렉트릭", "Market": "KOSPI"},
    {"Code": "042700", "Name": "한미반도체", "Market": "KOSPI"},
    {"Code": "007660", "Name": "이수페타시스", "Market": "KOSPI"},
    {"Code": "222800", "Name": "심텍", "Market": "KOSDAQ"},
    {"Code": "353200", "Name": "대덕전자", "Market": "KOSPI"},
    {"Code": "196170", "Name": "알테오젠", "Market": "KOSDAQ"},
    {"Code": "277810", "Name": "레인보우로보틱스", "Market": "KOSDAQ"},
    {"Code": "058470", "Name": "리노공업", "Market": "KOSDAQ"},
    {"Code": "039030", "Name": "이오테크닉스", "Market": "KOSDAQ"},
]


@st.cache_data(ttl=86400, show_spinner=False)
def _load_krx_listing() -> pd.DataFrame:
    """KRX 전체 상장종목(KOSPI/KOSDAQ/KOSDAQ GLOBAL 등) 마스터 로드"""
    try:
        import FinanceDataReader as fdr

        df = fdr.StockListing("KRX")
        if isinstance(df, pd.DataFrame) and not df.empty:
            cols = {c.lower(): c for c in df.columns}
            code_col = cols.get("code") or cols.get("symbol")
            name_col = cols.get("name")
            market_col = cols.get("market")
            if code_col and name_col:
                out = pd.DataFrame({
                    "Code": df[code_col].astype(str).str.strip().str.zfill(6),
                    "Name": df[name_col].astype(str).str.strip(),
                    "Market": df[market_col].astype(str).str.strip() if market_col else "KRX",
                })
                out = out[out["Code"].str.len() == 6].drop_duplicates(subset=["Code"])
                return out.reset_index(drop=True)
    except Exception:
        pass

    return pd.DataFrame(FALLBACK_KR_STOCKS)


def _normalize_market_label(raw_market: str) -> str:
    """시장 구분 문자열을 KOSDAQ / KOSPI / KRX 형태로 정규화"""
    m = (raw_market or "").strip().upper()
    if "KOSDAQ" in m or m in {"KQ", "KOSDAQ GLOBAL"}:
        return "KOSDAQ GLOBAL" if "GLOBAL" in m else "KOSDAQ"
    if "KOSPI" in m or m in {"KS", "STK", "유가증권"}:
        return "KOSPI"
    return raw_market.strip() if raw_market else "KRX"


def _is_kosdaq_market(market: str) -> bool:
    """KOSDAQ 또는 KOSDAQ GLOBAL 여부 판별"""
    m = (market or "").strip().upper()
    return "KOSDAQ" in m or m == "KQ"


def _search_naver_stock_code(query: str) -> tuple[str, str, str] | None:
    """네이버 자동완성 API로 상장기업명/종목코드 검색"""
    q = (query or "").strip()
    if not q:
        return None
    url = "https://ac.stock.naver.com/ac"
    params = {"q": q, "target": "stock"}
    try:
        resp = requests.get(url, params=params, headers=HEADERS, timeout=4)
        resp.raise_for_status()
        data = resp.json()
        items = data.get("items") if isinstance(data, dict) else None
        if isinstance(items, list) and items:
            for it in items:
                code = str(it.get("code", "")).strip().upper()
                name = str(it.get("name", "")).strip()
                mkt = str(it.get("typeCode", "") or it.get("market", "")).strip()
                if len(code) == 6 and code.isalnum() and name:
                    return code, name, _normalize_market_label(mkt)
    except Exception:
        pass
    return None


def _resolve_company(query: str, listing_df: pd.DataFrame) -> tuple[str, str, str] | None:
    """입력된 기업명 또는 6자리 종목코드로 (종목코드, 기업명, 시장구분) 반환"""
    q = (query or "").strip()
    if not q:
        return None

    if not listing_df.empty:
        exact_name = listing_df[listing_df["Name"] == q]
        if not exact_name.empty:
            row = exact_name.iloc[0]
            return str(row["Code"]), str(row["Name"]), _normalize_market_label(str(row["Market"]))

        exact_code = listing_df[listing_df["Code"] == q.zfill(6)]
        if not exact_code.empty:
            row = exact_code.iloc[0]
            return str(row["Code"]), str(row["Name"]), _normalize_market_label(str(row["Market"]))

        partial = listing_df[
            listing_df["Name"].str.contains(q, case=False, na=False, regex=False)
        ]
        if not partial.empty:
            row = partial.iloc[0]
            return str(row["Code"]), str(row["Name"]), _normalize_market_label(str(row["Market"]))

    naver_found = _search_naver_stock_code(q)
    if naver_found:
        return naver_found

    cleaned = q.split(".")[0].strip().upper()
    if len(cleaned) == 6 and cleaned.isalnum():
        return cleaned, q, "KRX"

    return None


def _parse_company_queries(raw_text: str) -> list[str]:
    """쉼표(,), 줄바꿈(\n), 세미콜론(;)으로 구분된 여러 기업명 입력 파싱"""
    if not raw_text:
        return []
    tokens = re.split(r"[,;\n\r]+", raw_text)
    cleaned: list[str] = []
    for tok in tokens:
        t = tok.strip()
        if t and t not in cleaned:
            cleaned.append(t)
    return cleaned


@st.cache_data(ttl=1800, show_spinner=False)
def _fetch_index_2y(fdr_symbol: str, yf_symbol: str) -> pd.Series:
    """지수(KOSPI/KOSDAQ) 최근 2년 일봉 종가 조회"""
    try:
        import FinanceDataReader as fdr

        idx_df = fdr.DataReader(fdr_symbol)
        if isinstance(idx_df, pd.DataFrame) and not idx_df.empty and "Close" in idx_df.columns:
            idx_df.index = pd.to_datetime(idx_df.index)
            idx_df = idx_df.loc[~idx_df.index.duplicated(keep="last")].sort_index()
            cutoff = idx_df.index.max() - pd.DateOffset(years=2)
            s = pd.to_numeric(idx_df.loc[idx_df.index >= cutoff, "Close"], errors="coerce").dropna()
            if len(s) >= 30:
                return s
    except Exception:
        pass

    try:
        yf_df = yf.download(yf_symbol, period="2y", auto_adjust=True, progress=False)
        if isinstance(yf_df, pd.DataFrame) and not yf_df.empty:
            if isinstance(yf_df.columns, pd.MultiIndex):
                yf_df.columns = yf_df.columns.get_level_values(0)
            yf_df.index = pd.to_datetime(yf_df.index)
            yf_df = yf_df.loc[~yf_df.index.duplicated(keep="last")].sort_index()
            if "Close" in yf_df.columns:
                s = pd.to_numeric(yf_df["Close"], errors="coerce").dropna()
                if not s.empty:
                    return s
    except Exception:
        pass

    return pd.Series(dtype=float)


@st.cache_data(ttl=1800, show_spinner=False)
def _fetch_kospi_2y() -> pd.Series:
    """코스피(^KS11) 최근 2년 일봉 종가 조회"""
    return _fetch_index_2y("KS11", "^KS11")


@st.cache_data(ttl=1800, show_spinner=False)
def _fetch_kosdaq_2y() -> pd.Series:
    """코스닥(^KQ11) 최근 2년 일봉 종가 조회"""
    return _fetch_index_2y("KQ11", "^KQ11")


@st.cache_data(ttl=1800, show_spinner=False)
def _fetch_stock_close_2y(code: str, market: str) -> pd.Series:
    """개별 한국 상장종목 최근 2년 일봉 종가 조회"""
    df = pd.DataFrame()
    try:
        import FinanceDataReader as fdr

        fdr_df = fdr.DataReader(code)
        if isinstance(fdr_df, pd.DataFrame) and not fdr_df.empty and "Close" in fdr_df.columns:
            df = fdr_df.copy()
    except Exception:
        pass

    if df.empty:
        suffixes = [".KS", ".KQ"]
        if _is_kosdaq_market(market):
            suffixes = [".KQ", ".KS"]

        for sfx in suffixes:
            try:
                yf_df = yf.download(f"{code}{sfx}", period="2y", auto_adjust=True, progress=False)
                if isinstance(yf_df, pd.DataFrame) and not yf_df.empty:
                    if isinstance(yf_df.columns, pd.MultiIndex):
                        yf_df.columns = yf_df.columns.get_level_values(0)
                    if "Close" in yf_df.columns:
                        df = yf_df.copy()
                        break
            except Exception:
                continue

    if df.empty or "Close" not in df.columns:
        return pd.Series(dtype=float)

    df.index = pd.to_datetime(df.index)
    df = df.loc[~df.index.duplicated(keep="last")].sort_index()
    cutoff = df.index.max() - pd.DateOffset(years=2)
    s_close = pd.to_numeric(df.loc[df.index >= cutoff, "Close"], errors="coerce").dropna()
    return s_close


def _compute_rs_trend_series(s_weekly: pd.Series, bench_daily: pd.Series) -> tuple[pd.Series, pd.Series]:
    """
    주봉(W-FRI) 기준 상대강도(RS) 추세 및 1주 등락률 비율 계산 (벤치마크: KOSPI 또는 KOSDAQ):
    1) rs_trend: 벤치마크 대비 상대강도 지수(종목 주봉 / 벤치마크 주봉)의 기간 내 누적 변화율(%)
    2) rs_1w_ratio: (해당 티커 1주간 등락률) / (벤치마크 1주간 등락률)
    """
    s_clean = pd.to_numeric(s_weekly, errors="coerce").ffill().bfill()
    if bench_daily is None or bench_daily.empty:
        zeros = pd.Series(0.0, index=s_weekly.index, dtype=float)
        ones = pd.Series(1.0, index=s_weekly.index, dtype=float)
        return zeros, ones

    b_clean = pd.to_numeric(bench_daily, errors="coerce").ffill().bfill()
    bench_weekly = b_clean.resample("W-FRI").last().ffill().bfill()
    bench_weekly = bench_weekly.reindex(s_weekly.index).ffill().bfill()

    # 1) 상대강도 추세 (기간 초 대비 누적 상대강도 변화 %)
    rel_ratio = s_clean / bench_weekly.replace(0.0, np.nan)
    rel_ratio = rel_ratio.replace([np.inf, -np.inf], np.nan).ffill().bfill()
    base_val = float(rel_ratio.iloc[0]) if len(rel_ratio) > 0 and float(rel_ratio.iloc[0]) != 0.0 else 1.0
    rs_trend = ((rel_ratio / base_val) - 1.0) * 100.0
    rs_trend = rs_trend.interpolate(method="linear", limit_direction="both").fillna(0.0)

    # 2) 1주간 등락률 비율 (티커 1주 등락률 / 벤치마크 1주 등락률)
    t_1w = s_clean.pct_change(1)
    b_1w = bench_weekly.pct_change(1)
    denom = np.where(b_1w.abs() >= 1e-5, b_1w, np.where(b_1w >= 0, 1e-5, -1e-5))
    rs_1w_ratio = pd.Series(t_1w.to_numpy(dtype=float) / denom, index=s_weekly.index, dtype=float)
    rs_1w_ratio = (
        rs_1w_ratio.replace([np.inf, -np.inf], np.nan)
        .interpolate(method="linear", limit_direction="both")
        .fillna(1.0)
    )

    return rs_trend, rs_1w_ratio


def _classify_weinstein_stage(weekly_close: pd.Series, ma30: pd.Series) -> tuple[str, int, str, float]:
    """주봉 종가와 30주 이동평균선 기반 스탠 와인스타인 4단계 판별"""
    valid = pd.DataFrame({"close": weekly_close, "ma30": ma30}).dropna()
    if len(valid) < 5:
        return "데이터 부족", STAGE_SORT_ORDER["데이터 부족"], "#64748b", 0.0

    curr_price = float(valid["close"].iloc[-1])
    curr_ma = float(valid["ma30"].iloc[-1])
    prev_ma_4w = float(valid["ma30"].iloc[-5])

    ma_slope_pct = ((curr_ma - prev_ma_4w) / prev_ma_4w * 100.0) if prev_ma_4w > 0 else 0.0
    dist_pct = ((curr_price - curr_ma) / curr_ma * 100.0) if curr_ma > 0 else 0.0

    if curr_price >= curr_ma and ma_slope_pct > 0.15:
        label = "2단계 (상승 국면)"
        return label, STAGE_SORT_ORDER[label], "#ef4444", dist_pct
    elif curr_price < curr_ma and ma_slope_pct < -0.15:
        label = "4단계 (하락 국면)"
        return label, STAGE_SORT_ORDER[label], "#3b82f6", dist_pct
    elif curr_price >= curr_ma and ma_slope_pct <= 0.15:
        label = "3단계 (천장/횡보)"
        return label, STAGE_SORT_ORDER[label], "#f59e0b", dist_pct
    else:
        label = "1단계 (바닥/기초)"
        return label, STAGE_SORT_ORDER[label], "#10b981", dist_pct


def _prepare_company_item(
    code: str,
    name: str,
    market: str,
    s_daily: pd.Series,
    kospi_daily: pd.Series,
    kosdaq_daily: pd.Series,
) -> dict | None:
    """
    개별 기업의 주봉 종가, 30주 이동평균선, 시장별(KOSDAQ/KOSDAQ GLOBAL -> KOSDAQ, KOSPI -> KOSPI) RS 추세,
    와인스타인 단계 데이터 생성
    """
    if s_daily.empty or len(s_daily) < 30:
        return None

    s_weekly = s_daily.resample("W-FRI").last().dropna()
    if len(s_weekly) < 10:
        return None

    norm_market = _normalize_market_label(market)
    use_kosdaq = _is_kosdaq_market(norm_market)
    bench_daily = kosdaq_daily if use_kosdaq else kospi_daily
    bench_label = "KOSDAQ" if use_kosdaq else "KOSPI"

    ma30 = s_weekly.rolling(window=30, min_periods=10).mean()
    rs_trend, rs_1w_ratio = _compute_rs_trend_series(s_weekly, bench_daily)
    stage_label, stage_order, stage_color, dist_pct = _classify_weinstein_stage(s_weekly, ma30)

    curr_price = float(s_weekly.iloc[-1])
    curr_ma30 = float(ma30.dropna().iloc[-1]) if not ma30.dropna().empty else np.nan
    curr_rs_trend = float(rs_trend.iloc[-1]) if not rs_trend.empty else np.nan
    curr_rs_1w = float(rs_1w_ratio.iloc[-1]) if not rs_1w_ratio.empty else np.nan

    return {
        "code": code,
        "name": name,
        "market": norm_market,
        "benchmark": bench_label,
        "stage": stage_label,
        "stage_order": stage_order,
        "stage_color": stage_color,
        "curr_price": curr_price,
        "curr_ma30": curr_ma30,
        "curr_rs": curr_rs_trend,
        "curr_rs_1w": curr_rs_1w,
        "dist_pct": dist_pct,
        "weekly_close": s_weekly,
        "ma30": ma30,
        "rs": rs_trend,
        "rs_1w": rs_1w_ratio,
    }


def _render_company_header(item: dict) -> None:
    """개별 기업 카드 상단 헤더 배너 렌더링"""
    safe_name = item["name"].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    safe_mkt = item["market"].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    safe_bench = item["benchmark"].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    safe_stage = item["stage"].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    stage_color = item["stage_color"]

    html = f"""
    <div style="
      display: flex;
      justify-content: space-between;
      align-items: center;
      background-color: #1e293b;
      border-left: 5px solid {stage_color};
      padding: 9px 14px;
      border-radius: 8px;
      margin-bottom: 6px;
    ">
      <span style="color: #f8fafc; font-weight: 700; font-size: 14px;">
        [{safe_mkt} · vs {safe_bench}] {safe_name} ({item['code']})
      </span>
      <span style="
        background-color: {stage_color};
        color: #ffffff;
        padding: 2px 10px;
        border-radius: 12px;
        font-size: 12px;
        font-weight: 700;
        flex-shrink: 0;
        margin-left: 8px;
      ">{safe_stage}</span>
    </div>
    """
    st.markdown(html, unsafe_allow_html=True)


def _build_plotly_weekly_chart(item: dict) -> go.Figure:
    """
    상단: 2년 주봉 종가 + 30주 이동평균선
    하단: RS 상대강도 추세 곡선 패널 (KOSPI/KOSDAQ 기준, 0 기준선 + 고점·저점 끊김 없이 전체 표시)
    """
    s_weekly: pd.Series = item["weekly_close"]
    ma30: pd.Series = item["ma30"]
    rs_trend: pd.Series = item["rs"]
    rs_1w: pd.Series = item.get("rs_1w", pd.Series(1.0, index=s_weekly.index))
    bench_label: str = item.get("benchmark", "KOSPI")

    fig = make_subplots(
        rows=2,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.07,
        row_heights=[0.66, 0.34],
    )

    fig.add_trace(
        go.Scatter(
            x=s_weekly.index,
            y=s_weekly.values,
            mode="lines",
            name="주봉 종가",
            line=dict(color="#38bdf8", width=2.2),
            hovertemplate="날짜: %{x|%Y-%m-%d}<br>주봉 종가: %{y:,.0f}원<extra></extra>",
        ),
        row=1,
        col=1,
    )

    fig.add_trace(
        go.Scatter(
            x=ma30.index,
            y=ma30.values,
            mode="lines",
            name="30주 이동평균선",
            line=dict(color="#f97316", width=2.4),
            hovertemplate="날짜: %{x|%Y-%m-%d}<br>30주선: %{y:,.0f}원<extra></extra>",
        ),
        row=1,
        col=1,
    )

    rs_arr = rs_trend.to_numpy(dtype=float)
    rs_finite = rs_arr[np.isfinite(rs_arr)]
    if rs_finite.size > 0:
        min_v = float(np.min(rs_finite))
        max_v = float(np.max(rs_finite))
        span = max(max_v - min_v, 10.0)
        rs_y_min = min(min_v - span * 0.12, -5.0)
        rs_y_max = max(max_v + span * 0.12, 5.0)

        fig.add_hrect(
            y0=0.0,
            y1=rs_y_max,
            fillcolor="rgba(16, 185, 129, 0.08)",
            line_width=0,
            row=2,
            col=1,
        )
        fig.add_hrect(
            y0=rs_y_min,
            y1=0.0,
            fillcolor="rgba(239, 68, 68, 0.08)",
            line_width=0,
            row=2,
            col=1,
        )
        fig.add_hline(
            y=0.0,
            line=dict(color="#3b82f6", width=1.2, dash="solid"),
            row=2,
            col=1,
        )
    else:
        rs_y_min, rs_y_max = -20.0, 20.0

    fig.add_trace(
        go.Scatter(
            x=rs_trend.index,
            y=rs_trend.values,
            mode="lines",
            name=f"RS 추세 (vs {bench_label})",
            line=dict(color="#eab308", width=1.9),
            connectgaps=True,
            customdata=rs_1w.reindex(rs_trend.index).to_numpy(dtype=float),
            hovertemplate=(
                "날짜: %{x|%Y-%m-%d}<br>"
                f"RS 추세 (vs {bench_label}): " + "%{y:+.1f}<br>"
                "1주 등락률 비율: %{customdata:.2f}<extra></extra>"
            ),
        ),
        row=2,
        col=1,
    )

    ma30_str = f"{item['curr_ma30']:,.0f}" if pd.notna(item["curr_ma30"]) else "-"
    rs_str = f"{item['curr_rs']:+.1f}" if pd.notna(item["curr_rs"]) else "-"

    fig.update_layout(
        title=dict(
            text=(
                f"<b>{item['name']}</b> ({item['code']})<br>"
                f"<span style='font-size:12px; color:#94a3b8;'>"
                f"시장: {item['market']} (기준: {bench_label}) | 현재가: {item['curr_price']:,.0f}원 | "
                f"30주선: {ma30_str}원 ({item['dist_pct']:+.2f}%) | RS 추세: {rs_str}"
                f"</span>"
            ),
            font=dict(size=15, color="#f8fafc"),
            x=0.02,
            y=0.95,
        ),
        paper_bgcolor="#0f172a",
        plot_bgcolor="#0f172a",
        height=440,
        margin=dict(l=48, r=20, t=72, b=42),
        legend=dict(
            orientation="h",
            yanchor="bottom",
            y=1.01,
            xanchor="right",
            x=1.0,
            font=dict(size=10.5, color="#e2e8f0"),
        ),
        xaxis=dict(
            showgrid=True,
            gridcolor="#1e293b",
            tickfont=dict(color="#cbd5e1", size=10.5),
        ),
        xaxis2=dict(
            tickformat="%Y-%m-%d",
            tickangle=-30,
            showgrid=True,
            gridcolor="#1e293b",
            tickfont=dict(color="#cbd5e1", size=10.5),
        ),
        yaxis=dict(
            title=dict(text="가격 (원)", font=dict(size=10, color="#94a3b8")),
            showgrid=True,
            gridcolor="#1e293b",
            tickformat=",",
            tickfont=dict(color="#cbd5e1", size=10.5),
        ),
        yaxis2=dict(
            title=dict(text="RS 추세", font=dict(size=10, color="#facc15")),
            showgrid=True,
            gridcolor="#1e293b",
            tickformat=".0f",
            autorange=False,
            range=[rs_y_min, rs_y_max],
            tickfont=dict(color="#facc15", size=10),
        ),
    )
    return fig


def _find_or_install_korean_font_path() -> str | None:
    """PDF 생성 시 한글이 깨지지 않도록 TTF/OTF 한글 폰트 경로를 탐색하거나 설치"""
    here = Path(__file__).resolve()
    candidate_paths = [
        here.parent / "fonts" / "NanumGothic.ttf",
        here.parent.parent / "fonts" / "NanumGothic.ttf",
        here.parent / "NanumGothic.ttf",
        here.parent.parent / "NanumGothic.ttf",
        here.parent / "fonts" / "NotoSansKR-Regular.ttf",
        here.parent.parent / "fonts" / "NotoSansKR-Regular.ttf",
        Path("C:/Windows/Fonts/malgun.ttf"),
        Path("C:/Windows/Fonts/NanumGothic.ttf"),
        Path("/System/Library/Fonts/AppleSDGothicNeo.ttc"),
        Path("/usr/share/fonts/truetype/nanum/NanumGothic.ttf"),
        Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
    ]

    for p in candidate_paths:
        if p.exists():
            return str(p)

    kr_keywords = (
        "nanum",
        "malgun",
        "noto sans cjk",
        "applegothic",
        "applesdgothic",
        "unbatang",
        "baekmuk",
    )
    for f in fm.fontManager.ttflist:
        low_name = (f.name or "").lower()
        if any(k in low_name for k in kr_keywords) and Path(f.fname).exists():
            return f.fname

    if sys.platform.startswith("linux"):
        try:
            subprocess.run(
                ["apt-get", "update", "-qq"],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=20,
            )
            subprocess.run(
                ["apt-get", "install", "-y", "-qq", "fonts-nanum"],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=40,
            )
            for p in fm.findSystemFonts(fontpaths=["/usr/share/fonts"], fontext="ttf"):
                if "nanum" in Path(p).name.lower():
                    return p
        except Exception:
            pass

    return None


@st.cache_data(ttl=1800, show_spinner=False)
def _generate_pdf_bytes(items_serializable: list[dict], run_date_str: str) -> bytes:
    """선택된 기업들의 30주 이동평균선 차트(상단)와 RS 추세 차트(하단) PDF 생성"""
    font_path = _find_or_install_korean_font_path()
    kr_prop = fm.FontProperties(fname=font_path) if font_path else None

    if font_path:
        try:
            fm.fontManager.addfont(font_path)
            registered_name = fm.FontProperties(fname=font_path).get_name()
            plt.rcParams["font.family"] = registered_name
        except Exception:
            pass

    plt.rcParams["axes.unicode_minus"] = False
    buf = BytesIO()

    with PdfPages(buf) as pdf:
        per_page = 2
        total_pages = max(1, (len(items_serializable) + per_page - 1) // per_page)

        for page_idx in range(total_pages):
            batch = items_serializable[page_idx * per_page : (page_idx + 1) * per_page]
            fig = plt.figure(figsize=(11.69, 6.6))
            fig.patch.set_facecolor("#ffffff")
            gs = fig.add_gridspec(2, 2, height_ratios=[2.1, 1.0], hspace=0.22, wspace=0.20)

            title_text = (
                f"기업별 주봉 30주 이평선 & RS 추세 리포트 (KOSPI / KOSDAQ 기준)  |  "
                f"기준일: {run_date_str}  ({page_idx + 1}/{total_pages})"
            )
            if kr_prop:
                fig.suptitle(title_text, fontsize=12, fontweight="bold", y=0.97, fontproperties=kr_prop)
            else:
                fig.suptitle(title_text, fontsize=12, fontweight="bold", y=0.97)

            for idx in range(2):
                ax_top = fig.add_subplot(gs[0, idx])
                ax_bot = fig.add_subplot(gs[1, idx], sharex=ax_top)

                if idx >= len(batch):
                    ax_top.axis("off")
                    ax_bot.axis("off")
                    continue

                item = batch[idx]
                dates = pd.to_datetime(item["dates"])
                closes = np.array(item["closes"], dtype=float)
                ma30 = np.array(item["ma30"], dtype=float)
                rs_vals = pd.Series(item.get("rs", [0.0] * len(dates)), dtype=float).interpolate(
                    method="linear", limit_direction="both"
                ).to_numpy(dtype=float)

                ax_top.plot(dates, closes, color="#0284c7", linewidth=1.6, label="주봉 종가")
                ax_top.plot(dates, ma30, color="#ea580c", linewidth=1.8, label="30주 이동평균선")

                ma30_str = f"{item['curr_ma30']:,.0f}" if pd.notna(item["curr_ma30"]) else "-"
                rs_str = f"{item['curr_rs']:+.1f}" if pd.notna(item.get("curr_rs", np.nan)) else "-"
                bench_lbl = item.get("benchmark", "KOSPI")
                sub_title = (
                    f"[{item['stage']}] {item['name']} ({item['code']}) · vs {bench_lbl}\n"
                    f"시장: {item['market']} | 현재가: {item['curr_price']:,.0f}원 | "
                    f"30주선: {ma30_str}원 ({item['dist_pct']:+.2f}%) | RS 추세: {rs_str}"
                )
                if kr_prop:
                    ax_top.set_title(sub_title, fontsize=9.2, fontweight="bold", pad=6, fontproperties=kr_prop)
                else:
                    ax_top.set_title(sub_title, fontsize=9.2, fontweight="bold", pad=6)

                ax_top.tick_params(axis="x", labelbottom=False)
                ax_top.tick_params(axis="y", labelsize=8)
                ax_top.grid(True, linestyle="--", alpha=0.35)

                leg = ax_top.legend(loc="upper left", fontsize=7.5, frameon=True)
                if kr_prop and leg:
                    for txt in leg.get_texts():
                        txt.set_fontproperties(kr_prop)

                ax_bot.axhline(0.0, color="#2563eb", linewidth=0.9, linestyle="-", alpha=0.8)
                ax_bot.plot(dates, rs_vals, color="#b45309", linewidth=1.3, label=f"RS 추세 (vs {bench_lbl})")
                rs_finite = rs_vals[np.isfinite(rs_vals)]
                if rs_finite.size > 0:
                    r_min, r_max = float(np.min(rs_finite)), float(np.max(rs_finite))
                    r_span = max(r_max - r_min, 10.0)
                    ax_bot.set_ylim(min(r_min - r_span * 0.12, -5.0), max(r_max + r_span * 0.12, 5.0))
                ax_bot.set_ylabel("RS 추세", fontsize=7.5, color="#92400e")
                ax_bot.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m-%d"))
                ax_bot.xaxis.set_major_locator(mdates.MonthLocator(interval=4))
                ax_bot.tick_params(axis="x", labelsize=7.5, rotation=25)
                ax_bot.tick_params(axis="y", labelsize=7.5)
                ax_bot.grid(True, linestyle="--", alpha=0.3)

            plt.tight_layout(rect=[0.01, 0.02, 0.99, 0.91])
            pdf.savefig(fig, dpi=150)
            plt.close(fig)

    buf.seek(0)
    return buf.getvalue()


def render():
    now = datetime.now(KST)
    run_date_str = now.strftime("%Y-%m-%d")
    file_date_str = now.strftime("%Y%m%d")
    run_timestamp = now.strftime("%Y-%m-%d %H:%M:%S (KST)")

    col_head, col_refresh = st.columns([8, 2])
    with col_head:
        st.markdown("## 📈 기업별 RS 및 30주 이동평균선 분석")
        st.caption(
            f"KOSDAQ / KOSDAQ GLOBAL → KOSDAQ 지수 기준, KOSPI → KOSPI 지수 기준 RS 산출 | 조회 시각: {run_timestamp}"
        )
    with col_refresh:
        if st.button("🔄 데이터 새로고침", use_container_width=True, key="refresh_company_rs"):
            st.cache_data.clear()
            st.rerun()

    listing_df = _load_krx_listing()

    col_in, col_sort = st.columns([7, 3])
    with col_in:
        raw_companies = st.text_area(
            "기업명 (또는 6자리 종목코드) — 쉼표(,) 또는 줄바꿈으로 여러 종목 입력",
            value="삼성전자, SK하이닉스, 알테오젠, 레인보우로보틱스",
            height=82,
            placeholder="예: 삼성전자, SK하이닉스, 알테오젠, 레인보우로보틱스",
            key="company_rs_multi_input",
        )
    with col_sort:
        sort_option = st.selectbox(
            "정렬 기준",
            [
                "입력 순서 유지",
                "RS 추세 높은 순",
                "주식 단계 오름차순 (1단계 → 4단계)",
                "30주선 대비 이격률 높은 순",
            ],
            index=0,
            key="company_rs_sort_option",
        )

    queries = _parse_company_queries(raw_companies)
    if not queries:
        st.info("차트를 확인할 한국 상장기업명을 입력해 주세요. (쉼표나 줄바꿈으로 여러 기업 입력 가능)")
        return

    resolved_list: list[tuple[str, str, str]] = []
    seen_codes: set[str] = set()
    not_found: list[str] = []

    for q in queries:
        res = _resolve_company(q, listing_df)
        if res is None:
            not_found.append(q)
        else:
            code, name, market = res
            if code not in seen_codes:
                seen_codes.add(code)
                resolved_list.append((code, name, market))

    if not_found:
        st.warning(f"다음 입력값에 해당하는 상장기업을 찾지 못했습니다: {', '.join(not_found)}")

    if not resolved_list:
        return

    needs_kosdaq = any(_is_kosdaq_market(mkt) for _, _, mkt in resolved_list)
    needs_kospi = any(not _is_kosdaq_market(mkt) for _, _, mkt in resolved_list)

    with st.spinner(f"총 {len(resolved_list)}개 기업 및 벤치마크(KOSPI/KOSDAQ) 데이터를 불러오는 중입니다..."):
        kospi_daily = _fetch_kospi_2y() if needs_kospi else pd.Series(dtype=float)
        kosdaq_daily = _fetch_kosdaq_2y() if needs_kosdaq else pd.Series(dtype=float)
        items: list[dict] = []
        failed_fetch: list[str] = []

        for code, name, market in resolved_list:
            s_daily = _fetch_stock_close_2y(code, market)
            item = _prepare_company_item(code, name, market, s_daily, kospi_daily, kosdaq_daily)
            if item is not None:
                items.append(item)
            else:
                failed_fetch.append(f"{name}({code})")

    if failed_fetch:
        st.warning(f"시세 데이터가 부족하거나 조회되지 않은 종목: {', '.join(failed_fetch)}")

    if not items:
        st.error("차트를 그릴 수 있는 유효한 주가 데이터가 없습니다.")
        return

    if sort_option == "RS 추세 높은 순":
        items.sort(key=lambda x: -(x["curr_rs"] if pd.notna(x["curr_rs"]) else -1e9))
    elif sort_option == "주식 단계 오름차순 (1단계 → 4단계)":
        items.sort(key=lambda x: (x["stage_order"], -x["dist_pct"], x["name"]))
    elif sort_option == "30주선 대비 이격률 높은 순":
        items.sort(key=lambda x: -x["dist_pct"])

    serializable_for_pdf = [
        {
            "code": it["code"],
            "name": it["name"],
            "market": it["market"],
            "benchmark": it["benchmark"],
            "stage": it["stage"],
            "stage_order": it["stage_order"],
            "curr_price": it["curr_price"],
            "curr_ma30": it["curr_ma30"],
            "curr_rs": it["curr_rs"],
            "dist_pct": it["dist_pct"],
            "dates": [d.strftime("%Y-%m-%d") for d in it["weekly_close"].index],
            "closes": it["weekly_close"].tolist(),
            "ma30": it["ma30"].tolist(),
            "rs": [float(v) if pd.notna(v) else 0.0 for v in it["rs"].tolist()],
        }
        for it in items
    ]

    pdf_filename = f"기업별_RS_{file_date_str}.pdf"
    col_info, col_pdf = st.columns([7, 3])
    with col_info:
        st.markdown(f"### 📋 조회 결과 요약 (총 {len(items)}개 기업)")
    with col_pdf:
        pdf_bytes = _generate_pdf_bytes(serializable_for_pdf, run_date_str)
        st.download_button(
            label=f"📥 PDF 다운로드 ({pdf_filename})",
            data=pdf_bytes,
            file_name=pdf_filename,
            mime="application/pdf",
            use_container_width=True,
            key="download_company_rs_pdf",
        )

    summary_df = pd.DataFrame([
        {
            "기업명": it["name"],
            "종목코드": it["code"],
            "소속 시장": it["market"],
            "RS 기준지수": it["benchmark"],
            "주식 단계": it["stage"],
            "현재가(원)": f"{it['curr_price']:,.0f}",
            "30주 이동평균(원)": f"{it['curr_ma30']:,.0f}" if pd.notna(it["curr_ma30"]) else "-",
            "30주선 대비(%)": f"{it['dist_pct']:+.2f}%",
            "RS 추세": f"{it['curr_rs']:+.1f}" if pd.notna(it["curr_rs"]) else "-",
            "1주 등락률 비율": f"{it['curr_rs_1w']:.2f}" if pd.notna(it["curr_rs_1w"]) else "-",
        }
        for it in items
    ])
    st.dataframe(summary_df, use_container_width=True, hide_index=True)

    st.markdown("---")

    # 한 행에 2개 기업 차트씩 나란히 배치
    for i in range(0, len(items), 2):
        cols = st.columns(2)
        for col_idx in range(2):
            item_idx = i + col_idx
            if item_idx >= len(items):
                break

            item = items[item_idx]
            with cols[col_idx]:
                _render_company_header(item)
                fig = _build_plotly_weekly_chart(item)
                st.plotly_chart(fig, use_container_width=True, key=f"company_rs_chart_{item['code']}_{item_idx}")
