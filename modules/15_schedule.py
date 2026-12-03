from __future__ import annotations

import io
import re
from typing import Optional

import openpyxl
import pandas as pd
import streamlit as st

MENU_NAME = "주요 일정"


def _extract_sheet_with_links(file_bytes: bytes, sheet_name: str) -> pd.DataFrame:
    """openpyxl로 셀 값과 하이퍼링크 URL을 함께 추출하여 DataFrame으로 반환합니다."""
    wb = openpyxl.load_workbook(io.BytesIO(file_bytes), data_only=True)
    ws = wb[sheet_name]

    rows_data: list[list[object]] = []
    for row in ws.iter_rows(values_only=False):
        row_values: list[object] = []
        for cell in row:
            val = cell.value
            if cell.hyperlink and cell.hyperlink.target:
                target = str(cell.hyperlink.target).strip()
                if val is None or str(val).strip() == "":
                    val = target
                elif target not in str(val):
                    val = target
            row_values.append(val)
        rows_data.append(row_values)

    wb.close()

    if not rows_data:
        return pd.DataFrame()

    raw_df = pd.DataFrame(rows_data)
    # 완전히 비어있는 행/열 제거
    raw_df = raw_df.dropna(how="all").dropna(axis=1, how="all").reset_index(drop=True)
    if raw_df.empty:
        return pd.DataFrame()

    # 상단 제목 배너 행이 있는 경우(예: 1행 병합 제목, 2행 컬럼 헤더)를 자동 감지
    header_keywords = {"년도", "시기", "날짜", "일정", "관련종목", "업종", "내용", "비고", "근거"}
    header_row_idx = 0
    for idx in range(min(4, len(raw_df))):
        row_str_set = {str(x).strip() for x in raw_df.iloc[idx].dropna()}
        if any(any(hk in cell_text for hk in header_keywords) for cell_text in row_str_set):
            header_row_idx = idx
            break

    headers = [
        str(col).strip() if col is not None and str(col).strip() != "" else f"컬럼_{i + 1}"
        for i, col in enumerate(raw_df.iloc[header_row_idx])
    ]
    df = raw_df.iloc[header_row_idx + 1 :].copy()
    df.columns = headers
    df = df.dropna(how="all").reset_index(drop=True)

    # 문자열 컬럼 정리
    for col in df.columns:
        if df[col].dtype == object:
            df[col] = df[col].apply(lambda x: x.strip() if isinstance(x, str) else x)

    return df


def _detect_month(row: pd.Series) -> str:
    """'시기' 또는 '날짜' 관련 컬럼에서 월(1월~12월)을 추출합니다."""
    candidate_cols = [c for c in row.index if any(k in str(c) for k in ("시기", "날짜", "일자", "월"))]
    search_texts = [str(row[c]) for c in candidate_cols if pd.notna(row[c])]
    if not search_texts:
        search_texts = [str(v) for v in row.values if pd.notna(v)]

    combined = " ".join(search_texts)
    m = re.search(r"(1[0-2]|[1-9])\s*월", combined)
    if m:
        return f"{int(m.group(1))}월"
    return "기타"


def render_page() -> None:
    st.set_page_config(page_title=MENU_NAME, layout="wide")
    st.title(f"📅 {MENU_NAME}")
    st.caption("엑셀 파일(.xlsx, .xls)을 업로드하여 월별·종목별·산업별 주요 일정을 조회하고 필터링할 수 있습니다.")

    uploaded_file = st.file_uploader(
        "일정 엑셀 파일 업로드",
        type=["xlsx", "xls"],
        help="26년 또는 27년 주요일정 엑셀 파일을 선택하세요.",
    )

    if uploaded_file is None:
        st.info("👆 상단에서 엑셀 파일(`.xlsx` 또는 `.xls`)을 업로드하면 일정 데이터가 화면에 표시됩니다.")
        return

    file_bytes = uploaded_file.getvalue()

    try:
        excel_file = pd.ExcelFile(io.BytesIO(file_bytes))
        sheet_names = excel_file.sheet_names
    except Exception as exc:
        st.error(f"엑셀 파일을 읽는 중 오류가 발생했습니다: {exc}")
        return

    if not sheet_names:
        st.warning("업로드한 파일에 시트가 없습니다.")
        return

    # 상단 컨트롤 영역
    ctrl_col1, ctrl_col2, ctrl_col3 = st.columns([1.2, 1.2, 2.0])
    with ctrl_col1:
        selected_sheet = st.selectbox("시트 선택", options=sheet_names, index=0)

    try:
        if uploaded_file.name.lower().endswith(".xlsx"):
            df = _extract_sheet_with_links(file_bytes, selected_sheet)
        else:
            df = pd.read_excel(io.BytesIO(file_bytes), sheet_name=selected_sheet)
            df = df.dropna(how="all").dropna(axis=1, how="all").reset_index(drop=True)
    except Exception as exc:
        st.error(f"'{selected_sheet}' 시트 파싱 중 오류가 발생했습니다: {exc}")
        return

    if df.empty:
        st.warning(f"'{selected_sheet}' 시트에 표시할 데이터가 없습니다.")
        return

    df_view = df.copy()
    df_view["월"] = df_view.apply(_detect_month, axis=1)

    month_order = [f"{i}월" for i in range(1, 13)] + ["기타"]
    available_months = [m for m in month_order if m in set(df_view["월"])]

    with ctrl_col2:
        selected_months = st.multiselect(
            "월 필터",
            options=available_months,
            default=available_months,
        )

    with ctrl_col3:
        search_keyword = st.text_input(
            "검색어 (종목명, 업종, 내용, 비고 등)",
            placeholder="예: 반도체, FOMC, 하이브, 원전, 바이오...",
        )

    # 필터 적용
    filtered = df_view.copy()
    if selected_months:
        filtered = filtered[filtered["월"].isin(selected_months)]
    else:
        filtered = filtered.iloc[0:0]

    if search_keyword.strip():
        kw = search_keyword.strip().lower()
        mask = filtered.apply(
            lambda r: any(kw in str(val).lower() for val in r.values if pd.notna(val)),
            axis=1,
        )
        filtered = filtered[mask]

    # 요약 지표
    m1, m2, m3 = st.columns(3)
    m1.metric("전체 시트 일정 수", f"{len(df_view):,}건")
    m2.metric("필터링된 일정 수", f"{len(filtered):,}건")
    m3.metric("선택된 월 수", f"{len(selected_months)}개월")

    st.divider()

    # 화면 출력용 컬럼 구성 ('월' 보조 컬럼을 앞쪽 또는 시기 옆에 배치)
    display_cols = list(df.columns)
    if "월" not in display_cols:
        insert_pos = 2 if len(display_cols) >= 2 else len(display_cols)
        display_cols.insert(insert_pos, "월")

    # URL 컬럼이 있으면 LinkColumn으로 설정하여 클릭 이동 지원
    column_config: dict[str, object] = {}
    for col in display_cols:
        if any(k in str(col) for k in ("근거", "URL", "url", "링크")):
            column_config[col] = st.column_config.LinkColumn(
                label=str(col),
                display_text="링크 열기",
            )

    st.dataframe(
        filtered[display_cols],
        use_container_width=True,
        hide_index=True,
        height=560,
        column_config=column_config,
    )

    # 필터링된 결과 엑셀 다운로드
    out_buffer = io.BytesIO()
    with pd.ExcelWriter(out_buffer, engine="openpyxl") as writer:
        filtered[display_cols].to_excel(writer, sheet_name=selected_sheet[:31], index=False)
    out_buffer.seek(0)

    st.download_button(
        label="📥 필터링된 일정 엑셀 다운로드 (.xlsx)",
        data=out_buffer,
        file_name=f"필터링_{selected_sheet}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


if __name__ == "__main__":
    render_page()
else:
    render_page()