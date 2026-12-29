from datetime import datetime, timedelta
from concurrent.futures import ThreadPoolExecutor, as_completed
import io
import re
import time
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup
import pandas as pd
import requests
import streamlit as st

MENU_NAME = "전종목 WICS"
KST = ZoneInfo("Asia/Seoul")

WICS_SECTORS = {
    "G10": "에너지",
    "G15": "소재",
    "G20": "산업재",
    "G25": "경기관련소비재",
    "G30": "필수소비재",
    "G35": "건강관리",
    "G40": "금융",
    "G45": "IT",
    "G50": "커뮤니케이션서비스",
    "G55": "유틸리티",
}

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Referer": "https://www.wiseindex.com/Index/GetIndexComponets",
}


@st.cache_data(ttl=3600 * 12, show_spinner=False)
def _fetch_krx_market_map() -> dict[str, str]:
    market_map: dict[str, str] = {}
    url = "https://kind.krx.co.kr/corpgeneral/corpList.do?method=download&searchType=13"
    try:
        resp = requests.get(url, headers={"User-Agent": HEADERS["User-Agent"]}, timeout=15)
        if resp.status_code == 200:
            tables = pd.read_html(io.BytesIO(resp.content), header=0)
            if tables:
                df = tables[0]
                code_col = next((c for c in df.columns if "종목코드" in str(c)), None)
                mkt_col = next((c for c in df.columns if "시장구분" in str(c)), None)
                if code_col and mkt_col:
                    for _, row in df.iterrows():
                        code = str(row[code_col]).strip().zfill(6)
                        mkt_raw = str(row[mkt_col]).strip()
                        if "유가" in mkt_raw or "코스피" in mkt_raw or "KOSPI" in mkt_raw.upper():
                            market_map[code] = "KOSPI"
                        elif "코스닥" in mkt_raw or "KOSDAQ" in mkt_raw.upper():
                            market_map[code] = "KOSDAQ"
                        elif "코넥스" in mkt_raw:
                            market_map[code] = "KONEX"
    except Exception:
        pass
    return market_map


def _normalize_market(raw_val: str, code: str, market_map: dict[str, str]) -> str:
    if code in market_map:
        return market_map[code]
    v = str(raw_val or "").strip().upper()
    if v in ("1", "KOSPI", "유가증권", "코스피", "STK") or "KOSPI" in v or "유가" in v:
        return "KOSPI"
    if v in ("2", "KOSDAQ", "코스닥", "KSQ") or "KOSDAQ" in v or "코스닥" in v:
        return "KOSDAQ"
    return "기타"


def _get_latest_business_date(dt: datetime | None = None) -> str:
    cur = dt or datetime.now(KST).replace(tzinfo=None)
    while cur.weekday() >= 5:
        cur -= timedelta(days=1)
    return cur.strftime("%Y%m%d")


def _fetch_wiseindex_components(sec_cd: str, date_str: str) -> list[dict]:
    url = f"https://www.wiseindex.com/Index/GetIndexComponets?ceil_yn=0&dt={date_str}&sec_cd={sec_cd}"
    resp = requests.get(url, headers=HEADERS, timeout=15)
    if resp.status_code != 200:
        return []
    data = resp.json()
    if isinstance(data, dict):
        items = data.get("list") or []
        if isinstance(items, list):
            return items
    return []


def _fetch_fnguide_wics_detail(code: str) -> tuple[str, str, str, str]:
    url = (
        f"https://comp.fnguide.com/SVO2/ASP/SVD_Main.asp"
        f"?pGB=1&gicode=A{code}&cID=&MenuYn=Y&ReportGB=&NewMenuID=101&stkGb=701"
    )
    try:
        resp = requests.get(url, headers={"User-Agent": HEADERS["User-Agent"]}, timeout=10)
        if resp.status_code != 200:
            return "", "", "", ""
        soup = BeautifulSoup(resp.text, "html.parser")

        mkt = ""
        st_text = soup.get_text(" ", strip=True)
        if "코스피" in st_text[:1500] or "유가증권" in st_text[:1500]:
            mkt = "KOSPI"
        elif "코스닥" in st_text[:1500]:
            mkt = "KOSDAQ"

        wics_text = ""
        for el in soup.find_all(["span", "div", "p", "th", "td"]):
            txt = el.get_text(" ", strip=True)
            if "WICS" in txt and (">" in txt or "/" in txt):
                m = re.search(r"WICS[^:：]*[:：]\s*([가-힣A-Za-z0-9·\s>&/,-]+)", txt)
                if m:
                    wics_text = m.group(1).strip()
                    break
            if txt.startswith("WICS") and len(txt) < 80:
                nxt = el.find_next_sibling()
                if nxt:
                    wics_text = nxt.get_text(" ", strip=True)
                    break

        if not wics_text:
            return "", "", "", mkt

        parts = [p.strip() for p in re.split(r">|/|·", wics_text) if p.strip()]
        if parts and parts[0].upper() == "WICS":
            parts = parts[1:]

        large_cat = parts[0] if len(parts) >= 1 else ""
        mid_cat = parts[1] if len(parts) >= 2 else ""
        small_cat = parts[2] if len(parts) >= 3 else mid_cat
        return large_cat, mid_cat, small_cat, mkt
    except Exception:
        return "", "", "", ""


@st.cache_data(ttl=3600 * 6, show_spinner=False)
def fetch_all_wics_dataframe(
    base_date_str: str,
    enrich_fnguide: bool = True,
    max_workers: int = 8,
) -> tuple[pd.DataFrame, str]:
    target_dt = datetime.strptime(base_date_str, "%Y%m%d")
    used_date_str = base_date_str
    market_map = _fetch_krx_market_map()
    base_rows: dict[str, dict] = {}

    for offset in range(0, 8):
        try_dt = target_dt - timedelta(days=offset)
        if try_dt.weekday() >= 5:
            continue
        try_str = try_dt.strftime("%Y%m%d")
        if _fetch_wiseindex_components("G45", try_str):
            used_date_str = try_str
            break
    else:
        return pd.DataFrame(), f"{base_date_str} 이전 7영업일 이내 WICS 응답 데이터가 없습니다."

    for sec_cd, sec_fallback_name in WICS_SECTORS.items():
        try:
            items = _fetch_wiseindex_components(sec_cd, used_date_str)
            for it in items:
                code = str(it.get("CMP_CD") or "").strip().zfill(6)
                name = str(it.get("CMP_KOR") or "").strip()
                if not code or not name or code in base_rows:
                    continue

                mkt_raw = str(it.get("MKT_NM") or it.get("MKT_TYP") or "").strip()
                mkt = _normalize_market(mkt_raw, code, market_map)
                large_cat = str(it.get("SEC_NM_KOR") or sec_fallback_name).strip().replace("WICS ", "")

                base_rows[code] = {
                    "종목코드": code,
                    "종목명": name,
                    "시장구분": mkt,
                    "대분류": large_cat,
                    "중분류": "",
                    "소분류": "",
                }
            time.sleep(0.1)
        except Exception:
            continue

    if not base_rows:
        return pd.DataFrame(), f"기준일 {used_date_str} WICS 종목 수집 결과가 비어 있습니다."

    if enrich_fnguide:
        codes = list(base_rows.keys())
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = {executor.submit(_fetch_fnguide_wics_detail, c): c for c in codes}
            for fut in as_completed(futures):
                c = futures[fut]
                large_cat, mid_cat, small_cat, mkt = fut.result()
                if large_cat:
                    base_rows[c]["대분류"] = large_cat
                if mid_cat:
                    base_rows[c]["중분류"] = mid_cat
                if small_cat:
                    base_rows[c]["소분류"] = small_cat
                if mkt and base_rows[c]["시장구분"] == "기타":
                    base_rows[c]["시장구분"] = mkt

    df = pd.DataFrame(list(base_rows.values()))
    df["중분류"] = df["중분류"].replace("", "미확인")
    df["소분류"] = df["소분류"].replace("", "미확인")
    df = df.sort_values(by=["시장구분", "대분류", "중분류", "종목코드"]).reset_index(drop=True)
    return df, used_date_str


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

        for col_letter, width in {"A": 12, "B": 26, "C": 12, "D": 18, "E": 22, "F": 24}.items():
            ws.column_dimensions[col_letter].width = width

        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions

    output.seek(0)
    return output


def render():
    st.title(f"🏷️ {MENU_NAME}")
    st.caption(
        "KRX 시장구분 + WiseIndex 전종목 목록 + FnGuide 종목별 WICS(대분류·중분류·소분류)를 병합해 "
        "**종목코드 · 종목명 · 시장구분 · 대분류 · 중분류 · 소분류**로 제공합니다."
    )

    now_kst = datetime.now(KST).replace(tzinfo=None)
    today_str = now_kst.strftime("%Y%m%d")
    default_date = datetime.strptime(_get_latest_business_date(now_kst), "%Y%m%d").date()

    with st.expander("⚙️ 수집 기준일 및 옵션", expanded=True):
        c1, c2, c3 = st.columns([1.6, 1.4, 1.0])
        with c1:
            base_date = st.date_input("기준일", value=default_date, max_value=now_kst.date())
        with c2:
            enrich_fnguide = st.checkbox("FnGuide 중·소분류 상세 보완(권장)", value=True)
        with c3:
            st.write("")
            st.write("")
            fetch_btn = st.button("🔄 WICS 전종목 수집 실행", type="primary", use_container_width=True)

    base_date_str = base_date.strftime("%Y%m%d")
    sig = f"{base_date_str}_{enrich_fnguide}"

    if fetch_btn or st.session_state.get("wics_sig") != sig:
        with st.spinner("WICS 전종목 및 중·소분류 데이터를 수집 중입니다..."):
            df_wics, used_info = fetch_all_wics_dataframe(base_date_str, enrich_fnguide=enrich_fnguide)
            st.session_state["wics_all_df"] = df_wics
            st.session_state["wics_used_info"] = used_info
            st.session_state["wics_sig"] = sig
    else:
        df_wics = st.session_state.get("wics_all_df", pd.DataFrame())
        used_info = st.session_state.get("wics_used_info", "")

    if df_wics is None or df_wics.empty:
        st.error(f"데이터 수집에 실패했습니다. ({used_info})")
        return

    f1, f2, f3 = st.columns(3)
    with f1:
        sel_market = st.selectbox("시장구분", ["전체"] + sorted(df_wics["시장구분"].dropna().unique().tolist()))
    with f2:
        sel_large = st.selectbox("대분류", ["전체"] + sorted(df_wics["대분류"].dropna().unique().tolist()))
    with f3:
        keyword = st.text_input("종목코드 / 종목명 / 분류 검색", placeholder="예: 동화약품, 제약")

    filtered = df_wics.copy()
    if sel_market != "전체":
        filtered = filtered[filtered["시장구분"] == sel_market]
    if sel_large != "전체":
        filtered = filtered[filtered["대분류"] == sel_large]
    if keyword.strip():
        kw = keyword.strip()
        mask = (
            filtered["종목코드"].str.contains(kw, case=False, na=False)
            | filtered["종목명"].str.contains(kw, case=False, na=False)
            | filtered["대분류"].str.contains(kw, case=False, na=False)
            | filtered["중분류"].str.contains(kw, case=False, na=False)
            | filtered["소분류"].str.contains(kw, case=False, na=False)
        )
        filtered = filtered[mask]

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("적용 기준일", used_info)
    m2.metric("전체 수집 종목수", f"{len(df_wics):,}개")
    m3.metric("필터 결과 종목수", f"{len(filtered):,}개")
    m4.metric("중·소분류 확정 비율", f"{(filtered['중분류'] != '미확인').mean() * 100:.1f}%")

    excel_filename = f"전종목_WICS_{today_str}.xlsx"
    st.download_button(
        label=f"📥 엑셀 다운로드 ({excel_filename})",
        data=to_excel_bytes(filtered),
        file_name=excel_filename,
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        type="primary",
    )

    st.dataframe(filtered, use_container_width=True, height=560)


if __name__ == "__main__":
    st.set_page_config(page_title=MENU_NAME, layout="wide")
    render()
