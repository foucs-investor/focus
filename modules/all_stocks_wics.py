from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
import io
import re
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup
import pandas as pd
import requests
import streamlit as st

MENU_NAME = "전종목 WICS"
KST = ZoneInfo("Asia/Seoul")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Referer": "https://comp.fnguide.com/",
}


def _normalize_code(val) -> str:
    s = str(val or "").strip()
    if s.endswith(".0"):
        s = s[:-2]
    s = re.sub(r"[^0-9A-Za-z]", "", s)
    return s.zfill(6) if s else ""


def _parse_wics_parts(raw_text: str) -> tuple[str, str, str]:
    txt = re.sub(r"\s+", " ", str(raw_text or "")).strip()
    if not txt:
        return "", "", ""
    txt = re.sub(r"^WICS\s*[:：]?\s*", "", txt, flags=re.IGNORECASE)
    parts = [p.strip() for p in re.split(r">|/|·|\|", txt) if p.strip()]
    if not parts:
        return "", "", ""
    large_cat = parts[0]
    mid_cat = parts[1] if len(parts) >= 2 else ""
    small_cat = parts[2] if len(parts) >= 3 else mid_cat
    return large_cat, mid_cat, small_cat


@st.cache_data(ttl=3600 * 24, show_spinner=False)
def _fetch_fnguide_wics(code: str) -> tuple[str, str, str, str]:
    """
    FnGuide 스냅샷 페이지에서 종목별 WICS (대분류, 중분류, 소분류) 및 시장구분 보완값을 조회합니다.
    """
    if not code:
        return "", "", "", ""
    url = (
        f"https://comp.fnguide.com/SVO2/ASP/SVD_Main.asp"
        f"?pGB=1&gicode=A{code}&cID=&MenuYn=Y&ReportGB=&NewMenuID=101&stkGb=701"
    )
    try:
        resp = requests.get(url, headers=HEADERS, timeout=10)
        if resp.status_code != 200:
            return "", "", "", ""
        soup = BeautifulSoup(resp.text, "html.parser")

        # 1) 시장구분 추출 (상단 영역)
        mkt = ""
        header_txt = soup.get_text(" ", strip=True)[:2000]
        if "코스피" in header_txt or "유가증권" in header_txt:
            mkt = "KOSPI"
        elif "코스닥" in header_txt:
            mkt = "KOSDAQ"

        # 2) WICS 분류 탐색
        candidates: list[str] = []
        for el in soup.find_all(["span", "div", "p", "th", "td", "li"]):
            txt = el.get_text(" ", strip=True)
            if "WICS" in txt and len(txt) < 160:
                m = re.search(r"WICS[^:：]*[:：]\s*([^\n]+)", txt)
                if m:
                    candidates.append(m.group(1).strip())
                elif ">" in txt or "/" in txt:
                    candidates.append(txt)
                nxt = el.find_next_sibling()
                if nxt:
                    ntxt = nxt.get_text(" ", strip=True)
                    if ntxt and len(ntxt) < 120:
                        candidates.append(ntxt)

        for cand in candidates:
            large_cat, mid_cat, small_cat = _parse_wics_parts(cand)
            if large_cat or mid_cat:
                return large_cat, mid_cat, small_cat, mkt

        return "", "", "", mkt
    except Exception:
        return "", "", "", ""


def _read_uploaded_base_excel(uploaded_file) -> pd.DataFrame:
    name = uploaded_file.name.lower()
    if name.endswith(".csv"):
        df = pd.read_csv(uploaded_file, dtype=str)
    else:
        df = pd.read_excel(uploaded_file, dtype=str)

    if df is None or df.empty:
        return pd.DataFrame()

    # 기본 엑셀 구조(A: 종목코드, B: 종목명, C: 시장구분, D: 섹터 등) 표준화
    cols = list(df.columns)
    code_col = next((c for c in cols if "종목코드" in str(c) or "코드" in str(c)), cols[0])
    name_col = next((c for c in cols if "종목명" in str(c) or "기업명" in str(c)), cols[1] if len(cols) > 1 else cols[0])
    mkt_col = next((c for c in cols if "시장구분" in str(c) or "시장" in str(c)), cols[2] if len(cols) > 2 else None)
    sector_col = next((c for c in cols if "섹터" in str(c) or "업종" in str(c)), cols[3] if len(cols) > 3 else None)

    out = pd.DataFrame()
    out["종목코드"] = df[code_col].apply(_normalize_code)
    out["종목명"] = df[name_col].fillna("").astype(str).str.strip()
    out["시장구분"] = df[mkt_col].fillna("").astype(str).str.strip() if mkt_col else ""
    out["원본_섹터"] = df[sector_col].fillna("").astype(str).str.strip() if sector_col else ""

    # 원본의 추가 컬럼이 있다면 보존
    extra_cols = [c for c in cols if c not in {code_col, name_col, mkt_col, sector_col}]
    for ec in extra_cols:
        out[ec] = df[ec].fillna("").astype(str).str.strip()

    out = out[out["종목코드"] != ""].drop_duplicates(subset=["종목코드"], keep="first").reset_index(drop=True)
    return out


def enrich_uploaded_wics(df_base: pd.DataFrame, max_workers: int = 8) -> pd.DataFrame:
    codes = df_base["종목코드"].tolist()
    results: dict[str, tuple[str, str, str, str]] = {}

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {executor.submit(_fetch_fnguide_wics, c): c for c in codes}
        for fut in as_completed(futures):
            c = futures[fut]
            results[c] = fut.result()

    large_list, mid_list, small_list, mkt_list = [], [], [], []
    for _, row in df_base.iterrows():
        c = row["종목코드"]
        large_cat, mid_cat, small_cat, fnguide_mkt = results.get(c, ("", "", "", ""))

        # 대분류: FnGuide 우선, 없으면 업로드 파일의 섹터(D열)
        final_large = large_cat or row.get("원본_섹터", "") or "미확인"
        final_mid = mid_cat or "미확인"
        final_small = small_cat or (mid_cat if mid_cat else "미확인")

        # 시장구분: 업로드 C열 우선, 비어있을 때만 FnGuide 보완
        raw_mkt = str(row.get("시장구분", "")).strip()
        if not raw_mkt:
            raw_mkt = fnguide_mkt or "기타"

        large_list.append(final_large)
        mid_list.append(final_mid)
        small_list.append(final_small)
        mkt_list.append(raw_mkt)

    out = pd.DataFrame(
        {
            "종목코드": df_base["종목코드"],
            "종목명": df_base["종목명"],
            "시장구분": mkt_list,
            "대분류": large_list,
            "중분류": mid_list,
            "소분류": small_list,
        }
    )

    # 원본에 있던 추가 컬럼(예: 섹터 등)은 7열 이후에 참고용으로 유지
    if "원본_섹터" in df_base.columns:
        out["원본_섹터"] = df_base["원본_섹터"]
    for col in df_base.columns:
        if col not in {"종목코드", "종목명", "시장구분", "원본_섹터"} and col not in out.columns:
            out[col] = df_base[col]

    return out


def to_excel_bytes(df: pd.DataFrame, sheet_name: str = "전종목_WICS") -> io.BytesIO:
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name=sheet_name)
        ws = writer.sheets[sheet_name]

        from openpyxl.styles import Alignment, Font, PatternFill

        header_fill = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
        header_font = Font(color="FFFFFF", bold=True)
        for cell in ws[1]:
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center")

        widths = {"A": 12, "B": 28, "C": 12, "D": 18, "E": 24, "F": 26, "G": 16}
        for col_idx in range(1, ws.max_column + 1):
            col_letter = ws.cell(row=1, column=col_idx).column_letter
            ws.column_dimensions[col_letter].width = widths.get(col_letter, 18)

        # 종목코드 텍스트 서식 유지(선행 0 보존)
        for r in range(2, ws.max_row + 1):
            ws.cell(row=r, column=1).number_format = "@"

        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions

    output.seek(0)
    return output


def render():
    st.title(f"🏷️ {MENU_NAME}")
    st.caption(
        "업로드한 기본 전종목 엑셀(A: 종목코드, B: 종목명, C: 시장구분, D: 섹터)을 기준으로 "
        "**3열(C열)부터 대분류 · 중분류 · 소분류**를 채워 `전종목_WICS_오늘날짜.xlsx`로 다운로드합니다."
    )

    uploaded = st.file_uploader(
        "기본 전종목 엑셀/CSV 업로드 (A: 종목코드, B: 종목명, C: 시장구분, D: 섹터)",
        type=["xlsx", "xls", "csv"],
        key="wics_base_uploader",
    )

    c1, c2 = st.columns([2, 1])
    with c1:
        workers = st.slider("동시 조회 스레드 수 (속도/안정성)", min_value=2, max_value=16, value=8, step=2)
    with c2:
        st.write("")
        run_btn = st.button("🚀 WICS 분류 매핑 실행", type="primary", use_container_width=True, disabled=uploaded is None)

    if uploaded is None:
        st.info("기본 전종목 엑셀(.xlsx) 또는 CSV 파일을 먼저 업로드해 주세요.")
        return

    df_base = _read_uploaded_base_excel(uploaded)
    if df_base.empty:
        st.error("업로드한 파일에서 종목 데이터를 읽지 못했습니다. A열(종목코드), B열(종목명)을 확인해 주세요.")
        return

    st.caption(f"• 업로드 종목 수: {len(df_base):,}개 (컬럼: {', '.join(df_base.columns[:6])})")

    if run_btn:
        progress = st.progress(0, text="FnGuide WICS 분류 조회 중...")
        df_result = enrich_uploaded_wics(df_base, max_workers=workers)
        progress.progress(100, text="완료")
        st.session_state["wics_uploaded_result"] = df_result
    else:
        df_result = st.session_state.get("wics_uploaded_result")

    if df_result is None or df_result.empty:
        st.warning("상단의 **🚀 WICS 분류 매핑 실행** 버튼을 눌러 결과를 생성하세요.")
        return

    today_str = datetime.now(KST).strftime("%Y%m%d")
    excel_filename = f"전종목_WICS_{today_str}.xlsx"

    m1, m2, m3 = st.columns(3)
    m1.metric("전체 종목수", f"{len(df_result):,}개")
    m2.metric("중분류 확정", f"{(df_result['중분류'] != '미확인').sum():,}개")
    m3.metric("소분류 확정", f"{(df_result['소분류'] != '미확인').sum():,}개")

    st.download_button(
        label=f"📥 엑셀 다운로드 ({excel_filename})",
        data=to_excel_bytes(df_result),
        file_name=excel_filename,
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        type="primary",
    )

    st.dataframe(df_result, use_container_width=True, height=560)


if __name__ == "__main__":
    st.set_page_config(page_title=MENU_NAME, layout="wide")
    render()
