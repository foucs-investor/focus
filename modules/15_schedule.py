# 15_schedule.py
from datetime import datetime, date
from io import BytesIO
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


def _format_raw_month_value(val) -> str:
    """엑셀에 입력된 '월' 값을 임의 가공 없이 원본 형태(월 또는 월.일 등)로 유지"""
    if val is None or pd.isna(val):
        return ""

    if isinstance(val, (datetime, date, pd.Timestamp)):
        return f"{val.month}.{val.day}"

    if isinstance(val, int):
        return str(val)

    if isinstance(val, float):
        # 엑셀에서 3.15가 float로 읽히는 경우 소수점 유지, 정수 형태(3.0)만 정수 문자열로
        if val.is_integer():
            return str(int(val))
        return format(val, "g")

    return str(val).strip()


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

    # '월'은 엑셀에 있는 그대로(월 또는 월.일 등) 표기
    out["월"] = out["월"].apply(_format_raw_month_value)

    # 년도 및 텍스트 컬럼 정리
    for col in ["년도", "내용", "상세내용", "산업/기업"]:
        out[col] = out[col].fillna("").astype(str).str.strip()
        if col == "년도":
            out[col] = out[col].str.replace(r"\.0$", "", regex=True)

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
    excel_dict = pd.read_excel(BytesIO(file_bytes), sheet_name=None)
    result: dict[str, pd.DataFrame] = {}
    for sheet_name, raw_df in excel_dict.items():
        result[str(sheet_name)] = _normalize_schedule_df(raw_df)
    return result


def _month_sort_key(val: str) -> tuple:
    """월/월.일 문자열 정렬 키"""
    s = (val or "").strip()
    nums = [int(n) for n in re.findall(r"\d+", s)]
    if nums:
        return (0, nums, s)
    return (1, [], s)


def _get_month_options(df: pd.DataFrame) -> list[str]:
    """시트 데이터에 존재하는 '월' 값을 엑셀 표기 그대로 수집"""
    seen: list[str] = []
    for val in df["월"].fillna("").astype(str):
        v = val.strip()
        if v and v not in seen:
            seen.append(v)

    ordered = sorted(seen, key=_month_sort_key)
    return ["전체"] + ordered


def _filter_schedule_df(df: pd.DataFrame, selected_month: str, search_query: str) -> pd.DataFrame:
    """선택한 월 및 검색어 기준으로 일정 필터링"""
    if df.empty:
        return df

    filtered = df.copy()

    if selected_month and selected_month != "전체":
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
