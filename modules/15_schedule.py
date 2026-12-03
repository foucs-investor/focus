# 15_schedule.py
from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

MENU_NAME = "주요 일정"
KST = ZoneInfo("Asia/Seoul")


def _read_excel_sheets(uploaded_file) -> dict[str, pd.DataFrame]:
    """업로드된 엑셀 파일의 모든 시트를 DataFrame 딕셔너리로 로드"""
    uploaded_file.seek(0)
    excel_dict = pd.read_excel(uploaded_file, sheet_name=None)
    cleaned: dict[str, pd.DataFrame] = {}
    for sheet_name, df in excel_dict.items():
        if isinstance(df, pd.DataFrame):
            # 완전히 비어 있는 행/열 제거
            temp = df.dropna(how="all").dropna(axis=1, how="all").copy()
            cleaned[str(sheet_name)] = temp.reset_index(drop=True)
    return cleaned


def _detect_date_columns(df: pd.DataFrame) -> list[str]:
    """날짜/일정 관련 컬럼 후보 자동 탐지"""
    date_cols: list[str] = []
    keywords = ("일", "날짜", "일자", "일정", "기간", "date", "time", "when", "due")

    for col in df.columns:
        col_str = str(col).strip()
        low_col = col_str.lower()

        if pd.api.types.is_datetime64_any_dtype(df[col]):
            date_cols.append(col_str)
            continue

        if any(k in low_col for k in keywords):
            parsed = pd.to_datetime(df[col], errors="coerce")
            if parsed.notna().sum() >= max(1, int(len(df) * 0.3)):
                date_cols.append(col_str)

    return date_cols


def _filter_dataframe(df: pd.DataFrame, search_query: str) -> pd.DataFrame:
    """검색어가 포함된 행 필터링"""
    q = (search_query or "").strip().lower()
    if not q or df.empty:
        return df

    mask = pd.Series(False, index=df.index)
    for col in df.columns:
        col_text = df[col].fillna("").astype(str).str.lower()
        mask = mask | col_text.str.contains(q, na=False, regex=False)
    return df[mask].reset_index(drop=True)


def _format_display_df(df: pd.DataFrame) -> pd.DataFrame:
    """화면 표시용 DataFrame 정리 (Timestamp 가독성 개선)"""
    out = df.copy()
    for col in out.columns:
        if pd.api.types.is_datetime64_any_dtype(out[col]):
            out[col] = out[col].dt.strftime("%Y-%m-%d").fillna("")
    return out


def render():
    now = datetime.now(KST)
    run_timestamp = now.strftime("%Y-%m-%d %H:%M:%S (KST)")

    st.markdown("## 📅 주요 일정")
    st.caption(f"엑셀 파일(.xlsx, .xls)을 업로드하여 시트별 일정 내용을 확인하세요 | 조회 시각: {run_timestamp}")

    uploaded_file = st.file_uploader(
        "일정 엑셀 파일 업로드 (.xlsx, .xls)",
        type=["xlsx", "xls"],
        key="schedule_excel_uploader",
    )

    if uploaded_file is None:
        st.info("상단에서 일정이 담긴 엑셀 파일(`.xlsx` 또는 `.xls`)을 업로드해 주세요.")
        return

    try:
        sheets = _read_excel_sheets(uploaded_file)
    except Exception as e:
        st.error(f"엑셀 파일을 읽는 중 오류가 발생했습니다: {e}")
        return

    if not sheets:
        st.warning("업로드된 엑셀 파일에 읽을 수 있는 시트가 없습니다.")
        return

    sheet_names = list(sheets.keys())
    col_sheet, col_search = st.columns([4, 6])

    with col_sheet:
        selected_sheet = st.selectbox(
            "확인할 시트 선택",
            options=sheet_names,
            index=0,
            key="schedule_selected_sheet",
        )

    with col_search:
        search_query = st.text_input(
            "일정 검색 (키워드, 장소, 메모 등)",
            value="",
            placeholder="검색어를 입력하세요...",
            key="schedule_search_query",
        )

    df_sheet = sheets[selected_sheet]
    if df_sheet.empty:
        st.warning(f"'{selected_sheet}' 시트에 표시할 데이터가 없습니다.")
        return

    filtered_df = _filter_dataframe(df_sheet, search_query)

    # 요약 지표
    m1, m2, m3 = st.columns(3)
    with m1:
        st.metric("파일명", uploaded_file.name)
    with m2:
        st.metric("선택 시트 행 수", f"{len(filtered_df):,}건 (전체 {len(df_sheet):,}건)")
    with m3:
        st.metric("컬럼 수", f"{len(df_sheet.columns):,}개")

    date_cols = _detect_date_columns(df_sheet)
    if date_cols:
        st.caption(f"감지된 날짜/일정 컬럼: `{', '.join(date_cols)}`")

    st.markdown(f"### 📋 '{selected_sheet}' 일정 목록")
    if filtered_df.empty:
        st.info("검색 조건에 일치하는 일정이 없습니다.")
    else:
        display_df = _format_display_df(filtered_df)
        st.dataframe(display_df, use_container_width=True, hide_index=True)
