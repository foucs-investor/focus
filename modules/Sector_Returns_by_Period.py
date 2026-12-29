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
        "Chrome/124.0.0.0 Safari/533.36"
    ),
    "Referer": "https://finance.naver.com/",
}


def _normalize_code(val) -> str:
    s = str(val or "").strip()
    if s.endswith(".0"):
        s = s[:-2]
    s = re.sub(r"[^0-9A-Za-z]", "", s)
    return s.zfill(6) if s else ""


def _normalize_market(val: str) -> str:
    v = str(val or "").strip().upper()
    if v in ("1", "KOSPI", "유가증권", "코스피", "STK") or "KOSPI" in v or "유가" in v or "코스피" in v:
        return "KOSPI"
    if v in ("2", "KOSDAQ", "코스닥", "KSQ") or "KOSDAQ" in v or "코스닥" in v:
        return "KOSDAQ"
    return v or "기타"


def _parse_return_value(val) -> float | None:
    if val is None or (isinstance(val, float) and np.isnan(val)):
        return None
    s = str(val).strip().replace(",", "").replace("%", "")
    if s in ("", "-", "N/A", "nan", "None"):
        return None
    try:
        num = float(s)
        # 0.10 형태 소수 수익률(10%)과 10.0 형태 퍼센트 수익률 구분이 애매하므로
        # 엑셀에 퍼센트 값(예: 10, 5, -3.2)으로 들어온다고 가정하고 그대로 반환
        return num
    except ValueError:
        return None


def _month_col_pattern(col_name: str) -> str | None:
    """
    컬럼명에서 YYYY-MM / YYYY.MM / YYYY/MM / YYYYMM / YY-MM / M월 / MM월 형태를 추출합니다.
    """
    s = str(col_name).strip()
    m = re.search(r"(20\d{2})[-./]?(0[1-9]|1[0-2])", s)
    if m:
        return f"{m.group(1)}-{m.group(2)}"
    m2 = re.search(r"(\d{2})[-./](0[1-9]|1[0-2])", s)
    if m2:
        return f"20{m2.group(1)}-{m2.group(2)}"
    return None


@st.cache_data(ttl=3600 * 6, show_spinner=False)
def _fetch_naver_monthly_close(code: str, market: str, start_ym: str, end_ym: str) -> dict[str, float]:
    """
    네이버 금융 차트 API(fchart.stock.naver.com)에서 월별 종가를 가져와 월별 수익률(%)을 계산합니다.
    """
    start_dt = datetime.strptime(start_ym + "-01", "%Y-%m-%d")
    # 전월 종가부터 조회해 첫 달 수익률 계산
    prev_year = start_dt.year if start_dt.month > 1 else start_dt.year - 1
    prev_month = start_dt.month - 1 if start_dt.month > 1 else 12
    fetch_start = f"{prev_year}{prev_month:02d}01"

    end_y, end_m = map(int, end_ym.split("-"))
    if end_m == 12:
        end_dt = datetime(end_y + 1, 1, 1)
    else:
        end_dt = datetime(end_y, end_m + 1, 1)
    fetch_end = end_dt.strftime("%Y%m%d")

    url = (
        f"https://fchart.stock.naver.com/sise.nhn"
        f"?symbol={code}&timeframe=month&count=36&requestType=0"
    )
    try:
        resp = requests.get(url, headers=HEADERS, timeout=10)
        if resp.status_code != 200:
            return {}
        items = re.findall(r'<item data="([^"]+)"', resp.text)
        if not items:
            return {}

        closes: dict[str, float] = {}
        for item in items:
            parts = item.split("|")
            if len(parts) < 5:
                continue
            ymd = parts[0].strip()
            if len(ymd) < 6:
                continue
            ym = f"{ymd[:4]}-{ymd[4:6]}"
            if ymd < fetch_start[:6] or ymd > fetch_end[:6]:
                continue
            try:
                close_px = float(parts[4])
                if close_px > 0:
                    closes[ym] = close_px
            except ValueError:
                continue

        ordered_yms = sorted(closes.keys())
        returns: dict[str, float] = {}
        for idx in range(1, len(ordered_yms)):
            ym = ordered_yms[idx]
            prev_ym = ordered_yms[idx - 1]
            if start_ym <= ym <= end_ym:
                prev_px = closes[prev_ym]
                cur_px = closes[ym]
                if prev_px > 0:
                    returns[ym] = round((cur_px / prev_px - 1.0) * 100.0, 4)
        return returns
    except Exception:
        return {}


def _load_uploaded_excel(uploaded_file) -> tuple[pd.DataFrame, dict[str, str]]:
    name = uploaded_file.name.lower()
    if name.endswith(".csv"):
        df = pd.read_csv(uploaded_file, dtype=str)
    else:
        df = pd.read_excel(uploaded_file, dtype=str)

    if df is None or df.empty:
        return pd.DataFrame(), {}

    cols = list(df.columns)
    code_col = next((c for c in cols if "종목코드" in str(c) or "코드" in str(c)), cols[0])
    name_col = next((c for c in cols if "종목명" in str(c) or "기업명" in str(c)), cols[1] if len(cols) > 1 else cols[0])
    mkt_col = next((c for c in cols if "시장구분" in str(c) or "시장" in str(c)), cols[2] if len(cols) > 2 else None)
    sector_col = next((c for c in cols if "섹터" in str(c)), cols[3] if len(cols) > 3 else None)
    wi26_col = next((c for c in cols if "WI26" in str(c).upper()), cols[4] if len(cols) > 4 else sector_col)

    base = pd.DataFrame()
    base["종목코드"] = df[code_col].apply(_normalize_code)
    base["종목명"] = df[name_col].fillna("").astype(str).str.strip()
    base["시장구분"] = df[mkt_col].fillna("").astype(str).str.strip().apply(_normalize_market) if mkt_col else "기타"
    base["섹터"] = df[sector_col].fillna("").astype(str).str.strip() if sector_col else ""
    base["WI26"] = df[wi26_col].fillna("").astype(str).str.strip() if wi26_col else ""

    month_cols: dict[str, str] = {}
    for c in cols:
        ym = _month_col_pattern(str(c))
        if ym:
            month_cols[ym] = c
            base[ym] = df[c].apply(_parse_return_value)

    base = base[base["종목코드"] != ""].drop_duplicates(subset=["종목코드"], keep="first").reset_index(drop=True)
    base["WI26"] = base["WI26"].replace("", "미분류")
    return base, month_cols


def _build_monthly_returns_long(
    df_base: pd.DataFrame,
    month_cols: dict[str, str],
    months_back: int,
    auto_fetch_naver: bool,
) -> tuple[pd.DataFrame, list[str]]:
    now_kst = datetime.now(KST)
    # 최근 완료된 월 기준(당월 진행 중이면 전월 또는 당월 포함 선택 가능하도록 생성)
    all_yms = sorted(month_cols.keys())

    if all_yms:
        target_yms = all_yms[-months_back:] if len(all_yms) >= months_back else all_yms
        records = []
        for _, row in df_base.iterrows():
            for ym in target_yms:
                val = row.get(ym)
                if pd.notna(val):
                    records.append(
                        {
                            "종목코드": row["종목코드"],
                            "종목명": row["종목명"],
                            "시장구분": row["시장구분"],
                            "WI26": row["WI26"],
                            "월": ym,
                            "수익률": float(val),
                        }
                    )
        return pd.DataFrame(records), target_yms

    # 엑셀에 월별 수익률 컬럼이 없는 경우 네이버 월봉 기반 자동 계산
    if not auto_fetch_naver:
        return pd.DataFrame(), []

    # 최근 N개월(YYYY-MM) 산출
    cur_y, cur_m = now_kst.year, now_kst.month
    ym_list = []
    for i in range(months_back - 1, -1, -1):
        m_total = (cur_y * 12 + (cur_m - 1)) - i
        y, m = divmod(m_total, 12)
        ym_list.append(f"{y:04d}-{m + 1:02d}")

    start_ym, end_ym = ym_list[0], ym_list[-1]
    records = []
    progress = st.progress(0, text="엑셀에 월별 수익률 열이 없어 네이버 월봉 기준으로 수익률을 계산 중입니다...")
    total = len(df_base)

    for idx, row in df_base.iterrows():
        code = row["종목코드"]
        mkt = row["시장구분"]
        m_rets = _fetch_naver_monthly_close(code, mkt, start_ym, end_ym)
        for ym in ym_list:
            if ym in m_rets:
                records.append(
                    {
                        "종목코드": code,
                        "종목명": row["종목명"],
                        "시장구분": mkt,
                        "WI26": row["WI26"],
                        "월": ym,
                        "수익률": m_rets[ym],
                    }
                )
        if total > 0 and (idx % 25 == 0 or idx == total - 1):
            progress.progress(min(1.0, (idx + 1) / total), text=f"월별 수익률 계산 중... ({idx + 1}/{total})")

    progress.empty()
    return pd.DataFrame(records), ym_list


def _build_top5_by_month(df_long: pd.DataFrame, target_yms: list[str], top_n: int = 5) -> pd.DataFrame:
    if df_long.empty:
        return pd.DataFrame()

    summary_rows = []
    for ym in target_yms:
        sub = df_long[df_long["월"] == ym]
        if sub.empty:
            continue
        grp = (
            sub.groupby("WI26", as_index=False)
            .agg(
                종목수=("종목코드", "count"),
                평균수익률=("수익률", "mean"),
            )
            .sort_values(by="평균수익률", ascending=False)
            .head(top_n)
            .reset_index(drop=True)
        )
        for rank_idx, r in grp.iterrows():
            summary_rows.append(
                {
                    "월": ym,
                    "순위": rank_idx + 1,
                    "WI26": r["WI26"],
                    "종목수": int(r["종목수"]),
                    "평균수익률(%)": round(float(r["평균수익률"]), 2),
                }
            )
    return pd.DataFrame(summary_rows)


def _build_pivot_top5_table(df_top5: pd.DataFrame, target_yms: list[str], top_n: int = 5) -> pd.DataFrame:
    """
    월을 열(컬럼)으로 두고 순위별 WI26 섹터명과 평균수익률을 한눈에 보는 요약표 생성
    """
    if df_top5.empty:
        return pd.DataFrame()

    rows = []
    for rank in range(1, top_n + 1):
        rec = {"순위": f"{rank}위"}
        for ym in target_yms:
            match = df_top5[(df_top5["월"] == ym) & (df_top5["순위"] == rank)]
            if not match.empty:
                r = match.iloc[0]
                rec[ym] = f"{r['WI26']} ({r['평균수익률(%)']:.2f}%)"
            else:
                rec[ym] = "-"
        rows.append(rec)
    return pd.DataFrame(rows)


def to_excel_bytes(
    df_top5_long: pd.DataFrame,
    df_pivot: pd.DataFrame,
    df_all_sector_month: pd.DataFrame,
) -> io.BytesIO:
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        if not df_pivot.empty:
            df_pivot.to_excel(writer, index=False, sheet_name="월별_TOP5_요약")
        if not df_top5_long.empty:
            df_top5_long.to_excel(writer, index=False, sheet_name="월별_TOP5_상세")
        if not df_all_sector_month.empty:
            df_all_sector_month.to_excel(writer, index=False, sheet_name="전섹터_월별평균")

        from openpyxl.styles import Alignment, Font, PatternFill

        header_fill = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
        header_font = Font(color="FFFFFF", bold=True)
        for ws in writer.sheets.values():
            for cell in ws[1]:
                cell.fill = header_fill
                cell.font = header_font
                cell.alignment = Alignment(horizontal="center", vertical="center")
            ws.freeze_panes = "A2"
            ws.auto_filter.ref = ws.dimensions
            for col in ws.columns:
                col_letter = col[0].column_letter
                ws.column_dimensions[col_letter].width = max(14, min(32, max(len(str(c.value or "")) for c in col) + 4))

    output.seek(0)
    return output


def render():
    st.title(f"📊 {MENU_NAME}")
    st.caption(
        "업로드한 전종목 엑셀(A: 종목코드, B: 종목명, C: 시장구분, D: 섹터, E: WI26)을 기준으로 "
        "기간(기본 최근 3개월) 내 **월별 WI26 평균수익률 상위 5개 섹터**를 산출합니다."
    )

    uploaded = st.file_uploader(
        "전종목 엑셀/CSV 업로드 (A: 종목코드, B: 종목명, C: 시장구분, D: 섹터, E: WI26)",
        type=["xlsx", "xls", "csv"],
        key="sector_returns_uploader",
    )

    c1, c2, c3 = st.columns([1.4, 1.4, 1.2])
    with c1:
        months_back = st.selectbox("분석 기간(개월)", options=[3, 6, 12, 24], index=0, format_func=lambda x: f"최근 {x}개월")
    with c2:
        top_n = st.number_input("월별 상위 섹터 수", min_value=1, max_value=26, value=5, step=1)
    with c3:
        auto_fetch_naver = st.checkbox("월별 수익률 열 없을 시 네이버 월봉 자동계산", value=True)

    if uploaded is None:
        st.info(
            "엑셀 파일을 업로드해 주세요. 파일에 `2026-10`, `2026-11`, `2026-12` 같은 월별 수익률 열이 있으면 "
            "그 값을 사용하고, 없으면 네이버 월봉 종가 기준 월별 수익률을 자동 계산합니다."
        )
        return

    df_base, month_cols = _load_uploaded_excel(uploaded)
    if df_base.empty:
        st.error("업로드 파일에서 종목 데이터를 읽지 못했습니다.")
        return

    st.caption(
        f"• 종목 수: {len(df_base):,}개 | WI26 구분 수: {df_base['WI26'].nunique():,}개 | "
        f"감지된 월별 수익률 열: {', '.join(sorted(month_cols.keys())) if month_cols else '없음(자동계산 대상)'}"
    )

    df_long, target_yms = _build_monthly_returns_long(df_base, month_cols, int(months_back), auto_fetch_naver)
    if df_long.empty:
        st.warning("분석 가능한 월별 수익률 데이터가 없습니다. 월별 수익률 열을 추가하거나 자동계산을 켜 주세요.")
        return

    df_all_sector_month = (
        df_long.groupby(["월", "WI26"], as_index=False)
        .agg(종목수=("종목코드", "count"), 평균수익률=("수익률", "mean"))
        .sort_values(by=["월", "평균수익률"], ascending=[True, False])
        .reset_index(drop=True)
    )
    df_all_sector_month["평균수익률(%)"] = df_all_sector_month["평균수익률"].round(2)
    df_all_sector_month = df_all_sector_month[["월", "WI26", "종목수", "평균수익률(%)"]]

    df_top5_long = _build_top5_by_month(df_long, target_yms, top_n=int(top_n))
    df_pivot = _build_pivot_top5_table(df_top5_long, target_yms, top_n=int(top_n))

    today_str = datetime.now(KST).strftime("%Y%m%d")
    out_filename = f"월별_WI26_수익률_TOP{int(top_n)}_{today_str}.xlsx"
    st.download_button(
        label=f"📥 엑셀 다운로드 ({out_filename})",
        data=to_excel_bytes(df_top5_long, df_pivot, df_all_sector_month),
        file_name=out_filename,
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        type="primary",
    )

    st.subheader(f"🏆 월별 WI26 평균수익률 상위 {int(top_n)}개 요약표")
    st.dataframe(df_pivot, use_container_width=True)

    st.subheader("📋 월별 상위 섹터 상세(종목수 · 평균수익률)")
    st.dataframe(df_top5_long, use_container_width=True, height=360)

    with st.expander("전체 WI26 섹터별 월별 평균수익률 보기"):
        st.dataframe(df_all_sector_month, use_container_width=True, height=420)


if __name__ == "__main__":
    st.set_page_config(page_title=MENU_NAME, layout="wide")
    render()
