from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
import io
import re
from zoneinfo import ZoneInfo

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


def _normalize_code(val) -> str:
    s = str(val or "").strip()
    if s.endswith(".0"):
        s = s[:-2]
    s = re.sub(r"[^0-9A-Za-z]", "", s)
    return s.zfill(6) if s else ""


def _clean_cat_name(val: str) -> str:
    txt = re.sub(r"\s+", " ", str(val or "")).strip()
    txt = re.sub(r"^WICS\s*", "", txt, flags=re.IGNORECASE).strip()
    if txt in ("", "-", "N/A", "None", "null", "미확인"):
        return ""
    return txt


def _normalize_market(raw_val: str) -> str:
    v = str(raw_val or "").strip().upper()
    if v in ("1", "KOSPI", "유가증권", "코스피", "STK") or "KOSPI" in v or "유가" in v or "코스피" in v:
        return "KOSPI"
    if v in ("2", "KOSDAQ", "코스닥", "KSQ") or "KOSDAQ" in v or "코스닥" in v:
        return "KOSDAQ"
    return v or "기타"


def _get_latest_business_date(dt: datetime | None = None) -> str:
    cur = dt or datetime.now(KST).replace(tzinfo=None)
    while cur.weekday() >= 5:
        cur -= timedelta(days=1)
    return cur.strftime("%Y%m%d")


def _wiseindex_get_json(url: str):
    try:
        resp = requests.get(url, headers=HEADERS, timeout=15)
        if resp.status_code != 200:
            return None
        return resp.json()
    except Exception:
        return None


@st.cache_data(ttl=3600 * 6, show_spinner=False)
def _fetch_wiseindex_components(sec_cd: str, date_str: str) -> list[dict]:
    url = (
        f"https://www.wiseindex.com/Index/GetIndexComponets"
        f"?ceil_yn=0&dt={date_str}&sec_cd={sec_cd}"
    )
    data = _wiseindex_get_json(url)
    if isinstance(data, dict):
        items = data.get("list") or []
        if isinstance(items, list):
            return [it for it in items if isinstance(it, dict)]
    return []


def _resolve_wiseindex_date(base_date_str: str) -> str:
    target_dt = datetime.strptime(base_date_str, "%Y%m%d")
    for offset in range(0, 8):
        try_dt = target_dt - timedelta(days=offset)
        if try_dt.weekday() >= 5:
            continue
        try_str = try_dt.strftime("%Y%m%d")
        if _fetch_wiseindex_components("G45", try_str):
            return try_str
    return ""


@st.cache_data(ttl=3600 * 6, show_spinner=False)
def fetch_wiseindex_all_map(base_date_str: str) -> tuple[dict[str, dict], str]:
    used_date = _resolve_wiseindex_date(base_date_str)
    if not used_date:
        return {}, f"{base_date_str} 이전 7영업일 이내 WiseIndex 응답 없음"

    mapping: dict[str, dict] = {}

    def _load_sector(item: tuple[str, str]):
        sec_cd, sec_name = item
        return sec_cd, sec_name, _fetch_wiseindex_components(sec_cd, used_date)

    with ThreadPoolExecutor(max_workers=5) as executor:
        futures = [executor.submit(_load_sector, pair) for pair in WICS_SECTORS.items()]
        for fut in as_completed(futures):
            sec_cd, sec_name, rows = fut.result()
            for it in rows:
                code = _normalize_code(it.get("CMP_CD") or it.get("STK_CD") or it.get("CODE"))
                if not code:
                    continue
                name = str(it.get("CMP_KOR") or it.get("CMP_NM") or "").strip()
                mkt = _normalize_market(it.get("MKT_NM") or it.get("MKT_TYP") or it.get("MKT_GB") or "")

                large_cat = _clean_cat_name(it.get("SEC_NM_KOR") or it.get("SEC_NM") or sec_name)
                # WiseIndex GetIndexComponets는 중/소분류 전용 필드가 없을 수 있으므로
                # 대분류와 동일한 문자열이 들어오면 빈 값으로 처리
                mid_cat = _clean_cat_name(it.get("MID_NM_KOR") or it.get("IDX_GRP_NM") or "")
                small_cat = _clean_cat_name(it.get("IND_NM_KOR") or it.get("WICS_NM_KOR") or "")
                if mid_cat == large_cat:
                    mid_cat = ""
                if small_cat in (large_cat, mid_cat):
                    small_cat = ""

                if code not in mapping:
                    mapping[code] = {
                        "종목명": name,
                        "시장구분": mkt,
                        "대분류": large_cat,
                        "중분류": mid_cat,
                        "소분류": small_cat,
                    }

    return mapping, used_date


def _read_table_file(uploaded_file) -> pd.DataFrame:
    name = uploaded_file.name.lower()
    if name.endswith(".csv"):
        return pd.read_csv(uploaded_file, dtype=str)
    return pd.read_excel(uploaded_file, dtype=str)


def _read_uploaded_base_excel(uploaded_file) -> pd.DataFrame:
    df = _read_table_file(uploaded_file)
    if df is None or df.empty:
        return pd.DataFrame()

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

    for ec in [c for c in cols if c not in {code_col, name_col, mkt_col, sector_col}]:
        out[ec] = df[ec].fillna("").astype(str).str.strip()

    return out[out["종목코드"] != ""].drop_duplicates(subset=["종목코드"], keep="first").reset_index(drop=True)


def _read_master_map(uploaded_file) -> dict[str, dict]:
    df = _read_table_file(uploaded_file)
    if df is None or df.empty:
        return {}
    cols = list(df.columns)
    code_col = next((c for c in cols if "종목코드" in str(c) or "코드" in str(c)), cols[0])
    l_col = next((c for c in cols if "대분류" in str(c)), None)
    m_col = next((c for c in cols if "중분류" in str(c)), None)
    s_col = next((c for c in cols if "소분류" in str(c)), None)

    res: dict[str, dict] = {}
    for _, row in df.iterrows():
        code = _normalize_code(row[code_col])
        if not code:
            continue
        res[code] = {
            "대분류": _clean_cat_name(row[l_col]) if l_col else "",
            "중분류": _clean_cat_name(row[m_col]) if m_col else "",
            "소분류": _clean_cat_name(row[s_col]) if s_col else "",
        }
    return res


def merge_wics_data(
    df_base: pd.DataFrame,
    wise_map: dict[str, dict],
    master_map: dict[str, dict],
    prefer_raw_sector: bool,
    blank_as_unconfirmed: bool,
) -> pd.DataFrame:
    rows = []
    unconfirmed_label = "미확인" if blank_as_unconfirmed else ""

    for _, row in df_base.iterrows():
        code = row["종목코드"]
        w = wise_map.get(code, {})
        m = master_map.get(code, {})

        name = str(row.get("종목명", "")).strip() or str(w.get("종목명", "")).strip()
        base_mkt = _normalize_market(row.get("시장구분", ""))
        wise_mkt = _normalize_market(w.get("시장구분", ""))
        mkt = base_mkt if base_mkt not in ("", "기타") else (wise_mkt or "기타")

        raw_sec = _clean_cat_name(row.get("원본_섹터", ""))
        wise_large = _clean_cat_name(w.get("대분류", ""))

        if prefer_raw_sector and raw_sec:
            large_cat = raw_sec
        else:
            large_cat = _clean_cat_name(m.get("대분류")) or wise_large or raw_sec

        mid_cat = _clean_cat_name(m.get("중분류")) or _clean_cat_name(w.get("중분류"))
        small_cat = _clean_cat_name(m.get("소분류")) or _clean_cat_name(w.get("소분류"))

        rows.append(
            {
                "종목코드": code,
                "종목명": name,
                "시장구분": mkt,
                "대분류": large_cat or unconfirmed_label,
                "중분류": mid_cat or unconfirmed_label,
                "소분류": small_cat or unconfirmed_label,
                "원본_섹터": row.get("원본_섹터", ""),
            }
        )

    return pd.DataFrame(rows)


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

        for r in range(2, ws.max_row + 1):
            ws.cell(row=r, column=1).number_format = "@"

        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
    output.seek(0)
    return output


def render():
    st.title(f"🏷️ {MENU_NAME}")
    st.caption(
        "WiseIndex API(`GetIndexComponets`)로 전종목 섹터 매핑을 수행하고, "
        "선택적으로 **WICS 마스터 파일(대·중·소분류)**을 병합해 `전종목_WICS_오늘날짜.xlsx`로 내려받습니다."
    )

    now_kst = datetime.now(KST).replace(tzinfo=None)
    today_str = now_kst.strftime("%Y%m%d")
    default_date = datetime.strptime(_get_latest_business_date(now_kst), "%Y%m%d").date()

    c1, c2 = st.columns([2, 1])
    with c1:
        base_date = st.date_input("WiseIndex 기준일", value=default_date, max_value=now_kst.date(), key="wise_dt_v2")
    with c2:
        st.write("")
        st.write("")
        refresh_btn = st.button("🔄 WiseIndex API 동기화", use_container_width=True)

    u1, u2 = st.columns(2)
    with u1:
        uploaded = st.file_uploader("기본 전종목 엑셀/CSV 업로드", type=["xlsx", "xls", "csv"], key="wise_base_v2")
    with u2:
        master_file = st.file_uploader(
            "선택: WICS 중·소분류 마스터 파일 (종목코드, 대분류, 중분류, 소분류)",
            type=["xlsx", "xls", "csv"],
            key="wise_master_v2",
        )

    o1, o2 = st.columns(2)
    with o1:
        prefer_raw_sector = st.checkbox("대분류에 업로드 원본 섹터(D열) 우선 사용", value=False)
    with o2:
        blank_as_unconfirmed = st.checkbox("미수집 항목을 '미확인'으로 표시(해제 시 빈칸)", value=False)

    base_date_str = base_date.strftime("%Y%m%d")
    if refresh_btn or "wise_map_v2" not in st.session_state or st.session_state.get("wise_dt_cache_v2") != base_date_str:
        with st.spinner("WiseIndex API 조회 중..."):
            wise_map, used_info = fetch_wiseindex_all_map(base_date_str)
            st.session_state["wise_map_v2"] = wise_map
            st.session_state["wise_dt_cache_v2"] = base_date_str
            st.session_state["wise_used_v2"] = used_info
    else:
        wise_map = st.session_state.get("wise_map_v2", {})
        used_info = st.session_state.get("wise_used_v2", "")

    st.caption(f"• WiseIndex 기준일: {used_info} | 매핑 종목 수: {len(wise_map):,}개")

    if uploaded is None:
        st.info("기본 전종목 엑셀/CSV를 업로드해 주세요.")
        return

    df_base = _read_uploaded_base_excel(uploaded)
    if df_base.empty:
        st.error("업로드 파일에서 종목 데이터를 읽지 못했습니다.")
        return

    master_map = _read_master_map(master_file) if master_file is not None else {}
    df_result = merge_wics_data(df_base, wise_map, master_map, prefer_raw_sector, blank_as_unconfirmed)

    excel_filename = f"전종목_WICS_{today_str}.xlsx"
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
