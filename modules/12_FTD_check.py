# modules/12_FTD_check.py
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import requests
import streamlit as st
import yfinance as yf

# 사이드바 라디오 버튼에 표시될 메뉴명
MENU_NAME = "FTD 체크"
KST = ZoneInfo("Asia/Seoul")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Referer": "https://m.stock.naver.com/",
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
    {"Code": "196170", "Name": "알테오젠", "Market": "KOSDAQ"},
    {"Code": "247540", "Name": "에코프로비엠", "Market": "KOSDAQ"},
    {"Code": "086520", "Name": "에코프로", "Market": "KOSDAQ"},
    {"Code": "277810", "Name": "레인보우로보틱스", "Market": "KOSDAQ"},
    {"Code": "058470", "Name": "리노공업", "Market": "KOSDAQ"},
    {"Code": "039030", "Name": "이오테크닉스", "Market": "KOSDAQ"},
]

PLOTLY_INTERACTIVE_CONFIG = {
    "scrollZoom": True,
    "displayModeBar": True,
    "doubleClick": "reset",
}

# 첨부된 스탠 와인스타인 기준 이미지 로컬 탐색 후보 경로
WEINSTEIN_GUIDE_IMAGE_PATHS = [
    Path("assets/stan_weinstein_guide.jpg"),
    Path("assets/stan_weinstein_guide.png"),
    Path("assets/stan_weinstein_guide.webp"),
    Path(__file__).resolve().parent.parent / "assets" / "stan_weinstein_guide.jpg",
    Path(__file__).resolve().parent.parent / "assets" / "stan_weinstein_guide.png",
]

# 로컬 이미지 파일이 없을 때도 첨부 이미지와 동일하게 고정 표시되는 내장 SVG 다이어그램
WEINSTEIN_GUIDE_SVG = """
<div style="background:#f5f5f4; border:2px solid #111827; border-radius:6px; padding:10px 8px; text-align:center;">
  <svg viewBox="0 0 420 510" width="100%" xmlns="http://www.w3.org/2000/svg" style="font-family: 'Malgun Gothic', 'Apple SD Gothic Neo', sans-serif;">
    <rect x="0" y="0" width="420" height="510" fill="#f5f5f4"/>
    <text x="210" y="28" text-anchor="middle" font-size="20" font-weight="800" fill="#111827">Stock XYZ</text>

    <!-- 상단 고점저항구간 -->
    <text x="128" y="64" text-anchor="middle" font-size="11" font-weight="700" fill="#1f2937">Resistance</text>
    <text x="128" y="77" text-anchor="middle" font-size="11" font-weight="700" fill="#1f2937">zone</text>
    <text x="95" y="102" text-anchor="middle" font-size="18" font-weight="900" fill="#111827">고점저항구간</text>

    <!-- Trading range 좌측 -->
    <text x="26" y="132" text-anchor="middle" font-size="10" font-weight="700" fill="#1f2937" transform="rotate(-90 26 132)">Trading</text>
    <text x="37" y="132" text-anchor="middle" font-size="10" font-weight="700" fill="#1f2937" transform="rotate(-90 37 132)">range</text>
    <path d="M 45 112 L 41 112 L 41 154 L 45 154" fill="none" stroke="#111827" stroke-width="1.3"/>

    <!-- 고점저항구간 상/하단 선 -->
    <line x1="48" y1="112" x2="148" y2="112" stroke="#ef4444" stroke-width="4.5" stroke-linecap="round"/>
    <line x1="148" y1="112" x2="176" y2="112" stroke="#111827" stroke-width="1.5"/>
    <line x1="42" y1="154" x2="176" y2="154" stroke="#111827" stroke-width="1.5"/>

    <!-- Support area & Breakdown & Pullback -->
    <line x1="68" y1="184" x2="68" y2="156" stroke="#111827" stroke-width="1.3"/>
    <polygon points="68,154 65,160 71,160" fill="#111827"/>
    <text x="72" y="198" text-anchor="middle" font-size="10.5" font-weight="700" fill="#1f2937">Support</text>
    <text x="72" y="210" text-anchor="middle" font-size="10.5" font-weight="700" fill="#1f2937">area</text>

    <line x1="120" y1="176" x2="138" y2="156" stroke="#111827" stroke-width="1.3"/>
    <polygon points="140,154 133,157 138,161" fill="#111827"/>
    <text x="115" y="190" text-anchor="middle" font-size="10.5" font-weight="700" fill="#111827">Breakdown</text>

    <line x1="176" y1="134" x2="158" y2="153" stroke="#111827" stroke-width="1.3"/>
    <polygon points="156,155 163,152 158,148" fill="#111827"/>
    <text x="198" y="132" text-anchor="middle" font-size="10.5" font-weight="700" fill="#111827">Pullback</text>

    <!-- 이동평균선 곡선 -->
    <path d="M 35 232 C 62 162, 112 146, 156 154 C 188 162, 212 248, 250 296 C 282 332, 314 338, 344 316 C 368 298, 388 262, 405 232"
          fill="none" stroke="#111827" stroke-width="2.3"/>

    <!-- 주가 파동 꺾은선 -->
    <polyline points="35,204 44,174 51,184 60,146 66,152 78,116 90,152 103,116 115,152 126,116 136,152 142,135 151,164 157,154
                      166,192 174,178 184,224 192,208 202,256 209,242 218,292 225,278 234,328 242,312 252,366
                      265,332 278,366 291,332 304,366 315,314 324,332 336,282 345,296 358,248 367,264 380,218 389,234 402,188"
              fill="none" stroke="#111827" stroke-width="1.7" stroke-linejoin="round"/>

    <!-- 역배열구간 & Downtrend -->
    <line x1="158" y1="154" x2="232" y2="330" stroke="#ef4444" stroke-width="4.0" stroke-linecap="round"/>
    <text x="174" y="236" text-anchor="middle" font-size="10.5" font-weight="700" fill="#111827" transform="rotate(64 174 236)">Downtrend</text>
    <text x="132" y="274" text-anchor="middle" font-size="18" font-weight="900" fill="#111827">역배열구간</text>

    <!-- 하단 지지구간 -->
    <line x1="210" y1="330" x2="362" y2="330" stroke="#111827" stroke-width="1.5"/>
    <line x1="210" y1="366" x2="234" y2="366" stroke="#111827" stroke-width="1.5"/>
    <line x1="234" y1="366" x2="336" y2="366" stroke="#ef4444" stroke-width="4.5" stroke-linecap="round"/>
    <line x1="336" y1="366" x2="362" y2="366" stroke="#111827" stroke-width="1.5"/>

    <!-- 지지구간 라벨 -->
    <line x1="252" y1="388" x2="270" y2="368" stroke="#111827" stroke-width="1.3"/>
    <polygon points="272,366 265,369 270,373" fill="#111827"/>
    <text x="230" y="394" text-anchor="middle" font-size="10.5" font-weight="700" fill="#1f2937">Support</text>
    <text x="230" y="406" text-anchor="middle" font-size="10.5" font-weight="700" fill="#1f2937">area</text>
    <text x="315" y="402" text-anchor="middle" font-size="18" font-weight="900" fill="#111827">지지구간</text>

    <!-- 우측 Trading range & Resistance zone -->
    <path d="M 364 330 L 368 330 L 368 366 L 364 366" fill="none" stroke="#111827" stroke-width="1.3"/>
    <text x="373" y="346" text-anchor="start" font-size="9.5" font-weight="700" fill="#1f2937">Trading</text>
    <text x="373" y="357" text-anchor="start" font-size="9.5" font-weight="700" fill="#1f2937">range</text>
    <text x="312" y="345" text-anchor="start" font-size="9.5" font-weight="700" fill="#1f2937">Resistance</text>
    <text x="312" y="356" text-anchor="start" font-size="9.5" font-weight="700" fill="#1f2937">zone</text>

    <!-- Breakout & Pullback & 정배열구간 & Uptrend & Trendline -->
    <line x1="286" y1="304" x2="310" y2="328" stroke="#111827" stroke-width="1.3"/>
    <polygon points="312,330 309,323 305,327" fill="#111827"/>
    <text x="275" y="298" text-anchor="middle" font-size="10.5" font-weight="700" fill="#111827">Breakout</text>

    <line x1="358" y1="322" x2="328" y2="322" stroke="#111827" stroke-width="1.3"/>
    <polygon points="325,322 331,319 331,325" fill="#111827"/>
    <text x="382" y="325" text-anchor="middle" font-size="10.5" font-weight="700" fill="#111827">Pullback</text>

    <line x1="324" y1="332" x2="405" y2="216" stroke="#ef4444" stroke-width="4.0" stroke-linecap="round"/>
    <text x="292" y="266" text-anchor="middle" font-size="18" font-weight="900" fill="#111827">정배열구간</text>
    <text x="348" y="236" text-anchor="middle" font-size="10.5" font-weight="700" fill="#111827" transform="rotate(-48 348 236)">Uptrend</text>

    <line x1="382" y1="276" x2="371" y2="265" stroke="#111827" stroke-width="1.3"/>
    <polygon points="369,263 372,270 376,266" fill="#111827"/>
    <text x="392" y="289" text-anchor="middle" font-size="10.5" font-weight="700" fill="#111827">Trendline</text>

    <!-- 좌측 하단 핵심 원칙 -->
    <text x="16" y="438" text-anchor="start" font-size="15.5" font-weight="800" fill="#111827">· 역배열에선</text>
    <text x="18" y="458" text-anchor="start" font-size="15" font-weight="600" fill="#111827">Cut your losses</text>
    <text x="16" y="484" text-anchor="start" font-size="15.5" font-weight="800" fill="#111827">· 정배열에선</text>
    <text x="18" y="503" text-anchor="start" font-size="15" font-weight="600" fill="#111827">Let your winners run</text>
  </svg>
</div>
"""


@st.cache_data(ttl=86400, show_spinner=False)
def _load_krx_listing() -> pd.DataFrame:
    """KRX 전체 상장종목(KOSPI/KOSDAQ/KONEX) 마스터 로드"""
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
                    return code, name, mkt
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
            return str(row["Code"]), str(row["Name"]), str(row["Market"])

        exact_code = listing_df[listing_df["Code"] == q.zfill(6)]
        if not exact_code.empty:
            row = exact_code.iloc[0]
            return str(row["Code"]), str(row["Name"]), str(row["Market"])

        partial = listing_df[
            listing_df["Name"].str.contains(q, case=False, na=False, regex=False)
        ]
        if not partial.empty:
            row = partial.iloc[0]
            return str(row["Code"]), str(row["Name"]), str(row["Market"])

    naver_found = _search_naver_stock_code(q)
    if naver_found:
        return naver_found

    cleaned = q.split(".")[0].strip().upper()
    if len(cleaned) == 6 and cleaned.isalnum():
        return cleaned, q, "KRX"

    return None


@st.cache_data(ttl=1800, show_spinner=False)
def _fetch_stock_ohlcv(code: str, market: str) -> pd.DataFrame:
    """
    한국 상장종목 일봉 OHLCV 데이터 조회.
    200일 SMA 및 주봉 50주 SMA 계산에 충분한 과거 데이터를 포함해 조회합니다.
    """
    df = pd.DataFrame()
    fetch_period = "5y"

    try:
        import FinanceDataReader as fdr

        fdr_df = fdr.DataReader(code)
        if isinstance(fdr_df, pd.DataFrame) and not fdr_df.empty:
            df = fdr_df.copy()
    except Exception:
        pass

    if df.empty:
        suffixes = [".KS", ".KQ"]
        mkt_upper = (market or "").upper()
        if "KQ" in mkt_upper or "KOSDAQ" in mkt_upper:
            suffixes = [".KQ", ".KS"]

        for sfx in suffixes:
            try:
                yf_df = yf.download(f"{code}{sfx}", period=fetch_period, auto_adjust=False, progress=False)
                if isinstance(yf_df, pd.DataFrame) and not yf_df.empty:
                    if isinstance(yf_df.columns, pd.MultiIndex):
                        yf_df.columns = yf_df.columns.get_level_values(0)
                    df = yf_df.copy()
                    break
            except Exception:
                continue

    if df.empty:
        return pd.DataFrame()

    df.index = pd.to_datetime(df.index)
    df = df.loc[~df.index.duplicated(keep="last")].sort_index()

    needed = ["Open", "High", "Low", "Close", "Volume"]
    if not all(col in df.columns for col in needed):
        return pd.DataFrame()

    df = df[needed].dropna(subset=["Close", "Volume"]).copy()
    for c in needed:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df = df.dropna(subset=["Close"]).copy()
    df["Volume"] = df["Volume"].fillna(0.0)
    return df


def _trim_2y_period(df: pd.DataFrame) -> pd.DataFrame:
    """이동평균선(20 EMA, 50 SMA, 150 SMA, 200 SMA) 계산 후 최근 2년 구간으로 슬라이싱"""
    if df.empty:
        return df
    last_dt = df.index.max()
    return df.loc[df.index >= (last_dt - pd.DateOffset(years=2))].copy()


def _detect_trading_zones(
    df: pd.DataFrame,
    window: int = 8,
    band_width_pct: float = 0.035,
    max_zones: int = 3,
) -> list[dict]:
    """
    OHLCV 데이터에서 주요 스윙 고점·저점 및 종가 밀집도를 바탕으로
    핵심 트레이딩 구간(low_price ~ high_price)을 추출합니다.
    """
    if df.empty or len(df) < window * 2 + 1:
        return []

    highs = df["High"].to_numpy(dtype=float)
    lows = df["Low"].to_numpy(dtype=float)
    closes = df["Close"].to_numpy(dtype=float)
    last_close = float(closes[-1])
    n = len(df)

    anchor_points: list[tuple[float, int]] = []
    for i in range(window, n - window):
        if highs[i] >= highs[i - window : i + window + 1].max():
            anchor_points.append((float(highs[i]), i))
        if lows[i] <= lows[i - window : i + window + 1].min():
            anchor_points.append((float(lows[i]), i))

    recent_slice = df.iloc[max(0, n - max(window * 3, 20)) :]
    anchor_points.append((float(recent_slice["High"].max()), n - 1))
    anchor_points.append((float(recent_slice["Low"].min()), n - 1))

    anchor_points.sort(key=lambda x: x[0])
    clusters: list[dict] = []
    for price, idx in anchor_points:
        if price <= 0:
            continue
        if not clusters:
            clusters.append({"prices": [price], "last_idx": idx, "count": 1})
        else:
            avg_p = float(np.mean(clusters[-1]["prices"]))
            if abs(price - avg_p) / avg_p <= band_width_pct * 0.85:
                clusters[-1]["prices"].append(price)
                clusters[-1]["last_idx"] = max(clusters[-1]["last_idx"], idx)
                clusters[-1]["count"] += 1
            else:
                clusters.append({"prices": [price], "last_idx": idx, "count": 1})

    zones: list[dict] = []
    for c in clusters:
        mid = float(np.mean(c["prices"]))
        half_span = mid * (band_width_pct * 0.5)
        raw_low = min(c["prices"])
        raw_high = max(c["prices"])
        z_low = min(raw_low, mid - half_span)
        z_high = max(raw_high, mid + half_span)

        in_zone_closes = int(np.sum((closes >= z_low) & (closes <= z_high)))
        recency = c["last_idx"] / max(n, 1)
        score = c["count"] * 2.5 + in_zone_closes * 0.35 + recency * 2.0

        if z_low > last_close * 1.005:
            role = "상단 트레이딩 구간"
        elif z_high < last_close * 0.995:
            role = "하단 트레이딩 구간"
        else:
            role = "현재 트레이딩 구간"

        zones.append({
            "low": float(z_low),
            "high": float(z_high),
            "mid": float(mid),
            "score": float(score),
            "role": role,
        })

    zones.sort(key=lambda z: z["mid"])
    merged: list[dict] = []
    for z in zones:
        if not merged:
            merged.append(z)
        else:
            prev = merged[-1]
            if z["low"] <= prev["high"] * 1.012:
                prev["low"] = min(prev["low"], z["low"])
                prev["high"] = max(prev["high"], z["high"])
                prev["mid"] = (prev["low"] + prev["high"]) * 0.5
                prev["score"] = max(prev["score"], z["score"]) + 1.0
                if prev["low"] <= last_close <= prev["high"]:
                    prev["role"] = "현재 트레이딩 구간"
                elif prev["low"] > last_close:
                    prev["role"] = "상단 트레이딩 구간"
                else:
                    prev["role"] = "하단 트레이딩 구간"
            else:
                merged.append(z)

    top_zones = sorted(merged, key=lambda z: -z["score"])[:max_zones]
    top_zones.sort(key=lambda z: -z["mid"])
    return top_zones


def _add_trading_zones_to_fig(
    fig: go.Figure,
    df: pd.DataFrame,
    zones: list[dict],
) -> None:
    """차트 주가 영역(row=1)에 트레이딩 구간 밴드와 오른쪽 가격 범위를 표기"""
    if df.empty or not zones:
        return

    y_min = float(df["Low"].min())
    y_max = float(df["High"].max())
    y_span = max(y_max - y_min, 1.0)
    min_gap = y_span * 0.045

    palette = [
        ("rgba(56, 189, 248, 0.12)", "#38bdf8", "rgba(12, 74, 110, 0.90)"),
        ("rgba(251, 146, 60, 0.12)", "#fb923c", "rgba(124, 45, 18, 0.90)"),
        ("rgba(167, 139, 250, 0.12)", "#a78bfa", "rgba(76, 29, 149, 0.90)"),
    ]

    label_items: list[tuple[float, str, str, str]] = []
    for idx, z in enumerate(zones, start=1):
        fill_rgba, border_hex, badge_bg = palette[(idx - 1) % len(palette)]
        fig.add_hrect(
            y0=z["low"],
            y1=z["high"],
            fillcolor=fill_rgba,
            line=dict(color=border_hex, width=1.0, dash="dot"),
            row=1,
            col=1,
        )
        text = f"구간{idx}: {z['low']:,.0f} ~ {z['high']:,.0f}원"
        label_items.append((z["mid"], text, border_hex, badge_bg))

    label_items.sort(key=lambda x: x[0])
    adjusted_y: list[float] = []
    for mid_p, _, _, _ in label_items:
        y_pos = mid_p
        if adjusted_y and (y_pos - adjusted_y[-1]) < min_gap:
            y_pos = adjusted_y[-1] + min_gap
        adjusted_y.append(y_pos)

    for (_, label_text, border_hex, badge_bg), y_pos in zip(label_items, adjusted_y):
        fig.add_annotation(
            x=1.004,
            xref="paper",
            y=y_pos,
            yref="y",
            text=f"<b>{label_text}</b>",
            showarrow=False,
            xanchor="left",
            yanchor="middle",
            font=dict(color="#f8fafc", size=10.5),
            bgcolor=badge_bg,
            bordercolor=border_hex,
            borderwidth=1,
            borderpad=3,
        )


def _detect_ftd_signals(
    df: pd.DataFrame,
    pullback_pct: float = -4.0,
    min_ftd_gain_pct: float = 1.5,
    min_day_num: int = 4,
    max_day_num: int = 25,
    vol_mult_prev: float = 1.0,
    vol_mult_avg20: float = 1.0,
) -> pd.DataFrame:
    """
    일봉 OHLCV 기준 이동평균선(20일 EMA, 50일 SMA, 150일 SMA, 200일 SMA) 및
    Rally Attempt Day 1 / Follow-Through Day(FTD) / FTD 깨짐(실패) 탐지
    """
    out = df.copy()
    out["Prev_Close"] = out["Close"].shift(1)
    out["Pct_Change"] = out["Close"].pct_change() * 100.0
    out["Prev_Volume"] = out["Volume"].shift(1)
    out["Vol_MA20"] = out["Volume"].rolling(20, min_periods=5).mean()

    # 이동평균선: 20일 EMA, 50일 SMA, 150일 SMA(30주선 대응), 200일 SMA
    out["EMA_20"] = out["Close"].ewm(span=20, adjust=False).mean()
    out["SMA_50"] = out["Close"].rolling(50, min_periods=10).mean()
    out["SMA_150"] = out["Close"].rolling(150, min_periods=15).mean()
    out["SMA_200"] = out["Close"].rolling(200, min_periods=20).mean()

    out["High_20D"] = out["High"].rolling(20, min_periods=5).max().shift(1)
    out["Drawdown_From_High20"] = np.where(
        out["High_20D"] > 0,
        (out["Close"] - out["High_20D"]) / out["High_20D"] * 100.0,
        0.0,
    )

    out["Is_Rally_Day1"] = False
    out["Rally_Day_Count"] = np.nan
    out["Is_FTD"] = False
    out["FTD_Reason"] = ""
    out["Is_FTD_Failed"] = False
    out["FTD_Fail_Reason"] = ""
    out["FTD_Status"] = ""
    out["FTD_Broken_Date"] = ""

    in_rally = False
    rally_start_idx: int | None = None
    rally_low: float | None = None
    ftd_triggered_in_cycle = False

    active_ftd_idx: int | None = None
    active_ftd_low: float | None = None
    active_ftd_rally_low: float | None = None
    dist_days_after_ftd = 0

    n = len(out)
    for i in range(1, n):
        row = out.iloc[i]
        prev_row = out.iloc[i - 1]
        pct = float(row["Pct_Change"]) if pd.notna(row["Pct_Change"]) else 0.0
        close_val = float(row["Close"])
        prev_close = float(prev_row["Close"])
        low_val = float(row["Low"])
        vol_val = float(row["Volume"])
        prev_vol = float(prev_row["Prev_Volume"]) if pd.notna(prev_row["Prev_Volume"]) else 0.0
        vol_ma20 = float(row["Vol_MA20"]) if pd.notna(row["Vol_MA20"]) else 0.0
        dd_high20 = float(row["Drawdown_From_High20"]) if pd.notna(row["Drawdown_From_High20"]) else 0.0

        # 1. 현재 활성화된 FTD가 깨졌는지 먼저 점검
        if active_ftd_idx is not None:
            days_from_ftd = i - active_ftd_idx
            if days_from_ftd <= 5 and pct <= -0.2 and prev_vol > 0 and vol_val > prev_vol:
                dist_days_after_ftd += 1

            fail_reason = ""
            if active_ftd_rally_low is not None and close_val < active_ftd_rally_low:
                fail_reason = f"랠리 저점({active_ftd_rally_low:,.0f}원) 종가 이탈"
            elif active_ftd_low is not None and close_val < active_ftd_low:
                fail_reason = f"FTD 당일 저가({active_ftd_low:,.0f}원) 종가 이탈"
            elif days_from_ftd <= 5 and dist_days_after_ftd >= 3:
                fail_reason = "FTD 직후 5거래일 내 분배일 3회 누적"

            if fail_reason:
                ftd_date_str = out.index[active_ftd_idx].strftime("%Y-%m-%d")
                broken_date_str = out.index[i].strftime("%Y-%m-%d")
                out.iloc[i, out.columns.get_loc("Is_FTD_Failed")] = True
                out.iloc[i, out.columns.get_loc("FTD_Fail_Reason")] = (
                    f"{ftd_date_str} FTD 깨짐 ({fail_reason})"
                )
                out.iloc[active_ftd_idx, out.columns.get_loc("FTD_Status")] = f"❌ 깨짐 ({broken_date_str})"
                out.iloc[active_ftd_idx, out.columns.get_loc("FTD_Broken_Date")] = broken_date_str

                active_ftd_idx = None
                active_ftd_low = None
                active_ftd_rally_low = None
                dist_days_after_ftd = 0
                in_rally = False
                rally_start_idx = None
                rally_low = None
                ftd_triggered_in_cycle = False

        # 2. 기존 랠리 사이클 진행 중 무효화 또는 만료 체크
        if in_rally and rally_start_idx is not None:
            elapsed = i - rally_start_idx + 1
            if rally_low is not None and low_val < rally_low * 0.94 and not ftd_triggered_in_cycle:
                in_rally = False
                rally_start_idx = None
                rally_low = None
                ftd_triggered_in_cycle = False
            elif elapsed > max_day_num:
                in_rally = False
                rally_start_idx = None
                rally_low = None
                ftd_triggered_in_cycle = False

        # 3. 새로운 랠리 시도 1일차 탐색
        if not in_rally:
            is_pullback_zone = dd_high20 <= pullback_pct
            is_rebound_day = (close_val > prev_close) or (close_val >= float(row["Open"]) and pct >= 0.0)
            if is_pullback_zone and is_rebound_day:
                in_rally = True
                rally_start_idx = i
                rally_low = low_val
                ftd_triggered_in_cycle = False
                out.iloc[i, out.columns.get_loc("Is_Rally_Day1")] = True
                out.iloc[i, out.columns.get_loc("Rally_Day_Count")] = 1

        # 4. 진행 중인 랠리 일차 카운트 및 FTD 판별
        if in_rally and rally_start_idx is not None:
            day_num = i - rally_start_idx + 1
            if rally_low is not None:
                rally_low = min(rally_low, low_val)
            out.iloc[i, out.columns.get_loc("Rally_Day_Count")] = day_num

            vol_ok_prev = (vol_val >= prev_vol * vol_mult_prev) if prev_vol > 0 else True
            vol_ok_avg20 = (vol_val >= vol_ma20 * vol_mult_avg20) if vol_ma20 > 0 else True

            if (
                not ftd_triggered_in_cycle
                and min_day_num <= day_num <= max_day_num
                and pct >= min_ftd_gain_pct
                and close_val > prev_close
                and vol_ok_prev
                and vol_ok_avg20
            ):
                out.iloc[i, out.columns.get_loc("Is_FTD")] = True
                ftd_triggered_in_cycle = True
                vol_ratio_str = f"{vol_val / prev_vol:.2f}배" if prev_vol > 0 else "-"
                out.iloc[i, out.columns.get_loc("FTD_Reason")] = (
                    f"랠리 {day_num}일차 | 등락률 {pct:+.2f}% | 거래량/전일 {vol_ratio_str}"
                )
                out.iloc[i, out.columns.get_loc("FTD_Status")] = "✅ 유효 유지"

                active_ftd_idx = i
                active_ftd_low = low_val
                active_ftd_rally_low = rally_low
                dist_days_after_ftd = 0

    return out


def _build_ftd_chart(df: pd.DataFrame, company_name: str, code: str) -> go.Figure:
    """일봉(최근 2년) + 이평선(20 EMA, 50 SMA, 200 SMA) + Day1/FTD/FTD깨짐(X) + 우측 트레이딩 구간"""
    fig = make_subplots(
        rows=2,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.06,
        row_heights=[0.72, 0.28],
    )

    fig.add_trace(
        go.Candlestick(
            x=df.index,
            open=df["Open"],
            high=df["High"],
            low=df["Low"],
            close=df["Close"],
            name="일봉",
            increasing_line_color="#ef4444",
            decreasing_line_color="#3b82f6",
        ),
        row=1,
        col=1,
    )

    fig.add_trace(
        go.Scatter(
            x=df.index,
            y=df["EMA_20"],
            mode="lines",
            name="20일 EMA",
            line=dict(color="#22c55e", width=1.6),
            hovertemplate="날짜: %{x|%Y-%m-%d}<br>20일 EMA: %{y:,.0f}원<extra></extra>",
        ),
        row=1,
        col=1,
    )

    fig.add_trace(
        go.Scatter(
            x=df.index,
            y=df["SMA_50"],
            mode="lines",
            name="50일 SMA",
            line=dict(color="#f59e0b", width=1.8),
            hovertemplate="날짜: %{x|%Y-%m-%d}<br>50일 SMA: %{y:,.0f}원<extra></extra>",
        ),
        row=1,
        col=1,
    )

    fig.add_trace(
        go.Scatter(
            x=df.index,
            y=df["SMA_200"],
            mode="lines",
            name="200일 SMA",
            line=dict(color="#a855f7", width=2.0),
            hovertemplate="날짜: %{x|%Y-%m-%d}<br>200일 SMA: %{y:,.0f}원<extra></extra>",
        ),
        row=1,
        col=1,
    )

    day1_df = df[df["Is_Rally_Day1"]]
    if not day1_df.empty:
        fig.add_trace(
            go.Scatter(
                x=day1_df.index,
                y=day1_df["Low"] * 0.985,
                mode="markers+text",
                name="랠리 1일차 (Day 1)",
                text=["D1"] * len(day1_df),
                textposition="bottom center",
                textfont=dict(color="#38bdf8", size=11),
                marker=dict(symbol="triangle-up", size=11, color="#38bdf8"),
                hovertemplate="날짜: %{x|%Y-%m-%d}<br>랠리 1일차 (Day 1)<br>저가: %{y:,.0f}원<extra></extra>",
            ),
            row=1,
            col=1,
        )

    ftd_df = df[df["Is_FTD"]]
    if not ftd_df.empty:
        fig.add_trace(
            go.Scatter(
                x=ftd_df.index,
                y=ftd_df["High"] * 1.02,
                mode="markers+text",
                name="Follow-Through Day (FTD)",
                text=["FTD"] * len(ftd_df),
                textposition="top center",
                textfont=dict(color="#22c55e", size=12),
                marker=dict(symbol="star", size=15, color="#22c55e"),
                hovertemplate=(
                    "<b>FTD 발생</b><br>"
                    "날짜: %{x|%Y-%m-%d}<br>"
                    "종가: %{customdata[0]:,.0f}원 (%{customdata[1]:+.2f}%)<br>"
                    "%{customdata[2]}<br>"
                    "상태: %{customdata[3]}<extra></extra>"
                ),
                customdata=np.column_stack([
                    ftd_df["Close"].values,
                    ftd_df["Pct_Change"].fillna(0.0).values,
                    ftd_df["FTD_Reason"].fillna("").values,
                    ftd_df["FTD_Status"].fillna("").values,
                ]),
            ),
            row=1,
            col=1,
        )

    failed_df = df[df["Is_FTD_Failed"]]
    if not failed_df.empty:
        fig.add_trace(
            go.Scatter(
                x=failed_df.index,
                y=failed_df["High"] * 1.025,
                mode="markers+text",
                name="FTD 깨짐 (실패)",
                text=["FTD 깨짐"] * len(failed_df),
                textposition="top center",
                textfont=dict(color="#f87171", size=11),
                marker=dict(
                    symbol="x",
                    size=14,
                    color="#ef4444",
                    line=dict(width=2.5, color="#ffffff"),
                ),
                hovertemplate=(
                    "<b>❌ FTD 깨짐 (무효화)</b><br>"
                    "날짜: %{x|%Y-%m-%d}<br>"
                    "종가: %{customdata[0]:,.0f}원 (%{customdata[1]:+.2f}%)<br>"
                    "사유: %{customdata[2]}<extra></extra>"
                ),
                customdata=np.column_stack([
                    failed_df["Close"].values,
                    failed_df["Pct_Change"].fillna(0.0).values,
                    failed_df["FTD_Fail_Reason"].fillna("").values,
                ]),
            ),
            row=1,
            col=1,
        )

    vol_colors = [
        "#ef4444" if c >= o else "#3b82f6"
        for o, c in zip(df["Open"], df["Close"])
    ]
    fig.add_trace(
        go.Bar(
            x=df.index,
            y=df["Volume"],
            name="거래량",
            marker_color=vol_colors,
            opacity=0.75,
        ),
        row=2,
        col=1,
    )

    zones = _detect_trading_zones(df, window=8, band_width_pct=0.035, max_zones=3)
    _add_trading_zones_to_fig(fig, df, zones)

    fig.update_layout(
        title=dict(
            text=f"<b>{company_name} ({code}) - 일봉 FTD 및 트레이딩 구간(최근 2년 · 20 EMA / 50 SMA / 200 SMA)</b>",
            font=dict(size=18, color="#f8fafc"),
            x=0.02,
        ),
        dragmode="pan",
        paper_bgcolor="#0f172a",
        plot_bgcolor="#0f172a",
        height=650,
        xaxis_rangeslider_visible=False,
        margin=dict(l=45, r=195, t=55, b=30),
        legend=dict(
            orientation="h",
            yanchor="bottom",
            y=1.01,
            xanchor="right",
            x=1.0,
            font=dict(color="#e2e8f0", size=11),
        ),
        xaxis2=dict(tickformat="%Y-%m-%d", gridcolor="#1e293b", tickfont=dict(color="#cbd5e1")),
        xaxis=dict(gridcolor="#1e293b", tickfont=dict(color="#cbd5e1")),
        yaxis=dict(gridcolor="#1e293b", tickformat=",", tickfont=dict(color="#cbd5e1")),
        yaxis2=dict(gridcolor="#1e293b", tickformat=",", tickfont=dict(color="#cbd5e1")),
    )
    return fig


def _build_weekly_chart(df_daily: pd.DataFrame, company_name: str, code: str) -> go.Figure:
    """일봉 데이터를 주봉(W-FRI)으로 변환 후 최근 2년 주봉 차트 + 오른쪽 트레이딩 구간 표기"""
    weekly = pd.DataFrame({
        "Open": df_daily["Open"].resample("W-FRI").first(),
        "High": df_daily["High"].resample("W-FRI").max(),
        "Low": df_daily["Low"].resample("W-FRI").min(),
        "Close": df_daily["Close"].resample("W-FRI").last(),
        "Volume": df_daily["Volume"].resample("W-FRI").sum(),
    }).dropna(subset=["Open", "High", "Low", "Close"])

    weekly["EMA_20W"] = weekly["Close"].ewm(span=20, adjust=False).mean()
    weekly["SMA_50W"] = weekly["Close"].rolling(50, min_periods=10).mean()

    if not weekly.empty:
        cutoff_2y = weekly.index.max() - pd.DateOffset(years=2)
        weekly = weekly.loc[weekly.index >= cutoff_2y].copy()

    fig = make_subplots(
        rows=2,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.06,
        row_heights=[0.72, 0.28],
    )

    fig.add_trace(
        go.Candlestick(
            x=weekly.index,
            open=weekly["Open"],
            high=weekly["High"],
            low=weekly["Low"],
            close=weekly["Close"],
            name="주봉",
            increasing_line_color="#ef4444",
            decreasing_line_color="#3b82f6",
        ),
        row=1,
        col=1,
    )

    fig.add_trace(
        go.Scatter(
            x=weekly.index,
            y=weekly["EMA_20W"],
            mode="lines",
            name="20주 EMA",
            line=dict(color="#22c55e", width=1.8),
            hovertemplate="주봉 날짜: %{x|%Y-%m-%d}<br>20주 EMA: %{y:,.0f}원<extra></extra>",
        ),
        row=1,
        col=1,
    )

    fig.add_trace(
        go.Scatter(
            x=weekly.index,
            y=weekly["SMA_50W"],
            mode="lines",
            name="50주 SMA",
            line=dict(color="#f59e0b", width=2.0),
            hovertemplate="주봉 날짜: %{x|%Y-%m-%d}<br>50주 SMA: %{y:,.0f}원<extra></extra>",
        ),
        row=1,
        col=1,
    )

    vol_colors = [
        "#ef4444" if c >= o else "#3b82f6"
        for o, c in zip(weekly["Open"], weekly["Close"])
    ]
    fig.add_trace(
        go.Bar(
            x=weekly.index,
            y=weekly["Volume"],
            name="주간 거래량",
            marker_color=vol_colors,
            opacity=0.75,
        ),
        row=2,
        col=1,
    )

    zones_w = _detect_trading_zones(weekly, window=4, band_width_pct=0.045, max_zones=3)
    _add_trading_zones_to_fig(fig, weekly, zones_w)

    fig.update_layout(
        title=dict(
            text=f"<b>{company_name} ({code}) - 주봉 차트 및 트레이딩 구간 (최근 2년 · 20주 EMA / 50주 SMA)</b>",
            font=dict(size=18, color="#f8fafc"),
            x=0.02,
        ),
        dragmode="pan",
        paper_bgcolor="#0f172a",
        plot_bgcolor="#0f172a",
        height=570,
        xaxis_rangeslider_visible=False,
        margin=dict(l=45, r=195, t=55, b=30),
        legend=dict(
            orientation="h",
            yanchor="bottom",
            y=1.01,
            xanchor="right",
            x=1.0,
            font=dict(color="#e2e8f0", size=11),
        ),
        xaxis2=dict(tickformat="%Y-%m-%d", gridcolor="#1e293b", tickfont=dict(color="#cbd5e1")),
        xaxis=dict(gridcolor="#1e293b", tickfont=dict(color="#cbd5e1")),
        yaxis=dict(gridcolor="#1e293b", tickformat=",", tickfont=dict(color="#cbd5e1")),
        yaxis2=dict(gridcolor="#1e293b", tickformat=",", tickfont=dict(color="#cbd5e1")),
    )
    return fig


def _build_weinstein_daily_chart(df_daily: pd.DataFrame, company_name: str, code: str) -> go.Figure:
    """
    일봉 차트(최근 2년 · 150일 SMA 기준) 위에 첨부 이미지의 스탠 와인스타인 구조 요소를 직접 표기:
    - 고점저항구간 (Resistance zone / Support area / Trading range / 상단 빨간 저항선)
    - Breakdown / Pullback / 역배열구간 / Downtrend (하락 빨간 추세선)
    - 지지구간 (Support area / Resistance zone / Trading range / 하단 빨간 지지선)
    - Breakout / Pullback / 정배열구간 / Uptrend / Trendline (상승 빨간 추세선)
    """
    fig = go.Figure()

    if df_daily.empty:
        return fig

    n = len(df_daily)
    y_min = float(df_daily["Low"].min())
    y_max = float(df_daily["High"].max())
    y_span = max(y_max - y_min, 1.0)

    # 1. 일봉 종가 추이선 + 150일 SMA(30주선 대응 기준선)
    fig.add_trace(
        go.Scatter(
            x=df_daily.index,
            y=df_daily["Close"],
            mode="lines",
            name="일봉 종가",
            line=dict(color="#111827", width=1.6),
            hovertemplate="날짜: %{x|%Y-%m-%d}<br>일봉 종가: %{y:,.0f}원<extra></extra>",
        )
    )

    fig.add_trace(
        go.Scatter(
            x=df_daily.index,
            y=df_daily["SMA_150"],
            mode="lines",
            name="150일 SMA (30주선 대응)",
            line=dict(color="#1f2937", width=2.8),
            hovertemplate="날짜: %{x|%Y-%m-%d}<br>150일 SMA: %{y:,.0f}원<extra></extra>",
        )
    )

    # 2. 일봉 내 최고점 주변(고점저항구간)과 최저점 주변(지지구간) 산출
    global_high_idx = int(np.argmax(df_daily["High"].to_numpy(dtype=float)))
    global_low_idx = int(np.argmin(df_daily["Low"].to_numpy(dtype=float)))

    half_win = max(12, n // 12)
    top_center = max(half_win, min(n - half_win - 1, global_high_idx))
    top_s = max(0, top_center - half_win)
    top_e = min(n - 1, top_center + half_win)
    top_slice = df_daily.iloc[top_s : top_e + 1]
    top_res = float(top_slice["High"].max())
    top_sup = float(np.percentile(top_slice["Low"].to_numpy(dtype=float), 25))
    if top_res - top_sup < y_span * 0.055:
        top_sup = top_res - y_span * 0.075

    bot_center = max(half_win, min(n - half_win - 1, global_low_idx))
    bot_s = max(0, bot_center - half_win)
    bot_e = min(n - 1, bot_center + half_win)
    bot_slice = df_daily.iloc[bot_s : bot_e + 1]
    bot_sup = float(bot_slice["Low"].min())
    bot_res = float(np.percentile(bot_slice["High"].to_numpy(dtype=float), 75))
    if bot_res - bot_sup < y_span * 0.055:
        bot_res = bot_sup + y_span * 0.075

    # 3. 고점저항구간 (상단 빨간 굵은 선 + 하단 지지 경계선)
    x_top_0 = df_daily.index[top_s]
    x_top_1 = df_daily.index[top_e]
    x_top_mid = df_daily.index[(top_s + top_e) // 2]

    fig.add_shape(
        type="line",
        x0=x_top_0,
        x1=x_top_1,
        y0=top_res,
        y1=top_res,
        line=dict(color="#ef4444", width=5.0),
    )
    fig.add_shape(
        type="line",
        x0=x_top_0,
        x1=x_top_1,
        y0=top_sup,
        y1=top_sup,
        line=dict(color="#111827", width=1.6),
    )

    fig.add_annotation(
        x=x_top_mid,
        y=top_res + y_span * 0.045,
        text="<b>고점저항구간</b>",
        showarrow=False,
        font=dict(size=14, color="#111827"),
    )
    fig.add_annotation(
        x=x_top_mid,
        y=top_res + y_span * 0.115,
        text="<b>Resistance<br>zone</b>",
        showarrow=False,
        font=dict(size=10.5, color="#1f2937"),
    )
    fig.add_annotation(
        x=df_daily.index[min(n - 1, top_s + 3)],
        y=top_sup,
        ax=0,
        ay=34,
        text="<b>Support<br>area</b>",
        showarrow=True,
        arrowhead=2,
        arrowwidth=1.3,
        arrowcolor="#111827",
        font=dict(size=10.5, color="#1f2937"),
    )
    fig.add_annotation(
        x=x_top_0,
        y=(top_res + top_sup) * 0.5,
        xanchor="right",
        text="<b>Trading<br>range</b>",
        showarrow=False,
        font=dict(size=10, color="#1f2937"),
    )

    # 4. Breakdown & Pullback 및 역배열구간 (Downtrend)
    bd_idx = min(n - 1, top_e)
    bd_x = df_daily.index[bd_idx]
    fig.add_annotation(
        x=bd_x,
        y=top_sup,
        ax=-26,
        ay=34,
        text="<b>Breakdown</b>",
        showarrow=True,
        arrowhead=2,
        arrowwidth=1.3,
        arrowcolor="#111827",
        font=dict(size=10.5, color="#111827"),
    )
    fig.add_annotation(
        x=bd_x,
        y=top_sup,
        ax=30,
        ay=-26,
        text="<b>Pullback</b>",
        showarrow=True,
        arrowhead=2,
        arrowwidth=1.3,
        arrowcolor="#111827",
        font=dict(size=10.5, color="#111827"),
    )

    if top_e < bot_s and (bot_s - top_e) >= 5:
        down_slice = df_daily.iloc[top_e : bot_s + 1]
        d_x0 = down_slice.index[0]
        d_y0 = float(down_slice["High"].iloc[0])
        d_x1 = down_slice.index[-1]
        d_y1 = float(down_slice["High"].iloc[-1])
        fig.add_shape(
            type="line",
            x0=d_x0,
            x1=d_x1,
            y0=d_y0,
            y1=d_y1,
            line=dict(color="#ef4444", width=3.8),
        )
        d_mid_idx = (top_e + bot_s) // 2
        d_mid_y = (d_y0 + d_y1) * 0.5
        fig.add_annotation(
            x=df_daily.index[d_mid_idx],
            y=d_mid_y - y_span * 0.04,
            xanchor="right",
            text="<b>Downtrend</b>",
            textangle=45,
            showarrow=False,
            font=dict(size=10.5, color="#111827"),
        )
        fig.add_annotation(
            x=df_daily.index[d_mid_idx],
            y=d_mid_y - y_span * 0.13,
            xanchor="right",
            text="<b>역배열구간</b>",
            showarrow=False,
            font=dict(size=14, color="#111827"),
        )

    # 5. 지지구간 (하단 빨간 굵은 선 + 상단 저항 경계선)
    x_bot_0 = df_daily.index[bot_s]
    x_bot_1 = df_daily.index[bot_e]
    x_bot_mid = df_daily.index[(bot_s + bot_e) // 2]

    fig.add_shape(
        type="line",
        x0=x_bot_0,
        x1=x_bot_1,
        y0=bot_res,
        y1=bot_res,
        line=dict(color="#111827", width=1.6),
    )
    fig.add_shape(
        type="line",
        x0=x_bot_0,
        x1=x_bot_1,
        y0=bot_sup,
        y1=bot_sup,
        line=dict(color="#ef4444", width=5.0),
    )

    fig.add_annotation(
        x=x_bot_mid,
        y=bot_sup - y_span * 0.06,
        text="<b>지지구간</b>",
        showarrow=False,
        font=dict(size=14, color="#111827"),
    )
    fig.add_annotation(
        x=df_daily.index[min(n - 1, bot_s + 3)],
        y=bot_sup,
        ax=-28,
        ay=28,
        text="<b>Support<br>area</b>",
        showarrow=True,
        arrowhead=2,
        arrowwidth=1.3,
        arrowcolor="#111827",
        font=dict(size=10.5, color="#1f2937"),
    )
    fig.add_annotation(
        x=df_daily.index[max(0, bot_e - 3)],
        y=bot_res,
        ax=14,
        ay=26,
        text="<b>Resistance<br>zone</b>",
        showarrow=True,
        arrowhead=2,
        arrowwidth=1.3,
        arrowcolor="#111827",
        font=dict(size=10.5, color="#1f2937"),
    )
    fig.add_annotation(
        x=x_bot_1,
        y=(bot_res + bot_sup) * 0.5,
        xanchor="left",
        text="<b> Trading range</b>",
        showarrow=False,
        font=dict(size=10, color="#1f2937"),
    )

    # 6. Breakout & Pullback 및 정배열구간 (Uptrend / Trendline)
    bo_idx = min(n - 1, bot_e)
    bo_x = df_daily.index[bo_idx]
    fig.add_annotation(
        x=bo_x,
        y=bot_res,
        ax=-28,
        ay=-32,
        text="<b>Breakout</b>",
        showarrow=True,
        arrowhead=2,
        arrowwidth=1.3,
        arrowcolor="#111827",
        font=dict(size=10.5, color="#111827"),
    )
    fig.add_annotation(
        x=bo_x,
        y=bot_res,
        ax=38,
        ay=0,
        text="<b>Pullback</b>",
        showarrow=True,
        arrowhead=2,
        arrowwidth=1.3,
        arrowcolor="#111827",
        font=dict(size=10.5, color="#111827"),
    )

    if bot_e < n - 5:
        up_slice = df_daily.iloc[bot_e:]
        u_x0 = up_slice.index[0]
        u_y0 = float(up_slice["Low"].iloc[0])
        u_x1 = up_slice.index[-1]
        u_y1 = float(up_slice["Low"].iloc[-1])
        fig.add_shape(
            type="line",
            x0=u_x0,
            x1=u_x1,
            y0=u_y0,
            y1=u_y1,
            line=dict(color="#ef4444", width=3.8),
        )
        u_mid_idx = (bot_e + n - 1) // 2
        u_mid_y = (u_y0 + u_y1) * 0.5
        fig.add_annotation(
            x=df_daily.index[u_mid_idx],
            y=u_mid_y + y_span * 0.14,
            text="<b>정배열구간</b>",
            showarrow=False,
            font=dict(size=14, color="#111827"),
        )
        fig.add_annotation(
            x=df_daily.index[u_mid_idx],
            y=u_mid_y + y_span * 0.08,
            text="<b>Uptrend</b>",
            textangle=-32,
            showarrow=False,
            font=dict(size=10.5, color="#111827"),
        )
        fig.add_annotation(
            x=df_daily.index[min(n - 1, u_mid_idx + 2)],
            y=u_mid_y - y_span * 0.05,
            xanchor="left",
            text="<b>Trendline</b>",
            showarrow=False,
            font=dict(size=10.5, color="#111827"),
        )

    fig.update_layout(
        title=dict(
            text=f"<b>{company_name} ({code}) — 스탠와인스타인 일봉 가격 분석 (150일 SMA)</b>",
            font=dict(size=18, color="#111827"),
            x=0.5,
            xanchor="center",
        ),
        dragmode="pan",
        paper_bgcolor="#f5f5f4",
        plot_bgcolor="#f5f5f4",
        height=610,
        margin=dict(l=60, r=85, t=60, b=40),
        legend=dict(
            orientation="h",
            yanchor="bottom",
            y=1.01,
            xanchor="right",
            x=1.0,
            font=dict(color="#111827", size=11),
        ),
        xaxis=dict(
            tickformat="%Y-%m-%d",
            gridcolor="#e5e7eb",
            linecolor="#111827",
            linewidth=1.5,
            mirror=True,
            tickfont=dict(color="#111827"),
        ),
        yaxis=dict(
            gridcolor="#e5e7eb",
            linecolor="#111827",
            linewidth=1.5,
            mirror=True,
            tickformat=",",
            tickfont=dict(color="#111827"),
            range=[y_min - y_span * 0.22, y_max + y_span * 0.22],
        ),
    )
    return fig


def _render_weinstein_guide_panel() -> None:
    """일봉 차트 오른쪽에 스탠와인스타인 기준 다이어그램 이미지를 고정 표시"""
    found_path = next((p for p in WEINSTEIN_GUIDE_IMAGE_PATHS if p.is_file()), None)
    if found_path is not None:
        st.image(
            str(found_path),
            caption="스탠 와인스타인 4단계 매매 구조 기준표",
            use_container_width=True,
        )
    else:
        st.markdown(WEINSTEIN_GUIDE_SVG, unsafe_allow_html=True)
        st.caption("스탠 와인스타인 4단계 매매 구조 기준표")


def render():
    now = datetime.now(KST)
    run_timestamp = now.strftime("%Y-%m-%d %H:%M:%S (KST)")

    st.markdown("## 🎯 한국 상장기업 Follow-Through Day (FTD) 체크")
    st.caption(
        f"일봉·주봉 최근 2년 기준 | 20일 EMA · 50일 SMA · 200일 SMA | FTD(★) · FTD 깨짐(✕) · 우측 트레이딩 구간 | 조회 시각: {run_timestamp}"
    )

    listing_df = _load_krx_listing()

    col_in, col_btn = st.columns([7, 2])
    with col_in:
        company_input = st.text_input(
            "한국 상장기업명 (또는 6자리 종목코드)",
            value="삼성전자",
            placeholder="예: 삼성전자, SK하이닉스, 한미반도체, 알테오젠",
            key="ftd_company_input",
        )
    with col_btn:
        st.markdown("<div style='height: 28px;'></div>", unsafe_allow_html=True)
        if st.button("🔄 조회", use_container_width=True, key="ftd_refresh_btn"):
            st.cache_data.clear()
            st.rerun()

    with st.expander("⚙️ FTD 판별 기준 파라미터 설정", expanded=False):
        p1, p2, p3, p4 = st.columns(4)
        with p1:
            pullback_pct = st.slider("직전 20일 고점 대비 조정(%)", -25.0, -1.0, -4.0, 0.5, key="ftd_pb")
        with p2:
            min_ftd_gain = st.slider("FTD 당일 최소 상승률(%)", 0.5, 8.0, 1.5, 0.1, key="ftd_gain")
        with p3:
            min_day_num = st.number_input("FTD 최소 랠리 일차", min_value=2, max_value=10, value=4, key="ftd_min_d")
        with p4:
            max_day_num = st.number_input("FTD 최대 랠리 일차", min_value=10, max_value=40, value=25, key="ftd_max_d")

        v1, v2 = st.columns(2)
        with v1:
            vol_mult_prev = st.slider("전일 거래량 대비 배수", 0.5, 3.0, 1.0, 0.1, key="ftd_vol_prev")
        with v2:
            vol_mult_avg20 = st.slider("20일 평균 거래량 대비 배수", 0.5, 3.0, 1.0, 0.1, key="ftd_vol_avg20")

    resolved = _resolve_company(company_input, listing_df)
    if not resolved:
        st.warning(f"'{company_input}'에 해당하는 한국 상장기업을 찾지 못했습니다. 기업명 또는 종목코드를 다시 입력해 주세요.")
        return

    code, company_name, market = resolved

    with st.spinner(f"{company_name} ({code}) 일봉 데이터를 불러와 FTD 신호 및 트레이딩 구간을 계산하는 중입니다..."):
        df_ohlcv_full = _fetch_stock_ohlcv(code, market)

    if df_ohlcv_full.empty:
        st.error(f"{company_name} ({code})의 주가 시세 데이터를 가져오지 못했습니다.")
        return

    df_ftd_full = _detect_ftd_signals(
        df_ohlcv_full,
        pullback_pct=float(pullback_pct),
        min_ftd_gain_pct=float(min_ftd_gain),
        min_day_num=int(min_day_num),
        max_day_num=int(max_day_num),
        vol_mult_prev=float(vol_mult_prev),
        vol_mult_avg20=float(vol_mult_avg20),
    )
    df_ftd = _trim_2y_period(df_ftd_full)

    latest = df_ftd.iloc[-1]
    latest_close = float(latest["Close"])
    latest_pct = float(latest["Pct_Change"]) if pd.notna(latest["Pct_Change"]) else 0.0
    ftd_events = df_ftd[df_ftd["Is_FTD"]].copy()
    failed_events = df_ftd[df_ftd["Is_FTD_Failed"]].copy()
    last_ftd_str = ftd_events.index[-1].strftime("%Y-%m-%d") if not ftd_events.empty else "없음"
    last_ftd_status = str(ftd_events["FTD_Status"].iloc[-1]) if not ftd_events.empty else "신호 미발생"

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("종목", f"{company_name} ({code})", market)
    m2.metric("최근 종가", f"{latest_close:,.0f}원", f"{latest_pct:+.2f}%")
    m3.metric("최근 2년 FTD 발생 / 깨짐", f"{len(ftd_events)}회 / {len(failed_events)}회")
    m4.metric("최근 FTD 발생일", last_ftd_str, last_ftd_status)

    ema20_val = float(latest["EMA_20"]) if pd.notna(latest["EMA_20"]) else np.nan
    sma50_val = float(latest["SMA_50"]) if pd.notna(latest["SMA_50"]) else np.nan
    sma200_val = float(latest["SMA_200"]) if pd.notna(latest["SMA_200"]) else np.nan
    ma_c1, ma_c2, ma_c3 = st.columns(3)
    ma_c1.metric("20일 EMA", f"{ema20_val:,.0f}원" if pd.notna(ema20_val) else "-")
    ma_c2.metric("50일 SMA", f"{sma50_val:,.0f}원" if pd.notna(sma50_val) else "-")
    ma_c3.metric("200일 SMA", f"{sma200_val:,.0f}원" if pd.notna(sma200_val) else "-")

    if bool(latest["Is_FTD_Failed"]):
        st.error(f"❌ **오늘({df_ftd.index[-1].strftime('%Y-%m-%d')}) FTD가 깨졌습니다!** — {latest['FTD_Fail_Reason']}")
    elif bool(latest["Is_FTD"]):
        st.success(f"🚀 **오늘({df_ftd.index[-1].strftime('%Y-%m-%d')}) FTD 신호가 발생했습니다!** — {latest['FTD_Reason']}")
    elif pd.notna(latest["Rally_Day_Count"]):
        st.info(
            f"📈 현재 **랠리 시도 {int(latest['Rally_Day_Count'])}일차** 진행 중입니다 "
            f"(FTD 판별 구간: {int(min_day_num)}~{int(max_day_num)}일차)."
        )

    st.plotly_chart(
        _build_ftd_chart(df_ftd, company_name, code),
        use_container_width=True,
        config=PLOTLY_INTERACTIVE_CONFIG,
    )

    st.markdown("### 📋 FTD 발생 이력 (최근 2년)")
    if ftd_events.empty:
        st.info("최근 2년 및 설정한 FTD 조건에 해당하는 발생일이 없습니다. 파라미터를 조정해 다시 확인해 보세요.")
    else:
        history_rows = []
        for dt_idx, r in ftd_events.iloc[::-1].iterrows():
            vol_ratio_prev = (
                float(r["Volume"]) / float(r["Prev_Volume"])
                if pd.notna(r["Prev_Volume"]) and float(r["Prev_Volume"]) > 0
                else np.nan
            )
            vol_ratio_avg20 = (
                float(r["Volume"]) / float(r["Vol_MA20"])
                if pd.notna(r["Vol_MA20"]) and float(r["Vol_MA20"]) > 0
                else np.nan
            )
            history_rows.append({
                "FTD 날짜": dt_idx.strftime("%Y-%m-%d"),
                "FTD 상태": r["FTD_Status"] if r["FTD_Status"] else "✅ 유효 유지",
                "랠리 일차": f"{int(r['Rally_Day_Count'])}일차" if pd.notna(r["Rally_Day_Count"]) else "-",
                "종가(원)": f"{float(r['Close']):,.0f}",
                "당일 등락률": f"{float(r['Pct_Change']):+.2f}%" if pd.notna(r["Pct_Change"]) else "-",
                "20일 EMA": f"{float(r['EMA_20']):,.0f}" if pd.notna(r["EMA_20"]) else "-",
                "50일 SMA": f"{float(r['SMA_50']):,.0f}" if pd.notna(r["SMA_50"]) else "-",
                "200일 SMA": f"{float(r['SMA_200']):,.0f}" if pd.notna(r["SMA_200"]) else "-",
                "전일 대비 거래량": f"{vol_ratio_prev:.2f}배" if pd.notna(vol_ratio_prev) else "-",
                "20일 평균 대비": f"{vol_ratio_avg20:.2f}배" if pd.notna(vol_ratio_avg20) else "-",
            })
        st.dataframe(pd.DataFrame(history_rows), use_container_width=True, hide_index=True)

    st.markdown("---")
    st.markdown("### 📈 주봉 차트 (최근 2년)")
    st.plotly_chart(
        _build_weekly_chart(df_ftd_full, company_name, code),
        use_container_width=True,
        config=PLOTLY_INTERACTIVE_CONFIG,
    )

    st.markdown("---")
    st.markdown("### 📊 스탠와인스타인 가격 분석")
    col_chart, col_guide = st.columns([7, 3], gap="medium")
    with col_chart:
        st.plotly_chart(
            _build_weinstein_daily_chart(df_ftd, company_name, code),
            use_container_width=True,
            config=PLOTLY_INTERACTIVE_CONFIG,
        )
    with col_guide:
        _render_weinstein_guide_panel()
