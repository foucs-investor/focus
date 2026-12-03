# 15_schedule.py
from datetime import datetime
import re
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

MENU_NAME = "주요 일정"
KST = ZoneInfo("Asia/Seoul")

TARGET_COLUMNS = ["년도", "월", "내용", "상세내용", "산업/기업", "근거"]
URL_PATTERN = re.compile(r"https?://[^\s<>\"']+")


def _extract_first_url(value) -> str | None:
    """값에서 첫 번째 http/https URL 추출"""
    if value is None or pd.isna(value):
        return None
    text = str(value).strip()
    if not text:
        return None
    match = URL_PATTERN.search(text)
    if not match:
        return None
    return match.group(0).rstrip(".,);]")


def _normalize_schedule_df(raw_df: pd.DataFrame) -> pd.DataFrame:
    """
    1행 1열부터 ['년도', '월', '내용', '상세내용', '산업/기업', '근거'] 컬럼 구조로 정규화
    """
    if raw_df is None or raw_df.empty:
        return pd.DataFrame(columns=TARGET_COLUMNS)

    df = raw_df.dropna(how="all").reset_index(drop=True).copy()
    if df.empty:
        return pd.DataFrame(columns=TARGET_COLUMNS)

    # 현재 컬럼명이 이미 TARGET_COLUMNS에 해당하는지 확인
    current_cols = [str(c).strip() for c in df.columns]
    matched_count = sum(1 for c in current_cols if c in TARGET_COLUMNS)

    if matched_count >= 3:
        col_map = {str(c).strip(): c for c in df.columns}
        out = pd.DataFrame()
        for target_col in TARGET_COLUMNS:
            src_col = col_map.get(target_col)
            out[target_col] = df[src_col] if src_col is not None else ""
    else:
        # 1행 1열부터 순서대로 6개 컬럼에 매핑 (행 0이 헤더처럼 들어온 경우 처리)
        first_row_vals = [str(v).strip() for v in df.iloc[0, : len(TARGET_COLUMNS)]]
        has_header_in_row0 = sum(1 for v in first_row_vals if v in TARGET_COLUMNS) >= 2
        data_df = df.iloc[1:].reset_index(drop=True) if has_header_in_row0 else df

        out = pd.DataFrame()
        for idx, target_col in enumerate(TARGET_COLUMNS):
            if idx < len(data_df.columns):
                out[target_col] = data_df.iloc[:, idx]
            else:
                out[target_col] = ""

    # 완전히 비어 있는 일정 행 제거
    non_empty_mask = pd.Series(False, index=out.index)
    for col in TARGET_COLUMNS:
        s = out[col].fillna("").astype(str).str.strip()
        non_empty_mask = non_empty_mask | (s != "")
    out = out[non_empty_mask].reset_index(drop=True)

    # 년도 / 월 문자열 정리
    for col in ["년도", "월", "내용", "상세내용", "산업/기업"]:
        out[col] = out[col].fillna("").astype(str).str.strip()
        if col == "년도":
            out[col] = out[col].str.replace(r"\.0$", "", regex=True)

    # '월' 값 정규화 (예: "1", "01", "1월" -> "1월")
    def _clean_month(val: str) -> str:
        v = (val or "").strip()
        if not v:
            return ""
        v_clean = re.sub(r"\.0$", "", v)
        m = re.search(r"(\d{1,2})", v_clean)
        if m:
            month_num = int(m.group(1))
            if 1 <= month_num <= 12:
                return f"{month_num}월"
        return v_clean

    out["월"] = out["월"].apply(_clean_month)

    # '근거'는 URL이 있으면 클릭 가능한 링크 문자열로 정리
    def _clean_evidence(val) -> str:
        if val is None or pd.isna(val):
            return ""
        text = str(val).strip()
        url = _extract_first_url(text)
        return url if url else text

    out["근거"] = out["근거"].apply(_clean_evidence)
    return out[TARGET_COLUMNS]


@st.cache_data(show_spinner=False)
def _load_schedule_sheets(file_bytes: bytes) -> dict[str, pd.DataFrame]:
    """업로드된 엑셀 바이트로부터 시트별 일정 DataFrame 로드"""
    from io import BytesIO

    excel_dict = pd.read_excel(BytesIO(file_bytes), sheet_name=None)
    result: dict[str, pd.DataFrame] = {}
    for sheet_name, raw_df in excel_dict.items():
        result[str(sheet_name)] = _normalize_schedule_df(raw_df)
    return result


def _get_month_options(df: pd.DataFrame) -> list[str]:
    """시트 데이터에 존재하는 월 목록을 1월~12월 순으로 반환"""
    months_present: set[int] = set()
    extra_months: list[str] = []

    for val in df["월"].fillna("").astype(str):
        v = val.strip()
        if not v:
            continue
        m = re.search(r"(\d{1,2})", v)
        if m:
            num = int(m.group(1))
            if 1 <= num <= 12:
                months_present.add(num)
                continue
        if v not in extra_months:
            extra_months.append(v)

    ordered = [f"{n}월" for n in sorted(months_present)] + extra_months
    return ["전체"] + ordered


def _filter_schedule_df(df: pd.DataFrame, selected_month: str, search_query: str) -> pd.DataFrame:
    """선택한 월 및 검색어 기준으로 일정 필터링"""
    if df.empty:
        return df

    filtered = df.copy()

    if selected_month and selected_month != "전체":
        sel_num_match = re.search(r"(\d{1,2})", selected_month)
        if sel_num_match:
            target_m = f"{int(sel_num_match.group(1))}월"
            filtered = filtered[filtered["월"].astype(str).str.strip() == target_m]
        else:
            filtered = filtered[filtered["월"].astype(str).str.strip() == selected_month.strip()]

    q = (search_query or "").strip().lower()
    if q:
        mask = pd.Series(False, index=filtered.index)
        for col in TARGET_COLUMNS:
            col_s = filtered[col].fillna("").astype(str).str.lower()
            mask = mask | col_s.str.contains(q, na=False, regex=False)
        filtered = filtered[mask]

    return filtered.reset_index(drop=True)


def render():
    now = datetime.now(KST)
    run_timestamp = now.strftime("%Y-%m-%d %H:%M:%S (KST)")

    st.markdown("## 📅 주요 일정")
    st.caption(
        f"컬럼: `년도` · `월` · `내용` · `상세내용` · `산업/기업` · `근거(링크)` | 조회 시각: {run_timestamp}"
    )

    uploaded_file = st.file_uploader(
        "일정 엑셀 파일 업로드 (.xlsx, .xls)",
        type=["xlsx", "xls"],
        key="schedule_excel_uploader",
    )

    if uploaded_file is None:
        st.info("일정 엑셀 파일(`.xlsx` 또는 `.xls`)을 업로드해 주세요.")
        return

    try:
        sheets = _load_schedule_sheets(uploaded_file.getvalue())
    except Exception as e:
        st.error(f"엑셀 파일을 읽는 중 오류가 발생했습니다: {e}")
        return

    if not sheets:
        st.warning("업로드된 엑셀 파일에 읽을 수 있는 시트가 없습니다.")
        return

    sheet_names = list(sheets.keys())
    col_sheet, col_month, col_search = st.columns([3.5, 2.5, 4.0])

    with col_sheet:
        selected_sheet = st.selectbox(
            "확인할 시트 선택",
            options=sheet_names,
            index=0,
            key="schedule_selected_sheet",
        )

    df_sheet = sheets[selected_sheet]
    month_options = _get_month_options(df_sheet)

    with col_month:
        selected_month = st.selectbox(
            "월 선택",
            options=month_options,
            index=0,
            key="schedule_selected_month",
        )

    with col_search:
        search_query = st.text_input(
            "일정 검색 (내용, 상세내용, 산업/기업, 근거 등)",
            value="",
            placeholder="검색어를 입력하세요...",
            key="schedule_search_query",
        )

    if df_sheet.empty:
        st.warning(f"'{selected_sheet}' 시트에 표시할 일정 데이터가 없습니다.")
        return

    filtered_df = _filter_schedule_df(df_sheet, selected_month, search_query)

    m1, m2, m3 = st.columns(3)
    with m1:
        st.metric("파일명", uploaded_file.name)
    with m2:
        st.metric("선택 월", selected_month)
    with m3:
        st.metric("조회된 일정", f"{len(filtered_df):,}건 (시트 전체 {len(df_sheet):,}건)")

    st.markdown(f"### 📋 '{selected_sheet}' 주요 일정 ({selected_month})")
    if filtered_df.empty:
        st.info("선택한 월 및 검색 조건에 일치하는 일정이 없습니다.")
        return

    st.dataframe(
        filtered_df,
        use_container_width=True,
        hide_index=True,
        column_config={
            "년도": st.column_config.TextColumn("년도", width="small"),
            "월": st.column_config.TextColumn("월", width="small"),
            "내용": st.column_config.TextColumn("내용", width="medium"),
            "상세내용": st.column_config.TextColumn("상세내용", width="large"),
            "산업/기업": st.column_config.TextColumn("산업/기업", width="medium"),
            "근거": st.column_config.LinkColumn("근거", display_text="링크 열기", width="medium"),
        },
    )
