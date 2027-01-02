# modules/pbr_per_check.py
from __future__ import annotations

from datetime import datetime, timedelta
import io
import platform
import re
from zoneinfo import ZoneInfo

import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import pandas as pd
import streamlit as st

try:
    from pykrx import stock as _pykrx_stock
except Exception:
    _pykrx_stock = None

try:
    from rapidfuzz import fuzz as _rf_fuzz, process as _rf_process
except Exception:
    _rf_fuzz = None
    _rf_process = None

try:
    from fuzzywuzzy import fuzz as _fw_fuzz, process as _fw_process
except Exception:
    _fw_fuzz = None
    _fw_process = None

MENU_NAME = "PBR_PER확인"
KST = ZoneInfo("Asia/Seoul")

import matplotlib.font_manager as fm


def _configure_korean_font() -> str:
    """시스템에 설치된 한글 폰트를 찾아 Matplotlib에 등록·적용합니다."""
    candidate_paths = [
        "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
        "/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
        "C:/Windows/Fonts/malgun.ttf",
        "C:/Windows/Fonts/NanumGothic.ttf",
        "/System/Library/Fonts/AppleSDGothicNeo.ttc",
    ]
    for p in candidate_paths:
        try:
            import os
            if os.path.exists(p):
                fm.fontManager.addfont(p)
                prop = fm.FontProperties(fname=p)
                name = prop.get_name()
                plt.rcParams["font.family"] = name
                plt.rcParams["font.sans-serif"] = [name, "DejaVu Sans"]
                plt.rcParams["axes.unicode_minus"] = False
                return name
        except Exception:
            continue

    installed = {f.name: f.fname for f in fm.fontManager.ttflist}
    for kw in ("NanumGothic", "Malgun Gothic", "AppleGothic", "Noto Sans CJK", "Noto Sans KR", "UnDotum", "Batang"):
        for fname, fpath in installed.items():
            if kw.lower() in fname.lower():
                try:
                    fm.fontManager.addfont(fpath)
                except Exception:
                    pass
                plt.rcParams["font.family"] = fname
                plt.rcParams["font.sans-serif"] = [fname, "DejaVu Sans"]
                plt.rcParams["axes.unicode_minus"] = False
                return fname

    plt.rcParams["axes.unicode_minus"] = False
    return "DejaVu Sans"


_ACTIVE_KR_FONT = _configure_korean_font()


PERIOD_OPTIONS_YEARS: dict[str, int] = {
    "6개월": 0,
    "1년": 1,
    "2년": 2,
    "3년": 3,
    "5년": 5,
    "10년": 10,
}


def _period_to_days(period_label: str, custom_years: float | None = None) -> int:
    if custom_years is not None and custom_years > 0:
        return max(30, int(round(custom_years * 365)))
    if period_label == "6개월":
        return 183
    years = PERIOD_OPTIONS_YEARS.get(period_label, 1)
    return max(30, int(years * 365))


@st.cache_data(ttl=3600, show_spinner=False)
def _load_ticker_map() -> dict[str, str]:
    """KRX 종목명 -> 티커 매핑을 로드합니다. pykrx 실패 시 빈 딕셔너리 반환."""
    if _pykrx_stock is None:
        return {}
    mapping: dict[str, str] = {}
    try:
        tickers = _pykrx_stock.get_market_ticker_list(market="ALL")
        for t in tickers:
            name = str(_pykrx_stock.get_market_ticker_name(t) or "").strip()
            if name:
                mapping[name] = str(t).strip()
    except Exception:
        pass
    return mapping


def resolve_ticker(query: str, ticker_map: dict[str, str]) -> tuple[str, str, str]:
    """기업명 또는 6자리 티커를 (ticker, full_name, match_type)으로 변환합니다."""
    q = (query or "").strip()
    if not q:
        raise ValueError("종목명 또는 티커를 입력해 주세요.")

    if re.fullmatch(r"[0-9A-Za-z]{6}", q):
        t = q.upper()
        rev = {v: k for k, v in ticker_map.items()}
        name = rev.get(t, t)
        return t, name, "티커 직접입력"

    if q in ticker_map:
        return ticker_map[q], q, "정확 일치"

    q_lower = q.lower()
    partial = [(name, t) for name, t in ticker_map.items() if q_lower in name.lower()]
    if len(partial) == 1:
        name, t = partial[0]
        return t, name, "부분 일치"

    if partial:
        partial.sort(key=lambda x: len(x[0]))
        name, t = partial[0]
        return t, name, "부분 일치(최단)"

    names = list(ticker_map.keys())
    if names:
        if _rf_process is not None and _rf_fuzz is not None:
            res = _rf_process.extract(q, names, scorer=_rf_fuzz.token_sort_ratio, limit=1)
            if res and res[0][1] >= 50:
                best_name = res[0][0]
                return ticker_map[best_name], best_name, f"유사도 {res[0][1]:.0f}%"
        elif _fw_process is not None and _fw_fuzz is not None:
            res = _fw_process.extract(q, names, scorer=_fw_fuzz.token_sort_ratio, limit=1)
            if res and res[0][1] >= 50:
                best_name = res[0][0]
                return ticker_map[best_name], best_name, f"유사도 {res[0][1]:.0f}%"

    raise ValueError(f"'{q}'에 해당하는 종목을 찾을 수 없습니다.")


@st.cache_data(ttl=1800, show_spinner=False)
def fetch_fundamental_data(ticker: str, start_str: str, end_str: str) -> pd.DataFrame | None:
    """pykrx 기반으로 OHLCV, PER, PBR, ROE 데이터를 수집합니다."""
    if _pykrx_stock is None:
        return None
    try:
        df = _pykrx_stock.get_market_ohlcv_by_date(start_str, end_str, ticker)
    except Exception:
        df = pd.DataFrame()

    try:
        fund = _pykrx_stock.get_market_fundamental_by_date(
            start_str.replace("-", ""), end_str.replace("-", ""), ticker, freq="d"
        )
    except Exception:
        fund = pd.DataFrame()

    if (df is None or df.empty) and (fund is None or fund.empty):
        return None

    if df is None or df.empty:
        df = pd.DataFrame(index=pd.to_datetime(fund.index, format="%Y%m%d", errors="coerce"))
        df = df[df.index.notna()]
    else:
        df = df.copy()
        df.index = pd.to_datetime(df.index)

    if fund is not None and not fund.empty and {"PER", "PBR"}.issubset(fund.columns):
        f_df = fund[["PER", "PBR"]].copy()
        f_df.index = pd.to_datetime(f_df.index, format="%Y%m%d", errors="coerce")
        f_df = f_df[f_df.index.notna()].sort_index()
        f_df = f_df.reindex(df.index, method="ffill")
        df["PER"] = pd.to_numeric(f_df["PER"], errors="coerce")
        df["PBR"] = pd.to_numeric(f_df["PBR"], errors="coerce")
    else:
        df["PER"] = pd.NA
        df["PBR"] = pd.NA

    df["ROE"] = pd.NA
    mask = (df["PER"] > 0) & df["PBR"].notna()
    df.loc[mask, "ROE"] = (df.loc[mask, "PBR"] / df.loc[mask, "PER"]) * 100.0
    df["Year"] = df.index.year
    return df


def build_metrics_chart(df: pd.DataFrame, ticker: str, company_name: str, period_label: str) -> io.BytesIO:
    """원본 PBR_PER.PY 스타일을 유지한 PBR/PER/ROE 차트 PNG 버퍼를 생성합니다."""
    _configure_korean_font()
    kr_prop = fm.FontProperties(family=plt.rcParams.get("font.family", "DejaVu Sans"))
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(14.56, 5.6), sharex=True)

    legend_pbr = "PBR\n"
    legend_per = "PER\n"
    last_pbr = last_per = None

    if "PBR" in df.columns and df["PBR"].notna().any():
        pbr_s = df["PBR"].dropna()
        ax1.plot(df.index, df["PBR"], color="#2ca02c", linewidth=2.6, label="PBR")
        last_pbr = float(pbr_s.iloc[-1])
        max_pbr = float(pbr_s.max())
        min_pbr = float(pbr_s.min())
        mean_pbr = float(pbr_s.mean())
        denom = last_pbr - min_pbr
        profit = (max_pbr - last_pbr) / denom if denom != 0 else float("inf")
        profit_txt = f"{profit:6.2f}" if profit != float("inf") else "   inf"
        legend_pbr += f"최고PBR  {max_pbr:6.2f}\n평균PBR  {mean_pbr:6.2f}\n최저PBR  {min_pbr:6.2f}\nPBR손익비 {profit_txt}"
        ax1.axhline(last_pbr, color="blue", linestyle=":", alpha=0.8)
        ax1.scatter(pbr_s.index[-1], last_pbr, color="blue", s=110, zorder=5, edgecolor="black", linewidth=1.4)

        if "ROE" in df.columns and df["ROE"].notna().any():
            ax1_roe = ax1.twinx()
            ax1_roe.plot(df.index, df["ROE"], color="#9467bd", linewidth=2.2, alpha=0.85, label="ROE")
            ax1_roe.set_ylabel("ROE (%)", color="#9467bd", fontsize=9.5)

    if "PER" in df.columns and df["PER"].notna().any():
        per_s = df["PER"].dropna()
        ax2.plot(df.index, df["PER"], color="#d62728", linewidth=2.6, label="PER")
        last_per = float(per_s.iloc[-1])
        max_per = float(per_s.max())
        min_per = float(per_s.min())
        mean_per = float(per_s.mean())
        denom = last_per - min_per
        profit = (max_per - last_per) / denom if denom != 0 else float("inf")
        profit_txt = f"{profit:6.2f}" if profit != float("inf") else "   inf"
        legend_per += f"최고PER  {max_per:6.2f}\n평균PER  {mean_per:6.2f}\n최저PER  {min_per:6.2f}\nPER손익비 {profit_txt}"
        ax2.axhline(last_per, color="red", linestyle=":", alpha=0.8)
        ax2.scatter(per_s.index[-1], last_per, color="red", s=110, zorder=5, edgecolor="black", linewidth=1.4)

        if "ROE" in df.columns and df["ROE"].notna().any():
            ax2_roe = ax2.twinx()
            ax2_roe.plot(df.index, df["ROE"], color="#9467bd", linewidth=2.2, alpha=0.85, label="ROE")
            ax2_roe.set_ylabel("ROE (%)", color="#9467bd", fontsize=9.5)

    span_days = max((df.index[-1] - df.index[0]).days, 1) if len(df) > 1 else 365
    for ax in (ax1, ax2):
        if span_days <= 240:
            ax.xaxis.set_major_locator(mdates.MonthLocator(interval=1))
            ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m"))
        elif span_days <= 760:
            ax.xaxis.set_major_locator(mdates.MonthLocator(interval=2))
            ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m"))
        else:
            ax.xaxis.set_major_locator(mdates.MonthLocator(interval=6))
            ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m"))
        ax.grid(True, alpha=0.3, linestyle="--")
        ax.tick_params(axis="x", rotation=45)

    ax1.text(
        0.02, 0.98, legend_pbr, transform=ax1.transAxes, fontsize=10, va="top",
        bbox=dict(boxstyle="round,pad=0.55", facecolor="white", alpha=0.95, edgecolor="#2ca02c"),
        fontproperties=kr_prop,
    )
    ax2.text(
        0.02, 0.98, legend_per, transform=ax2.transAxes, fontsize=10, va="top",
        bbox=dict(boxstyle="round,pad=0.55", facecolor="white", alpha=0.95, edgecolor="#d62728"),
        fontproperties=kr_prop,
    )

    if last_pbr is not None:
        ax1.text(
            0.98, 0.95, f"최종 PBR\n{last_pbr:.2f}",
            transform=ax1.transAxes, fontsize=15, fontweight="bold",
            color="#2ca02c", ha="right", va="top",
            bbox=dict(boxstyle="round,pad=0.7", facecolor="white", alpha=0.92, edgecolor="#2ca02c", linewidth=2),
        fontproperties=kr_prop,
        )
    if last_per is not None:
        ax2.text(
            0.98, 0.95, f"최종 PER\n{last_per:.2f}",
            transform=ax2.transAxes, fontsize=15, fontweight="bold",
            color="#d62728", ha="right", va="top",
            bbox=dict(boxstyle="round,pad=0.7", facecolor="white", alpha=0.92, edgecolor="#d62728", linewidth=2),
        fontproperties=kr_prop,
        )

    plt.suptitle(f"{company_name} ({ticker})  ─  최근 {period_label} PER·PBR·ROE 추이", fontsize=15, fontweight="bold", y=0.98, fontproperties=kr_prop)
    plt.tight_layout(rect=[0, 0, 1, 0.93])

    buf = io.BytesIO()
    plt.savefig(buf, format="png", dpi=180, bbox_inches="tight")
    plt.close(fig)
    buf.seek(0)
    return buf


def _build_pdf_bytes(buffers: list[io.BytesIO]) -> bytes:
    """수집된 차트 PNG 버퍼들을 멀티페이지 PDF 바이트로 변환합니다."""
    from PIL import Image

    if not buffers:
        return b""
    imgs = []
    for b in buffers:
        b.seek(0)
        imgs.append(Image.open(b).convert("RGB"))
    out = io.BytesIO()
    imgs[0].save(out, format="PDF", save_all=True, append_images=imgs[1:])
    out.seek(0)
    return out.getvalue()


def render() -> None:
    st.markdown(f"## 📊 {MENU_NAME}")
    st.caption("원본 `PBR_PER.PY` 로직을 Streamlit으로 변환했습니다. 기본 조회 기간은 **1년**이며 자유롭게 변경할 수 있습니다.")

    today_kst = datetime.now(KST).date()

    col_q, col_period, col_custom, col_btn = st.columns([4.0, 2.0, 1.8, 1.6])
    with col_q:
        query_input = st.text_input(
            "종목명 또는 티커 (쉼표로 여러 개 가능)",
            value="삼성전자",
            placeholder="예: 삼성전자, SK하이닉스 또는 005930",
            key="pbr_per_query",
        )
    with col_period:
        period_options = list(PERIOD_OPTIONS_YEARS.keys()) + ["직접입력(년)"]
        period_choice = st.selectbox(
            "분석 기간 (기본: 1년)",
            options=period_options,
            index=period_options.index("1년"),
            key="pbr_per_period",
        )
    with col_custom:
        if period_choice == "직접입력(년)":
            custom_years = st.number_input(
                "기간(년)",
                min_value=0.5,
                max_value=15.0,
                value=1.0,
                step=0.5,
                key="pbr_per_custom_years",
            )
        else:
            custom_years = None
            st.date_input(
                "기준일 (KST)",
                value=today_kst,
                max_value=today_kst,
                disabled=True,
                key="pbr_per_end_date_disp",
            )
    with col_btn:
        st.markdown("<div style=\"height: 28px;\"></div>", unsafe_allow_html=True)
        run_clicked = st.button("🔍 분석 실행", type="primary", use_container_width=True, key="pbr_per_run_btn")

    uploaded_excel = st.file_uploader(
        "엑셀 파일로 종목 일괄 조회 (선택 · '종목명' 컬럼 사용)",
        type=["xlsx", "xls"],
        key="pbr_per_excel",
    )

    names: list[str] = []
    if uploaded_excel is not None:
        try:
            df_xl = pd.read_excel(uploaded_excel)
            col_cand = "종목명" if "종목명" in df_xl.columns else df_xl.columns[0]
            names = df_xl[col_cand].dropna().astype(str).str.strip().tolist()
        except Exception as e:
            st.error(f"엑셀 파일 읽기 실패: {e}")
            return
    else:
        names = [x.strip() for x in (query_input or "").split(",") if x.strip()]

    if not names:
        st.warning("조회할 종목명을 입력하거나 엑셀 파일을 업로드해 주세요.")
        return

    days = _period_to_days(period_choice, custom_years)
    start_dt = today_kst - timedelta(days=days + 15)
    start_str = start_dt.strftime("%Y-%m-%d")
    end_str = today_kst.strftime("%Y-%m-%d")
    period_label = f"{custom_years:g}년" if custom_years is not None else period_choice

    if _pykrx_stock is None:
        st.error("`pykrx` 패키지가 설치되어 있지 않습니다. `pip install pykrx` 후 다시 시도해 주세요.")
        return

    ticker_map = _load_ticker_map()
    if not ticker_map:
        st.warning("KRX 종목 리스트를 불러오지 못했습니다. 6자리 티커 직접 입력 또는 네트워크 상태를 확인해 주세요.")

    if not run_clicked and "pbr_per_last_results" not in st.session_state:
        st.info(f"분석 기간: **{period_label}** ({start_str} ~ {end_str}) · **🔍 분석 실행** 버튼을 눌러 조회하세요.")

    results: list[dict] = []
    chart_buffers: list[io.BytesIO] = []
    summary_rows: list[dict] = []

    progress = st.progress(0.0, text="종목 데이터 수집 준비 중...")
    total = len(names)

    for idx, raw_name in enumerate(names, start=1):
        progress.progress((idx - 1) / max(total, 1), text=f"{raw_name} 분석 중... ({idx}/{total})")
        try:
            ticker, full_name, match_type = resolve_ticker(raw_name, ticker_map)
        except Exception as e:
            st.warning(f"[{raw_name}] 변환 실패: {e}")
            continue

        df = fetch_fundamental_data(ticker, start_str, end_str)
        if df is None or df.empty:
            st.warning(f"[{full_name} ({ticker})] 해당 기간 데이터가 없습니다.")
            continue

        buf = build_metrics_chart(df, ticker, full_name, period_label)
        chart_buffers.append(buf)

        last_pbr = float(df["PBR"].dropna().iloc[-1]) if df["PBR"].notna().any() else None
        last_per = float(df["PER"].dropna().iloc[-1]) if df["PER"].notna().any() else None
        last_roe = float(df["ROE"].dropna().iloc[-1]) if df["ROE"].notna().any() else None
        mean_pbr = float(df["PBR"].mean()) if df["PBR"].notna().any() else None
        mean_per = float(df["PER"].mean()) if df["PER"].notna().any() else None
        mean_roe = float(df["ROE"].mean()) if df["ROE"].notna().any() else None

        summary_rows.append({
            "종목명": full_name,
            "티커": ticker,
            "매칭": match_type,
            "기간": period_label,
            "최종PBR": round(last_pbr, 2) if last_pbr is not None else None,
            "평균PBR": round(mean_pbr, 2) if mean_pbr is not None else None,
            "최종PER": round(last_per, 2) if last_per is not None else None,
            "평균PER": round(mean_per, 2) if mean_per is not None else None,
            "최종ROE(%)": round(last_roe, 1) if last_roe is not None else None,
            "평균ROE(%)": round(mean_roe, 1) if mean_roe is not None else None,
        })

        yearly_rows = []
        for year, grp in df.groupby("Year"):
            yearly_rows.append({
                "년도": int(year),
                "PER(평균)": round(float(grp["PER"].mean()), 2) if grp["PER"].notna().any() else None,
                "PBR(평균)": round(float(grp["PBR"].mean()), 2) if grp["PBR"].notna().any() else None,
                "ROE(평균%)": round(float(grp["ROE"].mean()), 1) if grp["ROE"].notna().any() else None,
            })
        yearly_df = pd.DataFrame(yearly_rows).sort_values("년도", ascending=False).reset_index(drop=True) if yearly_rows else pd.DataFrame()

        results.append({
            "ticker": ticker,
            "full_name": full_name,
            "buf": buf,
            "yearly_df": yearly_df,
        })

    progress.progress(1.0, text=f"분석 완료 ({len(results)}/{total}개 종목)")

    if not results:
        return

    summary_df = pd.DataFrame(summary_rows)
    st.markdown("### 요약 테이블")
    st.dataframe(summary_df, use_container_width=True, hide_index=True)

    for item in results:
        with st.container(border=True):
            st.markdown(f"### {item['full_name']} ({item['ticker']}) — {period_label}")
            item["buf"].seek(0)
            st.image(item["buf"], use_container_width=True)
            if not item["yearly_df"].empty:
                st.dataframe(item["yearly_df"], use_container_width=True, hide_index=True)

    pdf_bytes = _build_pdf_bytes(chart_buffers)
    csv_bytes = summary_df.to_csv(index=False).encode("utf-8-sig")

    col_dl1, col_dl2 = st.columns(2)
    with col_dl1:
        st.download_button(
            label="📥 요약 CSV 다운로드 (.csv)",
            data=csv_bytes,
            file_name=f"PBR_PER_{period_label}_{end_str}.csv",
            mime="text/csv",
            use_container_width=True,
            key="pbr_per_dl_csv",
        )
    with col_dl2:
        if pdf_bytes:
            st.download_button(
                label="📥 차트 PDF 다운로드 (.pdf)",
                data=pdf_bytes,
                file_name=f"PBR_PER_{period_label}_{end_str}.pdf",
                mime="application/pdf",
                use_container_width=True,
                key="pbr_per_dl_pdf",
            )


if __name__ == "__main__":
    st.set_page_config(page_title=MENU_NAME, layout="wide")
    render()
