from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
import io
import re
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import requests
import streamlit as st

MENU_NAME = "기간별(월별) 섹터별 수익률"
KST = ZoneInfo("Asia/Seoul")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/533.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/533.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
}

# 한국 대표 섹터/업종 ETF(KODEX / TIGER / RISE 등) - WI26 및 주요 업종 흐름 추적용
# 네이버 금융 HTML 크롤링이 차단될 때에도 yfinance/네이버 fchart 월봉으로 안정적으로 수집
SECTOR_ETF_UNIVERSE = [
    {"섹터": "반도체", "코드": "091160", "ETF명": "KODEX 반도체"},
    {"섹터": "2차전지", "코드": "305720", "ETF명": "KODEX 2차전지산업"},
    {"섹터": "자동차", "코드": "091180", "ETF명": "KODEX 자동차"},
    {"섹터": "화학", "코드": "117460", "ETF명": "KODEX 에너지화학"},
    {"섹터": "철강소재", "코드": "117680", "ETF명": "KODEX 철강"},
    {"섹터": "바이오/헬스케어", "코드": "244580", "ETF명": "KODEX 바이오"},
    {"섹터": "은행", "코드": "091170", "ETF명": "KODEX 은행"},
    {"섹터": "증권", "코드": "102970", "ETF명": "KODEX 증권"},
    {"섹터": "보험", "코드": "140700", "ETF명": "KODEX 보험"},
    {"섹터": "건설", "코드": "117700", "ETF명": "KODEX 건설"},
    {"섹터": "조선", "코드": "329200", "ETF명": "TIGER Fn반도체 외 대체 -> TIGER 200중공업"},
    {"섹터": "기계장비", "코드": "140710", "ETF명": "KODEX 기계장비"},
    {"섹터": "운송/물류", "코드": "140720", "ETF명": "KODEX 운송"},
    {"섹터": "미디어/엔터", "코드": "228800", "ETF명": "TIGER 미디어콘텐츠"},
    {"섹터": "필수소비재", "코드": "227560", "ETF명": "TIGER 생활소비재"},
    {"섹터": "IT가전/하드웨어", "코드": "139260", "ETF명": "TIGER 200 IT"},
    {"섹터": "코스피200", "코드": "069500", "ETF명": "KODEX 200"},
    {"섹터": "코스닥150", "코드": "229200", "ETF명": "KODEX 코스닥150"},
    {"섹터": "방산/우주", "코드": "466920", "ETF명": "TIGER 우주방산"},
    {"섹터": "전력기기/원전", "코드": "360750", "ETF명": "TIGER 미국S&P500 외 국내전력"},
]

# 실제 상장 ETF 코드 정제 (위 11번/20번은 아래 CLEAN_SECTOR_ETF_UNIVERSE 사용)
CLEAN_SECTOR_ETF_UNIVERSE = [
    {"섹터": "반도체", "코드": "091160", "ETF명": "KODEX 반도체"},
    {"섹터": "2차전지", "코드": "305720", "ETF명": "KODEX 2차전지산업"},
    {"섹터": "자동차", "코드": "091180", "ETF명": "KODEX 자동차"},
    {"섹터": "화학", "코드": "117460", "ETF명": "KODEX 에너지화학"},
    {"섹터": "철강", "코드": "117680", "ETF명": "KODEX 철강"},
    {"섹터": "바이오/헬스케어", "코드": "244580", "ETF명": "KODEX 바이오"},
    {"섹터": "은행", "코드": "091170", "ETF명": "KODEX 은행"},
    {"섹터": "증권", "코드": "102970", "ETF명": "KODEX 증권"},
    {"섹터": "보험", "코드": "140700", "ETF명": "KODEX 보험"},
    {"섹터": "건설", "코드": "117700", "ETF명": "KODEX 건설"},
    {"섹터": "조선/중공업", "코드": "139270", "ETF명": "TIGER 200 중공업"},
    {"섹터": "기계장비", "코드": "140710", "ETF명": "KODEX 기계장비"},
    {"섹터": "운송", "코드": "140720", "ETF명": "KODEX 운송"},
    {"섹터": "미디어/엔터", "코드": "228800", "ETF명": "TIGER 미디어콘텐츠"},
    {"섹터": "필수소비재", "코드": "227560", "ETF명": "TIGER 생활소비재"},
    {"섹터": "IT/가전", "코드": "139260", "ETF명": "TIGER 200 IT"},
    {"섹터": "방산/우주", "코드": "466920", "ETF명": "TIGER 우주방산"},
    {"섹터": "코스피200", "코드": "069500", "ETF명": "KODEX 200"},
    {"섹터": "코스닥150", "코드": "229200", "ETF명": "KODEX 코스닥150"},
]


def _fetch_fchart_monthly_closes(code: str, count: int = 30) -> dict[str, float]:
    url = (
        f"https://fchart.stock.naver.com/sise.nhn"
        f"?symbol={code}&timeframe=month&count={count}&requestType=0"
    )
    closes: dict[str, float] = {}
    try:
        r = requests.get(url, headers=HEADERS, timeout=10)
        if r.status_code != 200 or "<item data=" not in r.text:
            return {}
        for item in re.findall(r'<item data="([^"]+)"', r.text):
            parts = item.split("|")
            if len(parts) < 5:
                continue
            ymd = re.sub(r"[^0-9]", "", parts[0].strip())
            if len(ymd) < 6:
                continue
            ym = f"{ymd[:4]}-{ymd[4:6]}"
            try:
                px = float(parts[4].replace(",", "").strip())
                if px > 0:
                    closes[ym] = px
            except ValueError:
                continue
    except Exception:
        return {}
    return closes


def _fetch_yfinance_monthly_closes(code: str, months_back: int = 12) -> dict[str, float]:
    try:
        import yfinance as yf
    except ImportError:
        return {}

    closes: dict[str, float] = {}
    for suffix in (".KS", ".KQ"):
        ticker = f"{code}{suffix}"
        try:
            df = yf.download(ticker, period="2y", interval="1mo", progress=False, auto_adjust=True)
            if df is None or df.empty:
                continue
            close_col = df["Close"]
            if isinstance(close_col, pd.DataFrame):
                close_col = close_col.iloc[:, 0]
            for dt_idx, val in close_col.dropna().items():
                ym = pd.Timestamp(dt_idx).strftime("%Y-%m")
                px = float(val)
                if px > 0:
                    closes[ym] = px
            if len(closes) >= 2:
                return closes
        except Exception:
            continue
    return closes


@st.cache_data(ttl=3600 * 3, show_spinner=False)
def fetch_sector_monthly_returns(code: str, months_back: int = 3) -> tuple[dict[str, float], str]:
    closes = _fetch_fchart_monthly_closes(code, count=max(18, months_back + 8))
    source = "naver_fchart"
    if len(closes) < 2:
        closes = _fetch_yfinance_monthly_closes(code, months_back=months_back)
        source = "yfinance"

    if len(closes) < 2:
        return {}, "none"

    ordered_yms = sorted(closes.keys())
    rets: dict[str, float] = {}
    for i in range(1, len(ordered_yms)):
        prev_ym, cur_ym = ordered_yms[i - 1], ordered_yms[i]
        prev_px, cur_px = closes[prev_ym], closes[cur_ym]
        if prev_px > 0:
            rets[cur_ym] = round((cur_px / prev_px - 1.0) * 100.0, 2)
    return rets, source


def _parse_uploaded_returns(uploaded_file, months_back: int) -> tuple[pd.DataFrame, pd.DataFrame, list[str]]:
    name = uploaded_file.name.lower()
    df = pd.read_csv(uploaded_file, dtype=str) if name.endswith(".csv") else pd.read_excel(uploaded_file, dtype=str)
    if df is None or df.empty:
        return pd.DataFrame(), pd.DataFrame(), []

    cols = list(df.columns)
    wi_col = next((c for c in cols if "WI26" in str(c).upper()), cols[4] if len(cols) > 4 else cols[0])
    code_col = next((c for c in cols if "종목코드" in str(c) or "코드" in str(c)), cols[0])

    month_map: dict[str, str] = {}
    for c in cols:
        m = re.search(r"(20\d{2})[-./]?(0[1-9]|1[0-2])", str(c))
        if m:
            month_map[f"{m.group(1)}-{m.group(2)}"] = c

    if not month_map:
        return pd.DataFrame(), pd.DataFrame(), []

    target_yms = sorted(month_map.keys())[-months_back:]
    rows = []
    for _, r in df.iterrows():
        sector = str(r.get(wi_col) or "").strip() or "미분류"
        code = str(r.get(code_col) or "").strip()
        for ym in target_yms:
            raw_v = str(r.get(month_map[ym]) or "").replace("%", "").replace(",", "").strip()
            try:
                val = float(raw_v)
            except ValueError:
                continue
            rows.append({"업종명": sector, "코드": code, "월": ym, "수익률(%)": val})

    if not rows:
        return pd.DataFrame(), pd.DataFrame(), []

    df_long = pd.DataFrame(rows).groupby(["업종명", "월"], as_index=False)["수익률(%)"].mean()
    df_wide = _build_wide_table(df_long, target_yms)
    return df_wide, df_long, target_yms


def _build_wide_table(df_long: pd.DataFrame, target_yms: list[str]) -> pd.DataFrame:
    df_wide = df_long.pivot_table(index="업종명", columns="월", values="수익률(%)", aggfunc="mean").reset_index()
    for ym in target_yms:
        if ym not in df_wide.columns:
            df_wide[ym] = np.nan

    df_wide["기간평균(%)"] = df_wide[target_yms].mean(axis=1).round(2)

    def _cum_ret(row):
        vals = [row[ym] for ym in target_yms if pd.notna(row[ym])]
        if not vals:
            return np.nan
        acc = 1.0
        for v in vals:
            acc *= (1.0 + float(v) / 100.0)
        return round((acc - 1.0) * 100.0, 2)

    df_wide["기간누적(%)"] = df_wide.apply(_cum_ret, axis=1)
    df_wide = df_wide[["업종명"] + target_yms + ["기간평균(%)", "기간누적(%)"]]
    return df_wide.sort_values(by="기간평균(%)", ascending=False).reset_index(drop=True)


def build_monthly_top5_tables(df_long: pd.DataFrame, target_yms: list[str], top_n: int = 5) -> tuple[pd.DataFrame, pd.DataFrame]:
    detail_rows = []
    for ym in target_yms:
        sub = df_long[df_long["월"] == ym].sort_values(by="수익률(%)", ascending=False).head(top_n).reset_index(drop=True)
        for rank_idx, r in sub.iterrows():
            detail_rows.append(
                {
                    "월": ym,
                    "순위": rank_idx + 1,
                    "업종명": r["업종명"],
                    "수익률(%)": round(float(r["수익률(%)"]), 2),
                }
            )
    df_detail = pd.DataFrame(detail_rows)

    pivot_rows = []
    for rank in range(1, top_n + 1):
        rec = {"순위": f"{rank}위"}
        for ym in target_yms:
            m = df_detail[(df_detail["월"] == ym) & (df_detail["순위"] == rank)]
            if not m.empty:
                r = m.iloc[0]
                rec[ym] = f"{r['업종명']} ({r['수익률(%)']:+.2f}%)"
            else:
                rec[ym] = "-"
        pivot_rows.append(rec)
    return pd.DataFrame(pivot_rows), df_detail


def to_excel_bytes(df_wide: pd.DataFrame, df_pivot: pd.DataFrame, df_detail: pd.DataFrame) -> io.BytesIO:
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        df_pivot.to_excel(writer, index=False, sheet_name="월별_TOP5_요약")
        df_detail.to_excel(writer, index=False, sheet_name="월별_TOP5_상세")
        df_wide.to_excel(writer, index=False, sheet_name="전체업종_월별수익률")
        from openpyxl.styles import Alignment, Font, PatternFill

        fill = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
        font = Font(color="FFFFFF", bold=True)
        for ws in writer.sheets.values():
            for cell in ws[1]:
                cell.fill = fill
                cell.font = font
                cell.alignment = Alignment(horizontal="center", vertical="center")
            ws.freeze_panes = "A2"
            ws.auto_filter.ref = ws.dimensions
    output.seek(0)
    return output


def collect_sector_etf_returns(months_back: int = 3, max_workers: int = 8) -> tuple[pd.DataFrame, pd.DataFrame, list[str], dict[str, int]]:
    records: list[dict] = []
    source_counts: dict[str, int] = {}

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {
            executor.submit(fetch_sector_monthly_returns, item["코드"], months_back): item
            for item in CLEAN_SECTOR_ETF_UNIVERSE
        }
        for fut in as_completed(futures):
            item = futures[fut]
            try:
                rets, src = fut.result()
                source_counts[src] = source_counts.get(src, 0) + 1
                for ym, val in rets.items():
                    records.append(
                        {
                            "업종명": item["섹터"],
                            "ETF명": item["ETF명"],
                            "코드": item["코드"],
                            "월": ym,
                            "수익률(%)": val,
                        }
                    )
            except Exception:
                continue

    if not records:
        return pd.DataFrame(), pd.DataFrame(), [], source_counts

    df_all_long = pd.DataFrame(records)
    avail_yms = sorted(df_all_long["월"].unique().tolist())
    target_yms = avail_yms[-months_back:] if len(avail_yms) >= months_back else avail_yms
    df_long = df_all_long[df_all_long["월"].isin(target_yms)][["업종명", "월", "수익률(%)"]].copy()
    df_wide = _build_wide_table(df_long, target_yms)
    return df_wide, df_long, target_yms, source_counts


def render():
    st.title(f"📊 {MENU_NAME}")
    st.caption(
        "네이버 금융 HTML 업종 목록이 차단/변형되는 환경에서도 안정적으로 동작하도록 "
        "**대표 섹터 ETF 월봉(네이버 fchart → yfinance 폴백)** 기반으로 전체 월별 수익률 및 TOP 5를 산출합니다. "
        "(월별 수익률 열이 포함된 엑셀 업로드도 지원)"
    )

    c1, c2, c3 = st.columns([1.4, 1.2, 1.4])
    with c1:
        months_back = st.selectbox("분석 기간(개월)", options=[3, 6, 12], index=0, format_func=lambda x: f"최근 {x}개월")
    with c2:
        top_n = st.number_input("월별 상위 업종 수", min_value=1, max_value=15, value=5, step=1)
    with c3:
        st.write("")
        st.write("")
        run_btn = st.button("🔄 섹터 월별 수익률 조회", type="primary", use_container_width=True)

    uploaded = st.file_uploader(
        "선택사항: 월별 수익률 열(예: 2026-10, 2026-11, 2026-12)이 포함된 WI26 엑셀/CSV 업로드",
        type=["xlsx", "xls", "csv"],
        key="sector_returns_optional_upload",
    )

    if uploaded is not None:
        df_wide, df_long, target_yms = _parse_uploaded_returns(uploaded, int(months_back))
        mode_label = f"업로드 엑셀 ({uploaded.name})"
    else:
        sig = f"etf_{months_back}"
        if run_btn or st.session_state.get("sector_etf_sig") != sig:
            with st.spinner("대표 섹터 ETF 월별 수익률을 조회 중입니다..."):
                df_wide, df_long, target_yms, src_counts = collect_sector_etf_returns(months_back=int(months_back))
                st.session_state["sector_etf_wide"] = df_wide
                st.session_state["sector_etf_long"] = df_long
                st.session_state["sector_etf_yms"] = target_yms
                st.session_state["sector_etf_src"] = src_counts
                st.session_state["sector_etf_sig"] = sig
        else:
            df_wide = st.session_state.get("sector_etf_wide", pd.DataFrame())
            df_long = st.session_state.get("sector_etf_long", pd.DataFrame())
            target_yms = st.session_state.get("sector_etf_yms", [])
            src_counts = st.session_state.get("sector_etf_src", {})
        mode_label = f"대표 섹터 ETF ({src_counts})"

    if df_wide.empty or df_long.empty:
        st.error("월별 수익률 데이터를 불러오지 못했습니다. 네트워크 상태를 확인하거나 월별 수익률 열이 포함된 엑셀을 업로드해 주세요.")
        if st.button("캐시 초기화 후 재시도"):
            st.cache_data.clear()
            st.session_state.pop("sector_etf_sig", None)
            st.rerun()
        return

    df_pivot, df_detail = build_monthly_top5_tables(df_long, target_yms, top_n=int(top_n))
    today_str = datetime.now(KST).strftime("%Y%m%d")
    out_filename = f"섹터_월별수익률_전체및TOP{int(top_n)}_{today_str}.xlsx"

    st.caption(f"• 데이터 소스: `{mode_label}` | 섹터 수: {len(df_wide):,}개 | 분석 월: {', '.join(target_yms)}")
    st.download_button(
        label=f"📥 엑셀 다운로드 ({out_filename})",
        data=to_excel_bytes(df_wide, df_pivot, df_detail),
        file_name=out_filename,
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        type="primary",
    )

    st.subheader(f"🏆 월별 수익률 TOP {int(top_n)} 섹터 요약표")
    st.dataframe(df_pivot, use_container_width=True)

    st.subheader("📈 전체 섹터 월별 수익률 변화표")
    kw = st.text_input("섹터명 검색", placeholder="예: 반도체, 화학, 은행, 2차전지")
    view_wide = df_wide.copy()
    if kw.strip():
        view_wide = view_wide[view_wide["업종명"].str.contains(kw.strip(), case=False, na=False)]
    st.dataframe(view_wide, use_container_width=True, height=560)

    top_sectors = df_wide.head(min(8, len(df_wide)))["업종명"].tolist()
    chart_df = df_long[df_long["업종명"].isin(top_sectors)].pivot_table(
        index="월", columns="업종명", values="수익률(%)", aggfunc="mean"
    )
    if not chart_df.empty:
        st.subheader("📊 기간 평균 상위 섹터 월별 수익률 추이")
        st.line_chart(chart_df, height=340)

    with st.expander(f"📋 월별 TOP {int(top_n)} 상세 내역 보기"):
        st.dataframe(df_detail, use_container_width=True, height=340)


if __name__ == "__main__":
    st.set_page_config(page_title=MENU_NAME, layout="wide")
    render()
