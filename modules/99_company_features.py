# 14_company_features.py
from datetime import datetime, timedelta
import re
from zoneinfo import ZoneInfo

import matplotlib.dates as mdates
import matplotlib.font_manager as fm
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import requests
import streamlit as st
import yfinance as yf

MENU_NAME = "기업별 특징"
KST = ZoneInfo("Asia/Seoul")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Referer": "https://m.stock.naver.com/",
}

STAGE_TEXT_MAP: dict[int, str] = {
    1: "Stage 1 (축적)",
    2: "Stage 2 (상승)",
    3: "Stage 3 (분산)",
    4: "Stage 4 (하락)",
}

STAGE_VISUAL_STYLE: dict[int, dict[str, str]] = {
    1: {"color": "#10b981", "short": "S1"},
    2: {"color": "#22c55e", "short": "S2"},
    3: {"color": "#f59e0b", "short": "S3"},
    4: {"color": "#ef4444", "short": "S4"},
    0: {"color": "#94a3b8", "short": "N/A"},
}

FALLBACK_KR_STOCKS: list[dict[str, str]] = [
    {"Code": "005930", "Name": "삼성전자", "Market": "KOSPI"},
    {"Code": "000660", "Name": "SK하이닉스", "Market": "KOSPI"},
    {"Code": "064850", "Name": "에프앤가이드", "Market": "KOSDAQ"},
    {"Code": "282330", "Name": "BGF리테일", "Market": "KOSPI"},
    {"Code": "060310", "Name": "3S", "Market": "KOSDAQ"},
    {"Code": "042700", "Name": "한미반도체", "Market": "KOSPI"},
    {"Code": "007660", "Name": "이수페타시스", "Market": "KOSPI"},
    {"Code": "196170", "Name": "알테오젠", "Market": "KOSDAQ"},
    {"Code": "277810", "Name": "레인보우로보틱스", "Market": "KOSDAQ"},
]


def _configure_matplotlib_korean_font() -> None:
    """Matplotlib 한글 폰트 설정"""
    kr_keywords = (
        "nanumgothic",
        "malgun gothic",
        "nanum",
        "malgun",
        "applegothic",
        "applesdgothic",
        "noto sans cjk",
    )
    for f in fm.fontManager.ttflist:
        low_name = (f.name or "").lower()
        low_path = (f.fname or "").lower()
        if any(k in low_name or k in low_path for k in kr_keywords):
            plt.rc("font", family=f.name)
            plt.rcParams["axes.unicode_minus"] = False
            return

    plt.rc("font", family="DejaVu Sans")
    plt.rcParams["axes.unicode_minus"] = False


@st.cache_data(ttl=86400, show_spinner=False)
def _load_krx_listing() -> pd.DataFrame:
    """KRX 전체 상장종목 마스터 로드"""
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
    """시장 구분 문자열 정규화"""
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
    """네이버 자동완성 API로 기업명/종목코드 검색"""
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

        q_compact = q.replace(" ", "").lower()
        compact_match = listing_df[
            listing_df["Name"].astype(str).str.replace(" ", "", regex=False).str.lower() == q_compact
        ]
        if not compact_match.empty:
            row = compact_match.iloc[0]
            return str(row["Code"]), str(row["Name"]), _normalize_market_label(str(row["Market"]))

        if q.isdigit() and len(q) <= 6:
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
    """쉼표(,), 줄바꿈(\n), 세미콜론(;)으로 구분된 여러 기업 입력 파싱"""
    if not raw_text:
        return []
    tokens = re.split(r"[,;\n\r]+", raw_text)
    cleaned: list[str] = []
    for tok in tokens:
        t = tok.strip()
        if t and t not in cleaned:
            cleaned.append(t)
    return cleaned


def _classify_daily_stage_sequence(close_series: pd.Series, ma200_series: pd.Series) -> pd.Series:
    """
    스탠 와인스타인 4단계 순환 논리에 따른 일봉(200일선) 시계열 단계 판별:
    - 명확한 상승 추세(종가 >= 200일선 & 20거래일[4주] 이평선 기울기 > +0.15%) -> Stage 2 (상승)
    - 명확한 하락 추세(종가 < 200일선 & 20거래일[4주] 이평선 기울기 < -0.15%) -> Stage 4 (하락)
    - 200일선이 평평해지거나 주가·이평선이 교차하는 횡보 구간:
      * 직전 추세가 Stage 2(상승)였으면 -> Stage 3 (분산)
      * 직전 추세가 Stage 4(하락)였으면 -> Stage 1 (축적)
    """
    closes = pd.to_numeric(close_series, errors="coerce").to_numpy(dtype=float)
    mas = pd.to_numeric(ma200_series, errors="coerce").to_numpy(dtype=float)
    stages: list[int] = []
    prev_trend: int | None = None  # 2 또는 4

    for i in range(len(closes)):
        c_val = closes[i]
        m_val = mas[i]
        prev_idx = max(0, i - 20)
        prev_m = mas[prev_idx]

        if not (np.isfinite(c_val) and np.isfinite(m_val) and np.isfinite(prev_m)) or m_val <= 0:
            stages.append(0)
            continue

        ma_slope_pct = ((m_val - prev_m) / prev_m * 100.0) if prev_m > 0 else 0.0

        if c_val >= m_val and ma_slope_pct > 0.15:
            stage = 2
            prev_trend = 2
        elif c_val < m_val and ma_slope_pct < -0.15:
            stage = 4
            prev_trend = 4
        else:
            if prev_trend == 2:
                stage = 3
            elif prev_trend == 4:
                stage = 1
            else:
                stage = 3 if c_val >= m_val else 1

        stages.append(stage)

    return pd.Series(stages, index=close_series.index, dtype=int)


def get_current_stage(df: pd.DataFrame) -> int:
    """200일선 추세 및 직전 추세 순환 기준 현재 Stage 반환 (1: 축적, 2: 상승, 3: 분산, 4: 하락)"""
    if df.empty or "Close" not in df.columns or "200MA" not in df.columns:
        return 0
    try:
        if "Stage" in df.columns:
            valid_stages = pd.to_numeric(df["Stage"], errors="coerce").dropna()
            if not valid_stages.empty:
                return int(valid_stages.iloc[-1])

        stage_seq = _classify_daily_stage_sequence(df["Close"], df["200MA"])
        return int(stage_seq.iloc[-1]) if not stage_seq.empty else 0
    except Exception:
        return 0


def _build_stage_blocks(index: pd.DatetimeIndex, stages: list[int]) -> list[dict]:
    """연속된 동일 Stage 구간(블록) 목록 생성"""
    blocks: list[dict] = []
    if len(index) == 0 or not stages:
        return blocks

    start_idx = 0
    cur_stage = stages[0]
    for i in range(1, len(stages)):
        if stages[i] != cur_stage:
            blocks.append({
                "stage": cur_stage,
                "start_idx": start_idx,
                "end_idx": i - 1,
                "start_date": index[start_idx],
                "end_date": index[i - 1],
            })
            start_idx = i
            cur_stage = stages[i]

    blocks.append({
        "stage": cur_stage,
        "start_idx": start_idx,
        "end_idx": len(stages) - 1,
        "start_date": index[start_idx],
        "end_date": index[len(stages) - 1],
    })
    return blocks


def _compute_disparity_stats(disp_series: pd.Series) -> dict[str, float]:
    """
    이격도 의사결정 통계 계산:
    - curr_disp: 현재 이격도(%)
    - mean_disp: 평균 이격도(%)
    - prev_high: 이전 고점(현재 봉 직전까지의 최고 이격도, %)
    - prev_low: 이전 저점(현재 봉 직전까지의 최저 이격도, %)
    - gap_from_high_pt: 이전 고점과의 차이(현재 - 이전고점, %p)
    - gap_from_low_pt: 이전 저점과의 차이(현재 - 이전저점, %p)
    - high_proximity_pct: 고점~저점 범위 대비 현재 위치(0%=저점, 100%=고점)
    """
    s = pd.to_numeric(disp_series, errors="coerce").dropna()
    if s.empty:
        return {
            "curr_disp": np.nan,
            "mean_disp": np.nan,
            "prev_high": np.nan,
            "prev_low": np.nan,
            "gap_from_high_pt": np.nan,
            "gap_from_low_pt": np.nan,
            "high_proximity_pct": np.nan,
        }

    curr_disp = float(s.iloc[-1])
    mean_disp = float(s.mean())
    prior = s.iloc[:-1] if len(s) > 1 else s
    prev_high = float(prior.max())
    prev_low = float(prior.min())

    gap_from_high_pt = curr_disp - prev_high
    gap_from_low_pt = curr_disp - prev_low
    span = prev_high - prev_low
    high_proximity_pct = ((curr_disp - prev_low) / span * 100.0) if span > 1e-6 else 50.0

    return {
        "curr_disp": curr_disp,
        "mean_disp": mean_disp,
        "prev_high": prev_high,
        "prev_low": prev_low,
        "gap_from_high_pt": gap_from_high_pt,
        "gap_from_low_pt": gap_from_low_pt,
        "high_proximity_pct": high_proximity_pct,
    }


@st.cache_data(ttl=1800, show_spinner=False)
def _fetch_company_feature_df(code: str, market: str) -> pd.DataFrame:
    """개별 기업 일봉 OHLCV 및 기술지표(200MA, Stage, MA30, Disparity, Vol_1M_Avg) 조회"""
    end_date = datetime.now(KST).replace(tzinfo=None)
    start_date = end_date - timedelta(days=365 * 3 + 250)
    chart_start = end_date - timedelta(days=int(365 * 2.5))

    suffixes = [".KQ", ".KS"] if _is_kosdaq_market(market) else [".KS", ".KQ"]
    df = pd.DataFrame()

    for sfx in suffixes:
        temp = yf.download(
            f"{code}{sfx}",
            start=start_date,
            end=end_date + timedelta(days=1),
            progress=False,
            auto_adjust=True,
        )
        if isinstance(temp, pd.DataFrame) and not temp.empty and len(temp) >= 100:
            df = temp.copy()
            break

    if df.empty or len(df) < 100:
        return pd.DataFrame()

    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)

    required_cols = [c for c in ["Open", "High", "Low", "Close", "Volume"] if c in df.columns]
    if "Close" not in required_cols:
        return pd.DataFrame()

    df = df[required_cols].copy()
    df.index = pd.to_datetime(df.index)
    df = df.loc[~df.index.duplicated(keep="last")].sort_index()

    for col in df.columns:
        df[col] = pd.to_numeric(df[col], errors="coerce")

    df["200MA"] = df["Close"].rolling(200).mean()
    # 전체 히스토리에서 먼저 순환 단계를 판별해 차트 시작 시점의 직전 추세(Stage 2 / Stage 4) 연속성 보장
    df["Stage"] = _classify_daily_stage_sequence(df["Close"], df["200MA"])
    df["MA30"] = df["Close"].rolling(30).mean()
    df["Disparity"] = (df["Close"] / df["MA30"].replace(0.0, np.nan)) * 100.0

    if "Volume" in df.columns:
        df["Vol_1M_Avg"] = df["Volume"].shift(1).rolling(window=20, min_periods=10).mean()
    else:
        df["Volume"] = 0.0
        df["Vol_1M_Avg"] = np.nan

    df_chart = df.loc[df.index >= chart_start].copy()
    df_chart = df_chart.dropna(subset=["Close", "200MA", "MA30"])
    if len(df_chart) < 30:
        return pd.DataFrame()

    return df_chart


def _build_feature_figure(
    name: str,
    code: str,
    market: str,
    current_stage: str,
    df_chart: pd.DataFrame,
    disp_stats: dict[str, float],
) -> plt.Figure:
    """
    좌측: [상단] 종가 & 200일선 (Stage 1~4 구간 음영·라벨) / [하단] 거래량(20일 평균 2배 이상 강조) + 날짜
    우측: [상단] 주가 & 30일선 / [하단] 이격도 차트 -> 투명 범례(103% 상향 조정) -> 날짜 순 배치
    """
    _configure_matplotlib_korean_font()

    fig = plt.figure(figsize=(20, 9.4))
    gs = fig.add_gridspec(1, 2, width_ratios=[1.10, 1.04], wspace=0.14)

    # --- 좌측 2단 분리: 가격/200일선 + 거래량 ---
    left_gs = gs[0].subgridspec(2, 1, height_ratios=[3.2, 1.2], hspace=0.14)
    ax_price = fig.add_subplot(left_gs[0])

    # Stage 1~4 배경 구간 음영 및 상단 라벨
    if "Stage" in df_chart.columns:
        stage_list = pd.to_numeric(df_chart["Stage"], errors="coerce").fillna(0).astype(int).tolist()
        blocks = _build_stage_blocks(df_chart.index, stage_list)
        for blk in blocks:
            st_num = blk["stage"]
            style = STAGE_VISUAL_STYLE.get(st_num, STAGE_VISUAL_STYLE[0])
            x0 = blk["start_date"]
            x1 = blk["end_date"]
            span_days = blk["end_idx"] - blk["start_idx"] + 1
            ax_price.axvspan(x0, x1, color=style["color"], alpha=0.09, lw=0)
            if span_days >= 15 and st_num in (1, 2, 3, 4):
                mid_dt = x0 + (x1 - x0) / 2
                ax_price.annotate(
                    style["short"],
                    xy=(mid_dt, 0.985),
                    xycoords=("data", "axes fraction"),
                    ha="center",
                    va="top",
                    fontsize=9,
                    fontweight="bold",
                    color=style["color"],
                )

    ax_price.plot(df_chart.index, df_chart["Close"], label="종가", color="#1f4e9c", linewidth=2.3)
    ax_price.plot(df_chart.index, df_chart["200MA"], label="200일선", color="#f97316", linestyle="--", linewidth=2.1)
    ax_price.set_title(
        f"{name} ({code}) | {market} | {current_stage}",
        fontsize=14,
        fontweight="bold",
        pad=14,
    )
    ax_price.set_ylabel("주가 (원)", fontsize=11)
    ax_price.grid(True, linestyle=":", alpha=0.5)
    ax_price.legend(loc="upper left", fontsize=10.5)
    ax_price.tick_params(axis="x", labelbottom=False)
    ax_price.margins(x=0.02, y=0.15)

    ax_vol = fig.add_subplot(left_gs[1], sharex=ax_price)
    vol_colors = [
        "#ef4444" if (pd.notna(v) and pd.notna(a) and a > 0 and v >= a * 2.0) else "#64748b"
        for v, a in zip(df_chart["Volume"], df_chart["Vol_1M_Avg"])
    ]
    ax_vol.bar(df_chart.index, df_chart["Volume"], color=vol_colors, alpha=0.85, width=1.2)
    ax_vol.set_ylabel("거래량", fontsize=11)
    ax_vol.grid(True, linestyle=":", alpha=0.4)
    ax_vol.xaxis.tick_bottom()
    ax_vol.xaxis.set_major_locator(mdates.MonthLocator(interval=3))
    ax_vol.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m"))
    ax_vol.tick_params(axis="x", labelbottom=True, rotation=22, labelsize=9.5, pad=6)

    # --- 우측 2단 분리: 주가/30일선 + [이격도 차트 -> 투명 범례 -> 날짜] ---
    right_gs = gs[1].subgridspec(2, 1, height_ratios=[2.85, 1.45], hspace=0.16)
    ax_disp_price = fig.add_subplot(right_gs[0])

    last_close = float(df_chart["Close"].iloc[-1])
    last_ma30 = float(df_chart["MA30"].iloc[-1])
    last_date_str = df_chart.index[-1].strftime("%Y-%m-%d")

    ax_disp_price.plot(df_chart.index, df_chart["Close"], color="black", linewidth=2.1, label=f"주가 ({last_close:,.0f})")
    ax_disp_price.plot(
        df_chart.index,
        df_chart["MA30"],
        color="tab:orange",
        linestyle="--",
        linewidth=1.7,
        label=f"30일선 ({last_ma30:,.0f})",
    )
    ax_disp_price.set_ylabel("주가 (원)", fontsize=11)
    ax_disp_price.grid(True, linestyle=":", alpha=0.5)
    ax_disp_price.legend(loc="upper left", fontsize=10.5)
    ax_disp_price.tick_params(axis="x", labelbottom=False)
    ax_disp_price.margins(x=0.02, y=0.12)
    ax_disp_price.set_title(
        f"30일 이격도 분석 ({last_date_str})",
        fontsize=13.5,
        fontweight="bold",
        pad=14,
    )

    # 우측 하단: 이격도 차트 본체
    ax_disp = fig.add_subplot(right_gs[1], sharex=ax_disp_price)
    disp_series = pd.to_numeric(df_chart["Disparity"], errors="coerce").dropna()

    curr_disp = disp_stats["curr_disp"]
    mean_disp = disp_stats["mean_disp"]
    prev_high = disp_stats["prev_high"]
    prev_low = disp_stats["prev_low"]
    gap_high = disp_stats["gap_from_high_pt"]
    gap_low = disp_stats["gap_from_low_pt"]
    prox_pct = disp_stats["high_proximity_pct"]

    dis_offset = disp_series - 100.0
    bar_colors = ["#f97316" if v >= 0 else "#3b82f6" for v in dis_offset]

    ax_disp.bar(disp_series.index, dis_offset, bottom=100.0, color=bar_colors, alpha=0.25, width=1.2)

    line_curr, = ax_disp.plot(
        disp_series.index,
        disp_series.values,
        color="darkgoldenrod",
        linewidth=2.0,
    )
    line_base = ax_disp.axhline(100.0, color="#ef4444", linestyle="-", alpha=0.75, linewidth=1.2)
    line_mean = ax_disp.axhline(mean_disp, color="#0ea5e9", linestyle="--", linewidth=1.5, alpha=0.95) if pd.notna(mean_disp) else None
    line_high = ax_disp.axhline(prev_high, color="#ef4444", linestyle=":", linewidth=1.4, alpha=0.9) if pd.notna(prev_high) else None
    line_low = ax_disp.axhline(prev_low, color="#16a34a", linestyle=":", linewidth=1.4, alpha=0.9) if pd.notna(prev_low) else None

    legend_handles = []
    legend_labels = []

    pair_1_h = [line_curr]
    pair_1_l = [f"현재 이격도: {curr_disp:.1f}% (고점위치 {prox_pct:.0f}%)"]
    if line_high is not None and pd.notna(gap_high):
        pair_1_h.append(line_high)
        pair_1_l.append(f"이전 고점: {prev_high:.1f}% (차이 {gap_high:+.1f}%p · 매도주의)")

    pair_2_h = [line_base]
    pair_2_l = ["기준선 (100%)"]
    if line_low is not None and pd.notna(gap_low):
        pair_2_h.append(line_low)
        pair_2_l.append(f"이전 저점: {prev_low:.1f}% (차이 {gap_low:+.1f}%p · 매수관심)")

    for h, l in zip(pair_1_h, pair_1_l):
        legend_handles.append(h)
        legend_labels.append(l)
    for h, l in zip(pair_2_h, pair_2_l):
        legend_handles.append(h)
        legend_labels.append(l)
    if line_mean is not None and pd.notna(mean_disp):
        legend_handles.append(line_mean)
        legend_labels.append(f"평균 이격도: {mean_disp:.1f}%")

    if not disp_series.empty:
        d_min = float(disp_series.min())
        d_max = float(disp_series.max())
        d_span = max(d_max - d_min, 10.0)
        ax_disp.set_ylim(d_min - d_span * 0.14, d_max + d_span * 0.12)

    ax_disp.set_ylabel("이격도 (%)", color="darkgoldenrod", fontsize=11)
    ax_disp.grid(True, linestyle=":", alpha=0.35)
    ax_disp.tick_params(axis="y", labelsize=9, colors="darkgoldenrod")

    # 현재(-0.15) 대비 약 103% 위로 이동 -> bbox_to_anchor y=0.025
    ax_disp.legend(
        handles=legend_handles,
        labels=legend_labels,
        loc="upper center",
        bbox_to_anchor=(0.5, 0.025),
        ncol=2,
        fontsize=9.0,
        frameon=True,
        facecolor="none",
        edgecolor="none",
    )
    ax_disp.xaxis.tick_bottom()
    ax_disp.xaxis.set_major_locator(mdates.MonthLocator(interval=3))
    ax_disp.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m"))
    ax_disp.tick_params(axis="x", labelbottom=True, rotation=22, labelsize=9.5, pad=56)

    fig.suptitle(f"{name} ({code}) 기업 특징 및 이격도 분석", fontsize=16, fontweight="bold", y=0.985)
    fig.subplots_adjust(left=0.05, right=0.97, top=0.91, bottom=0.20)
    return fig


def render():
    now = datetime.now(KST)
    run_timestamp = now.strftime("%Y-%m-%d %H:%M:%S (KST)")

    col_head, col_refresh = st.columns([8, 2])
    with col_head:
        st.markdown("## 📊 기업별 특징 및 30일 이격도 분석")
        st.caption(
            f"여러 기업명 또는 6자리 종목코드 동시 입력 가능 (쉼표·줄바꿈 구분) | 200일선 Stage · 거래량 급증 · 30일 이격도 고점/저점/평균 | 조회 시각: {run_timestamp}"
        )
    with col_refresh:
        if st.button("🔄 데이터 새로고침", use_container_width=True, key="refresh_company_features"):
            st.cache_data.clear()
            st.rerun()

    listing_df = _load_krx_listing()

    raw_companies = st.text_area(
        "분석할 기업명 또는 6자리 종목코드 (쉼표(,) 또는 줄바꿈으로 여러 기업 입력)",
        value="삼성전자, SK하이닉스, 에프앤가이드, BGF리테일",
        height=84,
        placeholder="예: 삼성전자, SK하이닉스, 에프앤가이드, BGF리테일",
        key="company_features_multi_input",
    )

    queries = _parse_company_queries(raw_companies)
    if not queries:
        st.info("분석할 기업명 또는 종목코드를 입력해 주세요. (쉼표나 줄바꿈으로 여러 기업 입력 가능)")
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
        st.warning(f"다음 입력값에 해당하는 기업을 찾지 못했습니다: {', '.join(not_found)}")

    if not resolved_list:
        return

    rows_summary: list[dict] = []
    chart_payloads: list[tuple[str, str, str, str, pd.DataFrame, dict[str, float]]] = []
    failed_fetch: list[str] = []

    with st.spinner(f"총 {len(resolved_list)}개 기업의 주가·이동평균·이격도 데이터를 계산하는 중입니다..."):
        for code, name, market in resolved_list:
            df_chart = _fetch_company_feature_df(code, market)
            if df_chart.empty:
                failed_fetch.append(f"{name}({code})")
                continue

            stage_num = get_current_stage(df_chart)
            current_stage = STAGE_TEXT_MAP.get(stage_num, "판단불가")
            disp_stats = _compute_disparity_stats(df_chart["Disparity"])

            last_close = float(df_chart["Close"].iloc[-1])
            last_vol = float(df_chart["Volume"].iloc[-1])
            last_vol_avg = float(df_chart["Vol_1M_Avg"].iloc[-1]) if pd.notna(df_chart["Vol_1M_Avg"].iloc[-1]) else np.nan
            vol_ratio = (last_vol / last_vol_avg) if (pd.notna(last_vol_avg) and last_vol_avg > 0) else np.nan

            rows_summary.append({
                "기업명": name,
                "종목코드": code,
                "시장": market,
                "Stage": current_stage,
                "현재가(원)": f"{last_close:,.0f}",
                "30일 이격도(%)": f"{disp_stats['curr_disp']:.1f}%" if pd.notna(disp_stats["curr_disp"]) else "-",
                "평균 이격도(%)": f"{disp_stats['mean_disp']:.1f}%" if pd.notna(disp_stats["mean_disp"]) else "-",
                "이전 고점(차이)": (
                    f"{disp_stats['prev_high']:.1f}% ({disp_stats['gap_from_high_pt']:+.1f}%p)"
                    if pd.notna(disp_stats["prev_high"])
                    else "-"
                ),
                "이전 저점(차이)": (
                    f"{disp_stats['prev_low']:.1f}% ({disp_stats['gap_from_low_pt']:+.1f}%p)"
                    if pd.notna(disp_stats["prev_low"])
                    else "-"
                ),
                "고점 위치(%)": (
                    f"{disp_stats['high_proximity_pct']:.0f}%"
                    if pd.notna(disp_stats["high_proximity_pct"])
                    else "-"
                ),
                "거래량 배수": f"{vol_ratio:.2f}x" if pd.notna(vol_ratio) else "-",
            })
            chart_payloads.append((name, code, market, current_stage, df_chart, disp_stats))

    if failed_fetch:
        st.warning(f"주가 데이터가 부족하거나 조회되지 않은 종목: {', '.join(failed_fetch)}")

    if not chart_payloads:
        st.error("차트를 표시할 수 있는 유효한 기업 데이터가 없습니다.")
        return

    st.markdown(f"### 📋 기업별 특징 및 이격도 위치 요약 (총 {len(chart_payloads)}개 기업)")
    st.dataframe(pd.DataFrame(rows_summary), use_container_width=True, hide_index=True)
    st.markdown("---")

    for name, code, market, current_stage, df_chart, disp_stats in chart_payloads:
        fig = _build_feature_figure(name, code, market, current_stage, df_chart, disp_stats)
        st.pyplot(fig, use_container_width=True)
        plt.close(fig)
