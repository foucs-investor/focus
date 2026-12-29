from datetime import datetime, timedelta
import io
import time
from zoneinfo import ZoneInfo

import pandas as pd
import requests
import streamlit as st

# ==============================================================================
# 1. 메뉴명 및 기본 설정
# ==============================================================================
MENU_NAME = "전종목 WICS"
KST = ZoneInfo("Asia/Seoul")

# WICS 대분류(섹터) 10개 코드 (FnGuide / WiseIndex 표준)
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


# ==============================================================================
# 2. 데이터 수집 함수 (WiseIndex / FnGuide WICS JSON API)
# ==============================================================================
def _get_latest_business_date(dt: datetime | None = None) -> str:
    """주말을 피한 최근 기준일(YYYYMMDD)을 반환합니다."""
    cur = dt or datetime.now(KST).replace(tzinfo=None)
    # 월요일 오전 장 시작 전이면 지난 금요일 기준
    while cur.weekday() >= 5:
        cur -= timedelta(days=1)
    return cur.strftime("%Y%m%d")


def _fetch_wiseindex_components(sec_cd: str, date_str: str) -> list[dict]:
    """
    WiseIndex GetIndexComponets API에서 특정 WICS 섹터(G10~G55)의 구성종목 목록을 조회합니다.
    응답 컬럼: CMP_CD(종목코드), CMP_KOR(종목명), MKT_TYP/MKT_NM(시장구분),
              SEC_NM_KOR(대분류), IDX_NM_KOR/IND_NM_KOR(중분류/소분류) 등
    """
    url = (
        f"https://www.wiseindex.com/Index/GetIndexComponets"
        f"?ceil_yn=0&dt={date_str}&sec_cd={sec_cd}"
    )
    resp = requests.get(url, headers=HEADERS, timeout=15)
    if resp.status_code != 200:
        return []
    data = resp.json()
    if isinstance(data, dict):
        items = data.get("list") or []
        if isinstance(items, list):
            return items
    return []


@st.cache_data(ttl=3600 * 6, show_spinner=False)
def fetch_all_wics_dataframe(base_date_str: str) -> tuple[pd.DataFrame, str]:
    """
    10개 WICS 대분류(G10~G55) 전종목을 일괄 수집해
    [종목코드, 종목명, 시장구분, 대분류, 중분류, 소분류] 컬럼의 DataFrame으로 반환합니다.
    휴일 등으로 데이터가 비면 최대 7일 이전까지 기준일을 하루씩 당겨 재시도합니다.
    """
    target_dt = datetime.strptime(base_date_str, "%Y%m%d")
    used_date_str = base_date_str
    all_rows: list[dict] = []

    for offset in range(0, 8):
        try_dt = target_dt - timedelta(days=offset)
        if try_dt.weekday() >= 5:
            continue
        try_str = try_dt.strftime("%Y%m%d")
        test_rows = _fetch_wiseindex_components("G45", try_str)  # IT 섹터로 유효 영업일 확인
        if test_rows:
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
                if not code or not name:
                    continue

                mkt_raw = str(it.get("MKT_NM") or it.get("MKT_TYP") or "").strip()
                if mkt_raw in ("1", "KOSPI", "유가증권", "코스피"):
                    mkt = "KOSPI"
                elif mkt_raw in ("2", "KOSDAQ", "코스닥"):
                    mkt = "KOSDAQ"
                else:
                    mkt = mkt_raw or "기타"

                large_cat = str(it.get("SEC_NM_KOR") or sec_fallback_name).strip()
                mid_cat = str(it.get("IDX_NM_KOR") or it.get("MID_NM_KOR") or "").strip()
                small_cat = str(it.get("IND_NM_KOR") or it.get("WICS_NM_KOR") or mid_cat).strip()

                all_rows.append(
                    {
                        "종목코드": code,
                        "종목명": name,
                        "시장구분": mkt,
                        "대분류": large_cat,
                        "중분류": mid_cat,
                        "소분류": small_cat,
                    }
                )
            time.sleep(0.15)
        except Exception:
            continue

    if not all_rows:
        return pd.DataFrame(), f"기준일 {used_date_str} WICS 종목 수집 결과가 비어 있습니다."

    df = pd.DataFrame(all_rows)
    df = df.drop_duplicates(subset=["종목코드"], keep="first")
    df = df.sort_values(by=["시장구분", "대분류", "중분류", "종목코드"]).reset_index(drop=True)
    return df, used_date_str


# ==============================================================================
# 3. 엑셀 변환 함수 (openpyxl 스타일 적용)
# ==============================================================================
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

        col_widths = {
            "A": 12,  # 종목코드
            "B": 26,  # 종목명
            "C": 12,  # 시장구분
            "D": 18,  # 대분류
            "E": 22,  # 중분류
            "F": 24,  # 소분류
        }
        for col_letter, width in col_widths.items():
            ws.column_dimensions[col_letter].width = width

        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions

    output.seek(0)
    return output


# ==============================================================================
# 4. Streamlit 화면 렌더링
# ==============================================================================
def render():
    st.title(f"🏷️ {MENU_NAME}")
    st.caption(
        "에프앤가이드(WiseIndex) WICS(WISE Industry Classification Standard) 전종목 업종 분류 데이터를 "
        "일괄 수집하여 **종목코드 · 종목명 · 시장구분 · 대분류 · 중분류 · 소분류**로 제공합니다."
    )

    now_kst = datetime.now(KST).replace(tzinfo=None)
    today_str = now_kst.strftime("%Y%m%d")
    default_date = datetime.strptime(_get_latest_business_date(now_kst), "%Y%m%d").date()

    with st.expander("⚙️ 수집 기준일 및 필터 설정", expanded=True):
        c1, c2 = st.columns([2, 1])
        with c1:
            base_date = st.date_input("기준일 (휴일 선택 시 직전 영업일 자동 탐색)", value=default_date, max_value=now_kst.date())
        with c2:
            st.write("")
            st.write("")
            fetch_btn = st.button("🔄 WICS 전종목 수집 실행", type="primary", use_container_width=True)

    base_date_str = base_date.strftime("%Y%m%d")

    if fetch_btn or "wics_all_df" not in st.session_state:
        with st.spinner("WiseIndex(FnGuide) WICS 전종목 업종 분류 데이터를 수집 중입니다..."):
            df_wics, used_info = fetch_all_wics_dataframe(base_date_str)
            st.session_state["wics_all_df"] = df_wics
            st.session_state["wics_used_info"] = used_info
    else:
        df_wics = st.session_state.get("wics_all_df", pd.DataFrame())
        used_info = st.session_state.get("wics_used_info", "")

    if df_wics is None or df_wics.empty:
        st.error(f"데이터 수집에 실패했습니다. ({used_info})")
        st.info("네트워크 또는 WiseIndex 서버 응답 상태를 확인한 뒤 다시 실행해 주세요.")
        return

    # 필터 UI
    f1, f2, f3 = st.columns(3)
    with f1:
        markets = ["전체"] + sorted(df_wics["시장구분"].dropna().unique().tolist())
        sel_market = st.selectbox("시장구분", markets, index=0)
    with f2:
        large_cats = ["전체"] + sorted(df_wics["대분류"].dropna().unique().tolist())
        sel_large = st.selectbox("대분류", large_cats, index=0)
    with f3:
        keyword = st.text_input("종목코드 / 종목명 / 분류 검색", placeholder="예: 삼성전자, 반도체")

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

    # 요약 지표
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("적용 기준일", used_info)
    m2.metric("전체 수집 종목수", f"{len(df_wics):,}개")
    m3.metric("필터 결과 종목수", f"{len(filtered):,}개")
    m4.metric("대분류 수", f"{filtered['대분류'].nunique():,}개")

    # 엑셀 다운로드 (파일명: 전종목_WICS_오늘날짜.XLSX)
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
