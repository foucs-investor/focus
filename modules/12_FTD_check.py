# modules/12_FTD_check.py
from datetime import datetime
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
    200일 SMA 및 주봉 30주 MA 계산에 충분한 과거 데이터를 포함해 조회합니다.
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
    """이동평균선(20 EMA, 50 SMA, 200 SMA) 계산 후 최근 2년 구간으로 슬라이싱"""
    if df.empty:
        return df
    last_dt = df.index.max()
    return df.loc[df.index >= (last_dt - pd.DateOffset(years=2))].copy()


def _detect_zone_bands(
    df: pd.DataFrame,
    window: int = 8,
    band_pct: float = 0.032,
) -> tuple[dict | None, dict | None]:
    """
    첨부 이미지의 '저항 지역' 및 '지지 지역' 개념을 반영해
    현재 종가 기준 상단 핵심 저항 지역(resistance_zone)과 하단 핵심 지지 지역(support_zone)을 산출합니다.
    """
    if df.empty or len(df) < window * 2 + 1:
        return None, None

    highs = df["High"].to_numpy(dtype=float)
    lows = df["Low"].to_numpy(dtype=float)
    closes = df["Close"].to_numpy(dtype=float)
    last_close = float(closes[-1])
    n = len(df)

    swing_highs: list[tuple[float, int]] = []
    swing_lows: list[tuple[float, int]] = []
    for i in range(window, n - window):
        if highs[i] >= highs[i - window : i + window + 1].max():
            swing_highs.append((float(highs[i]), i))
        if lows[i] <= lows[i - window : i + window + 1].min():
            swing_lows.append((float(lows[i]), i))

    swing_highs.append((float(df["High"].max()), n - 1))
    swing_lows.append((float(df["Low"].min()), n - 1))

    def _build_best_zone(candidates: list[tuple[float, int]], kind: str) -> dict | None:
        if not candidates:
            return None
        scored: list[dict] = []
        for anchor_p, anchor_idx in candidates:
            if anchor_p <= 0:
                continue
            z_low = anchor_p * (1.0 - band_pct * 0.5)
            z_high = anchor_p * (1.0 + band_pct * 0.5)
            touches = sum(1 for p, _ in candidates if z_low <= p <= z_high)
            in_closes = int(np.sum((closes >= z_low) & (closes <= z_high)))
            recency = anchor_idx / max(n, 1)

            if kind == "resistance":
                dist_penalty = abs(anchor_p - last_close) / max(last_close, 1.0)
                above_bonus = 3.0 if anchor_p >= last_close * 0.995 else 0.0
            else:
                dist_penalty = abs(last_close - anchor_p) / max(last_close, 1.0)
                above_bonus = 3.0 if anchor_p <= last_close * 1.005 else 0.0

            score = touches * 2.5 + in_closes * 0.3 + recency * 2.0 + above_bonus - dist_penalty * 4.0
            scored.append({
                "low": float(z_low),
                "high": float(z_high),
                "mid": float((z_low + z_high) * 0.5),
                "score": float(score),
            })

        if not scored:
            return None

        best = max(scored, key=lambda x: x["score"])
        for s in scored:
            if s["low"] <= best["high"] * 1.015 and s["high"] >= best["low"] * 0.985:
                best["low"] = min(best["low"], s["low"])
                best["high"] = max(best["high"], s["high"])
        best["mid"] = (best["low"] + best["high"]) * 0.5
        best["label"] = "저항 지역" if kind == "resistance" else "지지 지역"
        return best

    res_zone = _build_best_zone(swing_highs, "resistance")
    sup_zone = _build_best_zone(swing_lows, "support")

    if res_zone and sup_zone and res_zone["low"] <= sup_zone["high"]:
        mid_split = (res_zone["mid"] + sup_zone["mid"]) * 0.5
        if res_zone["mid"] >= sup_zone["mid"]:
            res_zone["low"] = max(res_zone["low"], mid_split * 1.005)
            sup_zone["high"] = min(sup_zone["high"], mid_split * 0.995)
            if res_zone["high"] < res_zone["low"]:
                res_zone["high"] = res_zone["low"] * (1.0 + band_pct * 0.5)
            if sup_zone["low"] > sup_zone["high"]:
                sup_zone["low"] = sup_zone["high"] * (1.0 - band_pct * 0.5)

    return res_zone, sup_zone


def _add_zone_bands_to_fig(
    fig: go.Figure,
    df: pd.DataFrame,
    res_zone: dict | None,
    sup_zone: dict | None,
) -> None:
    """차트에 '저항 지역'과 '지지 지역' 밴드 및 우측 가격 범위를 표기"""
    if df.empty:
        return

    y_min = float(df["Low"].min())
    y_max = float(df["High"].max())
    y_span = max(y_max - y_min, 1.0)
    min_gap = y_span * 0.055

    items: list[tuple[float, str, str, str, str]] = []
    if res_zone:
        fig.add_hrect(
            y0=res_zone["low"],
            y1=res_zone["high"],
            fillcolor="rgba(244, 63, 94, 0.14)",
            line=dict(color="#fb7185", width=1.2, dash="dash"),
            row=1,
            col=1,
        )
        fig.add_hline(y=res_zone["high"], line_dash="dot", line_width=1.0, line_color="#fb7185", opacity=0.75, row=1, col=1)
        fig.add_hline(y=res_zone["low"], line_dash="dot", line_width=1.0, line_color="#fb7185", opacity=0.75, row=1, col=1)
        items.append((
            res_zone["mid"],
            f"저항 지역 ({res_zone['low']:,.0f} ~ {res_zone['high']:,.0f}원)",
            "저항 지역",
            "#fb7185",
            "rgba(136, 19, 55, 0.92)",
        ))

    if sup_zone:
        fig.add_hrect(
            y0=sup_zone["low"],
            y1=sup_zone["high"],
            fillcolor="rgba(56, 189, 248, 0.14)",
            line=dict(color="#38bdf8", width=1.2, dash="dash"),
            row=1,
            col=1,
        )
        fig.add_hline(y=sup_zone["high"], line_dash="dot", line_width=1.0, line_color="#38bdf8", opacity=0.75, row=1, col=1)
        fig.add_hline(y=sup_zone["low"], line_dash="dot", line_width=1.0, line_color="#38bdf8", opacity=0.75, row=1, col=1)
        items.append((
            sup_zone["mid"],
            f"지지 지역 ({sup_zone['low']:,.0f} ~ {sup_zone['high']:,.0f}원)",
            "지지 지역",
            "#38bdf8",
            "rgba(12, 74, 110, 0.92)",
        ))

    if not items:
        return

    items.sort(key=lambda x: x[0])
    adjusted_y: list[float] = []
    for mid_p, _, _, _, _ in items:
        y_pos = mid_p
        if adjusted_y and (y_pos - adjusted_y[-1]) < min_gap:
            y_pos = adjusted_y[-1] + min_gap
        adjusted_y.append(y_pos)

    for (_, right_text, badge_short, border_hex, bg_rgba), y_pos in zip(items, adjusted_y):
        fig.add_annotation(
            x=1.004,
            xref="paper",
            y=y_pos,
            yref="y",
            text=f"<b>{right_text}</b>",
            showarrow=False,
            xanchor="left",
            yanchor="middle",
            font=dict(color="#f8fafc", size=10.5),
            bgcolor=bg_rgba,
            bordercolor=border_hex,
            borderwidth=1,
            borderpad=3,
        )
        fig.add_annotation(
            x=0.01,
            xref="x domain",
            y=y_pos,
            yref="y",
            text=f"<b>{badge_short}</b>",
            showarrow=False,
            xanchor="left",
            yanchor="middle",
            font=dict(color="#f8fafc", size=10.5),
            bgcolor=bg_rgba,
            bordercolor=border_hex,
            borderwidth=1,
            borderpad=2,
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
    일봉 OHLCV 기준 이동평균선(20일 EMA, 50일 SMA, 200일 SMA) 및
    Rally Attempt Day 1 / Follow-Through Day(FTD) / FTD 깨짐(실패) 탐지
    """
    out = df.copy()
    out["Prev_Close"] = out["Close"].shift(1)
    out["Pct_Change"] = out["Close"].pct_change() * 100.0
    out["Prev_Volume"] = out["Volume"].shift(1)
    out["Vol_MA20"] = out["Volume"].rolling(20, min_periods=5).mean()

    # 이동평균선: 20일 EMA, 50일 SMA, 200일 SMA
    out["EMA_20"] = out["Close"].ewm(span=20, adjust=False).mean()
    out["SMA_50"] = out["Close"].rolling(50, min_periods=10).mean()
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


def _prepare_weekly_dataframe(df_daily: pd.DataFrame) -> pd.DataFrame:
    """일봉 데이터를 주봉(W-FRI)으로 변환하고 30주 MA 및 추세 지표를 계산한 뒤 최근 2년 반환"""
    weekly = pd.DataFrame({
        "Open": df_daily["Open"].resample("W-FRI").first(),
        "High": df_daily["High"].resample("W-FRI").max(),
        "Low": df_daily["Low"].resample("W-FRI").min(),
        "Close": df_daily["Close"].resample("W-FRI").last(),
        "Volume": df_daily["Volume"].resample("W-FRI").sum(),
    }).dropna(subset=["Open", "High", "Low", "Close"])

    weekly["MA_30W"] = weekly["Close"].rolling(30, min_periods=5).mean()
    weekly["MA_30W_Slope_Pct"] = weekly["MA_30W"].pct_change(4) * 100.0
    weekly["Dist_MA30W_Pct"] = np.where(
        weekly["MA_30W"] > 0,
        (weekly["Close"] - weekly["MA_30W"]) / weekly["MA_30W"] * 100.0,
        0.0,
    )

    if not weekly.empty:
        cutoff_2y = weekly.index.max() - pd.DateOffset(years=2)
        weekly = weekly.loc[weekly.index >= cutoff_2y].copy()

    return weekly


def _build_ftd_chart(df: pd.DataFrame, company_name: str, code: str) -> go.Figure:
    """일봉(최근 2년) + 이평선(20 EMA, 50 SMA, 200 SMA) + Day1/FTD/FTD깨짐(X) + 지지/저항 지역"""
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

    res_zone, sup_zone = _detect_zone_bands(df, window=8, band_pct=0.030)
    _add_zone_bands_to_fig(fig, df, res_zone, sup_zone)

    fig.update_layout(
        title=dict(
            text=f"<b>{company_name} ({code}) - 일봉 FTD 및 지지·저항 지역(최근 2년 · 20 EMA / 50 SMA / 200 SMA)</b>",
            font=dict(size=18, color="#f8fafc"),
            x=0.02,
        ),
        dragmode="pan",
        paper_bgcolor="#0f172a",
        plot_bgcolor="#0f172a",
        height=650,
        xaxis_rangeslider_visible=False,
        margin=dict(l=45, r=230, t=55, b=30),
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


def _build_weekly_chart(weekly: pd.DataFrame, company_name: str, code: str) -> go.Figure:
    """
    첨부 스탠와인스타인 구조(고점저항구간, 역배열구간, 정배열구간, 지지구간, 30주 MA)를
    최근 2년 주봉 차트에 표기
    """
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
            name="주봉 (주가)",
            increasing_line_color="#ef4444",
            decreasing_line_color="#3b82f6",
        ),
        row=1,
        col=1,
    )

    fig.add_trace(
        go.Scatter(
            x=weekly.index,
            y=weekly["MA_30W"],
            mode="lines",
            name="30주선 (30주 MA)",
            line=dict(color="#facc15", width=2.3),
            hovertemplate="주봉 날짜: %{x|%Y-%m-%d}<br>30주선 (30주 MA): %{y:,.0f}원<extra></extra>",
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

    res_zone_w, sup_zone_w = _detect_zone_bands(weekly, window=4, band_pct=0.042)
    _add_zone_bands_to_fig(fig, weekly, res_zone_w, sup_zone_w)

    # 첨부 다이어그램 스타일 구조 라벨(고점저항구간 / 역배열구간 / 정배열구간 / 지지구간) 표기
    if not weekly.empty:
        n_w = len(weekly)
        half_idx = max(1, n_w // 2)
        first_half = weekly.iloc[:half_idx]
        second_half = weekly.iloc[half_idx:]

        if not first_half.empty:
            fh_top_dt = first_half["High"].idxmax()
            fh_top_val = float(first_half.loc[fh_top_dt, "High"])
            fig.add_annotation(
                x=fh_top_dt,
                y=fh_top_val * 1.03,
                xref="x",
                yref="y",
                text="<b>고점저항구간</b>",
                showarrow=True,
                arrowhead=2,
                arrowsize=1,
                arrowwidth=1.2,
                arrowcolor="#fb7185",
                font=dict(color="#fda4af", size=11),
                bgcolor="rgba(136, 19, 55, 0.85)",
                bordercolor="#fb7185",
                borderwidth=1,
            )

            # 하락/역배열 구간 대표 지점
            fh_sub = first_half.iloc[max(0, len(first_half) // 2) :]
            if not fh_sub.empty:
                down_dt = fh_sub["Close"].idxmin()
                down_val = float(fh_sub.loc[down_dt, "Close"])
                fig.add_annotation(
                    x=down_dt,
                    y=down_val * 0.96,
                    xref="x",
                    yref="y",
                    text="<b>역배열구간 (Cut your losses)</b>",
                    showarrow=False,
                    font=dict(color="#93c5fd", size=11),
                    bgcolor="rgba(30, 58, 138, 0.85)",
                    bordercolor="#60a5fa",
                    borderwidth=1,
                )

        if not second_half.empty:
            sh_low_dt = second_half["Low"].idxmin()
            sh_low_val = float(second_half.loc[sh_low_dt, "Low"])
            fig.add_annotation(
                x=sh_low_dt,
                y=sh_low_val * 0.96,
                xref="x",
                yref="y",
                text="<b>지지구간</b>",
                showarrow=True,
                arrowhead=2,
                arrowsize=1,
                arrowwidth=1.2,
                arrowcolor="#38bdf8",
                font=dict(color="#7dd3fc", size=11),
                bgcolor="rgba(12, 74, 110, 0.85)",
                bordercolor="#38bdf8",
                borderwidth=1,
            )

            sh_up_dt = second_half["High"].idxmax()
            sh_up_val = float(second_half.loc[sh_up_dt, "High"])
            fig.add_annotation(
                x=sh_up_dt,
                y=sh_up_val * 1.03,
                xref="x",
                yref="y",
                text="<b>정배열구간 (Let your winners run)</b>",
                showarrow=False,
                font=dict(color="#86efac", size=11),
                bgcolor="rgba(20, 83, 45, 0.85)",
                bordercolor="#4ade80",
                borderwidth=1,
            )

    fig.update_layout(
        title=dict(
            text=f"<b>{company_name} ({code}) - 주봉 차트 (최근 2년 · 30주선 · 고점저항/지지/정배열/역배열 구간)</b>",
            font=dict(size=18, color="#f8fafc"),
            x=0.02,
        ),
        dragmode="pan",
        paper_bgcolor="#0f172a",
        plot_bgcolor="#0f172a",
        height=580,
        xaxis_rangeslider_visible=False,
        margin=dict(l=45, r=230, t=55, b=30),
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


def _render_weinstein_price_analysis(
    weekly: pd.DataFrame,
    company_name: str,
    code: str,
) -> None:
    """주봉 차트 아래에 '스탠와인스타인 가격 분석' 섹션을 렌더링"""
    st.markdown("### 📊 스탠와인스타인 가격 분석")

    if weekly.empty or len(weekly) < 5:
        st.info("스탠와인스타인 주봉 가격 분석을 위한 데이터가 충분하지 않습니다.")
        return

    latest_w = weekly.iloc[-1]
    w_close = float(latest_w["Close"])
    ma30_val = float(latest_w["MA_30W"]) if pd.notna(latest_w["MA_30W"]) else np.nan
    slope_pct = float(latest_w["MA_30W_Slope_Pct"]) if pd.notna(latest_w["MA_30W_Slope_Pct"]) else 0.0
    dist_pct = float(latest_w["Dist_MA30W_Pct"]) if pd.notna(latest_w["Dist_MA30W_Pct"]) else 0.0

    res_zone_w, sup_zone_w = _detect_zone_bands(weekly, window=4, band_pct=0.042)

    # 현재 위치 및 와인스타인 구간 판별
    if pd.notna(ma30_val):
        if w_close >= ma30_val and slope_pct > 0.5:
            regime_title = "정배열구간 (Uptrend / Stage 2)"
            action_rule = "Let your winners run (상승 추세·풀백 지지 확인 시 추세 추종)"
            regime_tone = "success"
        elif w_close < ma30_val and slope_pct < -0.5:
            regime_title = "역배열구간 (Downtrend / Stage 4)"
            action_rule = "Cut your losses (30주 MA 하회·하락 기울기 구간 손실 제한 및 보수적 대응)"
            regime_tone = "error"
        elif res_zone_w and w_close >= res_zone_w["low"]:
            regime_title = "고점저항구간 (Resistance zone / Trading range)"
            action_rule = "저항 상단 돌파 안착 여부 및 지지선 이탈(Breakdown) 점검"
            regime_tone = "warning"
        else:
            regime_title = "지지구간·박스권 (Support area / Trading range)"
            action_rule = "지지구간 하단 방어 및 30주 MA 상향 돌파(Breakout)·풀백 확인"
            regime_tone = "info"
    else:
        regime_title = "데이터 산출 중"
        action_rule = "30주 MA 데이터 축적 필요"
        regime_tone = "info"

    w1, w2, w3, w4 = st.columns(4)
    w1.metric("주봉 종가", f"{w_close:,.0f}원")
    w2.metric("30주 MA", f"{ma30_val:,.0f}원" if pd.notna(ma30_val) else "-", f"이격 {dist_pct:+.2f}%")
    w3.metric("30주 MA 기울기(4주)", f"{slope_pct:+.2f}%", "상승 기울기" if slope_pct > 0 else "하락 기울기")
    w4.metric("현재 와인스타인 국면", regime_title.split(" ")[0])

    if regime_tone == "success":
        st.success(f"✅ **{regime_title}** — {action_rule}")
    elif regime_tone == "error":
        st.error(f"❌ **{regime_title}** — {action_rule}")
    elif regime_tone == "warning":
        st.warning(f"⚠️ **{regime_title}** — {action_rule}")
    else:
        st.info(f"ℹ️ **{regime_title}** — {action_rule}")

    res_range_str = (
        f"{res_zone_w['low']:,.0f}원 ~ {res_zone_w['high']:,.0f}원"
        if res_zone_w
        else "산출 대상 없음"
    )
    sup_range_str = (
        f"{sup_zone_w['low']:,.0f}원 ~ {sup_zone_w['high']:,.0f}원"
        if sup_zone_w
        else "산출 대상 없음"
    )

    recent_2y_high = float(weekly["High"].max())
    recent_2y_low = float(weekly["Low"].min())

    summary_rows = [
        {
            "분석 항목": "현재 추세 구간 (정배열구간 / 역배열구간)",
            "핵심 수치·범위": f"{regime_title} (30주 MA 이격 {dist_pct:+.2f}%, 4주 기울기 {slope_pct:+.2f}%)",
            "와인스타인 해석": action_rule,
        },
        {
            "분석 항목": "고점저항구간 (Resistance zone)",
            "핵심 수치·범위": res_range_str,
            "와인스타인 해석": "상단 저항 영역 돌파 시 Breakout, 저항 매물 소화 실패 시 Pullback/반락 주의",
        },
        {
            "분석 항목": "지지구간 (Support area)",
            "핵심 수치·범위": sup_range_str,
            "와인스타인 해석": "하단 지지 영역 방어 시 반등/바닥 다지기, 지지 하회 시 Breakdown 경계",
        },
        {
            "분석 항목": "최근 2년 주봉 가격 레인지",
            "핵심 수치·범위": f"최고가 {recent_2y_high:,.0f}원 / 최저가 {recent_2y_low:,.0f}원",
            "와인스타인 해석": "정배열에선 Let your winners run, 역배열에선 Cut your losses 원칙 적용",
        },
    ]
    st.dataframe(pd.DataFrame(summary_rows), use_container_width=True, hide_index=True)


def render():
    now = datetime.now(KST)
    run_timestamp = now.strftime("%Y-%m-%d %H:%M:%S (KST)")

    st.markdown("## 🎯 한국 상장기업 Follow-Through Day (FTD) 체크")
    st.caption(
        f"일봉·주봉 최근 2년 기준 | 일봉(20 EMA · 50 SMA · 200 SMA) · 주봉(30주선) | FTD(★) · FTD 깨짐(✕) · 지지/저항 지역 | 조회 시각: {run_timestamp}"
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

    with st.spinner(f"{company_name} ({code}) 일봉 데이터를 불러와 FTD 신호 및 지지·저항 지역을 계산하는 중입니다..."):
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
    st.markdown("### 📈 주봉 차트 (최근 2년 · 30주선)")
    weekly_df = _prepare_weekly_dataframe(df_ftd_full)
    st.plotly_chart(
        _build_weekly_chart(weekly_df, company_name, code),
        use_container_width=True,
        config=PLOTLY_INTERACTIVE_CONFIG,
    )

    st.markdown("---")
    _render_weinstein_price_analysis(weekly_df, company_name, code)
