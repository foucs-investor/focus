from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
import io
import re
import time
from zoneinfo import ZoneInfo

import pandas as pd
import requests
import streamlit as st

MENU_NAME = "전종목 WICS"
KST = ZoneInfo("Asia/Seoul")

# WICS 대분류(섹터) 10개 코드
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


def _wiseindex_get_json(url: str) -> dict | list | None:
    try:
        resp = requests.get(url, headers=HEADERS, timeout=15)
        if resp.status_code != 200:
            return None
        return resp.json()
    except Exception:
        return None


@st.cache_data(ttl=3600 * 6, show_spinner=False)
def _fetch_wiseindex_index_meta(date_str: str) -> dict[str, dict]:
    """
    WiseIndex GetIndexList API에서 WICS 지수 코드(IDX_CD)와 명칭(IDX_NM_KOR/SEC_NM_KOR) 메타를 수집합니다.
    """
    meta: dict[str, dict] = {}
    url = f"https://www.wiseindex.com/Index/GetIndexList?dt={date_str}&sec_cd=ALL"
    data = _wiseindex_get_json(url)
    if not isinstance(data, dict):
        return meta

    rows = data.get("list") or data.get("idxList") or []
    if not isinstance(rows, list):
        return meta

    for r in rows:
        if not isinstance(r, dict):
            continue
        idx_cd = str(r.get("IDX_CD") or r.get("SEC_CD") or "").strip()
        if not idx_cd:
            continue
        name = str(r.get("IDX_NM_KOR") or r.get("SEC_NM_KOR") or r.get("IDX_NM") or "").strip()
        sec_cd = str(r.get("SEC_CD") or idx_cd[:3]).strip()
        meta[idx_cd] = {"name": name, "sec_cd": sec_cd}
    return meta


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


def _extract_categories_from_item(it: dict, sec_cd: str, sec_fallback: str, idx_meta: dict[str, dict]) -> tuple[str, str, str]:
    """
    WiseIndex GetIndexComponets 응답 항목에서 (대분류, 중분류, 소분류)를 추출합니다.
    응답 필드가 환경/시점별로 다를 수 있어 다중 키 및 지수 메타 매핑을 지원합니다.
    """
    large_cat = str(
        it.get("SEC_NM_KOR")
        or it.get("SEC_NM")
        or sec_fallback
        or ""
    ).strip().replace("WICS ", "")

    mid_cat = str(
        it.get("MID_NM_KOR")
        or it.get("IDX_GRP_NM")
        or it.get("SUB_SEC_NM_KOR")
        or ""
    ).strip()

    small_cat = str(
        it.get("IND_NM_KOR")
        or it.get("WICS_NM_KOR")
        or it.get("IDX_NM_KOR")
        or ""
    ).strip()

    # IDX_CD가 포함된 경우 메타 테이블에서 중/소분류 보완
    idx_cd = str(it.get("IDX_CD") or "").strip()
    if idx_cd and idx_cd in idx_meta:
        meta_name = idx_meta[idx_cd]["name"].replace("WICS ", "").strip()
        if len(idx_cd) == 4 and not mid_cat:
            mid_cat = meta_name
        elif len(idx_cd) >= 6 and not small_cat:
            small_cat = meta_name

    # 중분류/소분류가 비어 있으면 대분류와 동일하게 두지 않고 '미확인'으로 구분
    if small_cat == large_cat and not mid_cat:
        small_cat = ""

    return large_cat or "미확인", mid_cat or "미확인", small_cat or (mid_cat if mid_cat else "미확인")


@st.cache_data(ttl=3600 * 6, show_spinner=False)
def fetch_wiseindex_all_map(base_date_str: str) -> tuple[dict[str, dict], str]:
    """
    WiseIndex API만으로 전종목 WICS 매핑 딕셔너리({종목코드: {...}})를 생성합니다.
    """
    used_date = _resolve_wiseindex_date(base_date_str)
    if not used_date:
        return {}, f"{base_date_str} 이전 7영업일 이내 WiseIndex 응답 없음"

    idx_meta = _fetch_wiseindex_index_meta(used_date)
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
                large_cat, mid_cat, small_cat = _extract_categories_from_item(it, sec_cd, sec_name, idx_meta)

                if code not in mapping:
                    mapping[code] = {
                        "종목명": name,
                        "시장구분": mkt,
                        "대분류": large_cat,
                        "중분류": mid_cat,
                        "소분류": small_cat,
                    }
                else:
                    cur = mapping[code]
                    if cur["시장구분"] == "기타" and mkt != "기타":
                        cur["시장구분"] = mkt
                    if cur["중분류"] == "미확인" and mid_cat != "미확인":
                        cur["중분류"] = mid_cat
                    if cur["소분류"] == "미확인" and small_cat != "미확인":
                        cur["소분류"] = small_cat

    return mapping, used_date


def _read_uploaded_base_excel(uploaded_file) -> pd.DataFrame:
    name = uploaded_file.name.lower()
    if name.endswith(".csv"):
        df = pd.read_csv(uploaded_file, dtype=str)
    else:
        df = pd.read_excel(uploaded_file, dtype=str)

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

    out = out[out["종목코드"] != ""].drop_duplicates(subset=["종목코드"], keep="first").reset_index(drop=True)
    return out


def merge_with_wiseindex(df_base: pd.DataFrame, wise_map: dict[str, dict]) -> pd.DataFrame:
    large_list, mid_list, small_list, mkt_list, name_list = [], [], [], [], []

    for _, row in df_base.iterrows():
        code = row["종목코드"]
        info = wise_map.get(code, {})

        base_name = str(row.get("종목명", "")).strip()
        final_name = base_name or str(info.get("종목명", "")).strip()

        base_mkt = _normalize_market(row.get("시장구분", ""))
        wise_mkt = _normalize_market(info.get("시장구분", ""))
        final_mkt = base_mkt if base_mkt not in ("", "기타") else (wise_mkt or "기타")

        wise_large = str(info.get("대분류", "")).strip()
        fallback_sector = str(row.get("원본_섹터", "")).strip()
        final_large = wise_large if wise_large and wise_large != "미확인" else (fallback_sector or "미확인")

        final_mid = str(info.get("중분류", "")).strip() or "미확인"
        final_small = str(info.get("소분류", "")).strip() or "미확인"

        name_list.append(final_name)
        mkt_list.append(final_mkt)
        large_list.append(final_large)
        mid_list.append(final_mid)
        small_list.append(final_small)

    out = pd.DataFrame(
        {
            "종목코드": df_base["종목코드"],
            "종목명": name_list,
            "시장구분": mkt_list,
            "대분류": large_list,
            "중분류": mid_list,
            "소분류": small_list,
        }
    )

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

        for r in range(2, ws.max_row + 1):
            ws.cell(row=r, column=1).number_format = "@"

        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions

    output.seek(0)
    return output


def render():
    st.title(f"🏷️ {MENU_NAME}")
    st.caption(
        "**WiseIndex API**(`GetIndexList`, `GetIndexComponets`)만으로 전종목 WICS 분류를 조회해 "
        "업로드한 기본 엑셀의 **3열(C열) 이후에 대분류 · 중분류 · 소분류**를 반영하고 "
        "`전종목_WICS_오늘날짜.xlsx`로 다운로드합니다."
    )

    now_kst = datetime.now(KST).replace(tzinfo=None)
    today_str = now_kst.strftime("%Y%m%d")
    default_date = datetime.strptime(_get_latest_business_date(now_kst), "%Y%m%d").date()

    c1, c2 = st.columns([2, 1])
    with c1:
        base_date = st.date_input("WiseIndex 기준일", value=default_date, max_value=now_kst.date(), key="wise_dt")
    with c2:
        st.write("")
        st.write("")
        refresh_btn = st.button("🔄 WiseIndex API 동기화", use_container_width=True)

    uploaded = st.file_uploader(
        "기본 전종목 엑셀/CSV 업로드 (A: 종목코드, B: 종목명, C: 시장구분, D: 섹터)",
        type=["xlsx", "xls", "csv"],
        key="wise_upload_file",
    )

    base_date_str = base_date.strftime("%Y%m%d")
    if refresh_btn or "wise_map_cache" not in st.session_state or st.session_state.get("wise_map_dt") != base_date_str:
        with st.spinner("WiseIndex API에서 WICS 전종목 데이터를 조회 중입니다..."):
            wise_map, used_info = fetch_wiseindex_all_map(base_date_str)
            st.session_state["wise_map_cache"] = wise_map
            st.session_state["wise_map_dt"] = base_date_str
            st.session_state["wise_used_info"] = used_info
    else:
        wise_map = st.session_state.get("wise_map_cache", {})
        used_info = st.session_state.get("wise_used_info", "")

    st.caption(f"• WiseIndex 기준일: {used_info} | 매핑 종목 수: {len(wise_map):,}개")

    if uploaded is None:
        st.info("기본 전종목 엑셀(.xlsx) 또는 CSV 파일을 업로드하면 WiseIndex API 기준으로 대·중·소분류를 매핑합니다.")
        return

    df_base = _read_uploaded_base_excel(uploaded)
    if df_base.empty:
        st.error("업로드한 파일에서 종목 데이터를 읽지 못했습니다.")
        return

    df_result = merge_with_wiseindex(df_base, wise_map)
    excel_filename = f"전종목_WICS_{today_str}.xlsx"

    m1, m2, m3 = st.columns(3)
    m1.metric("전체 종목수", f"{len(df_result):,}개")
    m2.metric("WiseIndex 매칭", f"{df_result['종목코드'].isin(wise_map.keys()).sum():,}개")
    m3.metric("중분류 확정", f"{(df_result['중분류'] != '미확인').sum():,}개")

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
