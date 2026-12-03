# 15_schedule.py
from datetime import date, datetime
import html
from io import BytesIO
import re
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

MENU_NAME = "주요 일정"
KST = ZoneInfo("Asia/Seoul")

TARGET_COLUMNS = ["년도", "월", "내용", "상세내용", "산업/기업", "근거"]
URL_PATTERN = re.compile(r"https?://[^\s<>\"']+")
SECTOR_SPLIT_PATTERN = re.compile(r"[,;/·|\n\r]+")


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
        if val.is_integer():
            return str(int(val))
        return format(val, "g")

    return str(val).strip()


def _extract_month_number(val: str) -> int | None:
    """
    '월' 또는 '월.일' 형태 문자열에서 '월' 숫자(1~12) 추출
    예: '3' -> 3, '3월' -> 3, '3.15' -> 3, '03.05' -> 3, '3/20' -> 3
    """
    s = (val or "").strip()
    if not s:
        return None

    ymd_match = re.match(r"^\d{4}[-./](\d{1,2})[-./]\d{1,2}$", s)
    if ymd_match:
        m_num = int(ymd_match.group(1))
        return m_num if 1 <= m_num <= 12 else None

    m = re.match(r"^0?(\d{1,2})(?:\D|$)", s)
    if m:
        m_num = int(m.group(1))
        if 1 <= m_num <= 12:
            return m_num

    return None


def _format_month_label(val: str) -> str:
    """통계표 표시용 '월' 라벨(예: '3월', '4월')"""
    m_num = _extract_month_number(val)
    if m_num is not None:
        return f"{m_num}월"
    cleaned = (val or "").strip()
    return cleaned if cleaned else "미지정"


def _normalize_schedule_df(raw_df: pd.DataFrame) -> pd.DataFrame:
    """
    1행 1열부터 ['년도', '월', '내용', '상세내용', '산업/기업', '근거'] 컬럼 구조로 정규화
    """
    if raw_df is None or raw_df.empty:
        return pd.DataFrame(columns=TARGET_COLUMNS)

    df = raw_df.dropna(how="all").reset_index(drop=True).copy()
    if df.empty:
        return pd.DataFrame(columns=TARGET_COLUMNS)

    current_cols = [str(c).strip() for c in df.columns]
    matched_count = sum(1 for c in current_cols if c in TARGET_COLUMNS)

    if matched_count >= 3:
        col_map = {str(c).strip(): c for c in df.columns}
        out = pd.DataFrame()
        for target_col in TARGET_COLUMNS:
            src_col = col_map.get(target_col)
            out[target_col] = df[src_col] if src_col is not None else ""
    else:
        first_row_vals = [str(v).strip() for v in df.iloc[0, : len(TARGET_COLUMNS)]]
        has_header_in_row0 = sum(1 for v in first_row_vals if v in TARGET_COLUMNS) >= 2
        data_df = df.iloc[1:].reset_index(drop=True) if has_header_in_row0 else df

        out = pd.DataFrame()
        for idx, target_col in enumerate(TARGET_COLUMNS):
            if idx < len(data_df.columns):
                out[target_col] = data_df.iloc[:, idx]
            else:
                out[target_col] = ""

    non_empty_mask = pd.Series(False, index=out.index)
    for col in TARGET_COLUMNS:
        s = out[col].fillna("").astype(str).str.strip()
        non_empty_mask = non_empty_mask | (s != "")
    out = out[non_empty_mask].reset_index(drop=True)

    out["월"] = out["월"].apply(_format_raw_month_value)

    for col in ["년도", "내용", "상세내용", "산업/기업"]:
        out[col] = out[col].fillna("").astype(str).str.strip()
        if col == "년도":
            out[col] = out[col].str.replace(r"\.0$", "", regex=True)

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


def _get_month_options(df: pd.DataFrame) -> list[str]:
    """시트 데이터에 포함된 월 목록을 '1월'~'12월' 형태로만 반환"""
    present_months: set[int] = set()
    for val in df["월"].fillna("").astype(str):
        m_num = _extract_month_number(val)
        if m_num is not None:
            present_months.add(m_num)

    ordered_months = [f"{m}월" for m in sorted(present_months)]
    return ["전체"] + ordered_months


def _filter_schedule_df(df: pd.DataFrame, selected_month: str, search_query: str) -> pd.DataFrame:
    """선택한 월(해당 월의 모든 날짜 포함) 및 검색어 기준으로 일정 필터링"""
    if df.empty:
        return df

    filtered = df.copy()

    if selected_month and selected_month != "전체":
        target_m = _extract_month_number(selected_month)
        if target_m is not None:
            mask_month = filtered["월"].apply(lambda v: _extract_month_number(str(v)) == target_m)
            filtered = filtered[mask_month]

    q = (search_query or "").strip().lower()
    if q:
        mask = pd.Series(False, index=filtered.index)
        for col in TARGET_COLUMNS:
            col_s = filtered[col].fillna("").astype(str).str.lower()
            mask = mask | col_s.str.contains(q, na=False, regex=False)
        filtered = filtered[mask]

    return filtered.reset_index(drop=True)


def _split_sectors(raw_sector_text: str) -> list[str]:
    """'산업/기업' 셀에서 핵심테마/섹터 항목들을 분리"""
    text = (raw_sector_text or "").strip()
    if not text:
        return ["미지정"]

    parts = [p.strip() for p in SECTOR_SPLIT_PATTERN.split(text) if p.strip()]
    if not parts:
        return ["미지정"]

    unique_parts: list[str] = []
    for p in parts:
        if p not in unique_parts:
            unique_parts.append(p)
    return unique_parts


def _build_monthly_sector_stats(df: pd.DataFrame) -> pd.DataFrame:
    """월별·핵심테마/섹터별 관련일정수 통계표 생성"""
    cols = ["월", "핵심테마/섹터", "관련일정수"]
    if df is None or df.empty:
        return pd.DataFrame(columns=cols)

    records: list[dict] = []
    for _, row in df.iterrows():
        m_label = _format_month_label(str(row.get("월", "") or ""))
        m_num = _extract_month_number(str(row.get("월", "") or ""))
        sectors = _split_sectors(str(row.get("산업/기업", "") or ""))
        for sec in sectors:
            records.append({
                "_month_num": m_num if m_num is not None else 99,
                "월": m_label,
                "핵심테마/섹터": sec,
            })

    if not records:
        return pd.DataFrame(columns=cols)

    rec_df = pd.DataFrame(records)
    grouped = (
        rec_df.groupby(["_month_num", "월", "핵심테마/섹터"], as_index=False)
        .size()
        .rename(columns={"size": "관련일정수"})
    )
    grouped = grouped.sort_values(
        by=["_month_num", "관련일정수", "핵심테마/섹터"],
        ascending=[True, False, True],
    ).reset_index(drop=True)

    return grouped[cols]


def _build_hover_cell_html(raw_text: str) -> str:
    """행 높이를 일정하게 유지하면서 긴 텍스트를 말줄임 처리하고, 마우스 오버 시 해당 글 바로 위에 팝업 표시"""
    cleaned = (raw_text or "").strip()
    if not cleaned:
        return ""
    esc = html.escape(cleaned)
    return (
        '<div class="hover-popup-trigger" tabindex="0">'
        f'<span class="hover-ellipsis">{esc}</span>'
        f'<div class="hover-popup-box">{esc}</div>'
        "</div>"
    )


def _render_schedule_table_with_hover_popup(df: pd.DataFrame) -> None:
    """
    모든 행의 높이를 일정하게 유지하고, '상세내용' 및 '산업/기업' 위에 마우스를 올리면
    해당 글 바로 위에 전체 내용이 팝업으로 표시되는 테이블 렌더링
    """
    row_height = 44

    style_block = f"""
    <style>
      .schedule-table-wrap {{
        width: 100%;
        overflow-x: auto;
        overflow-y: visible;
        border: 1px solid rgba(148, 163, 184, 0.35);
        border-radius: 8px;
        padding-top: 12px;
        padding-bottom: 12px;
      }}
      table.schedule-tbl {{
        width: 100%;
        border-collapse: collapse;
        table-layout: fixed;
        font-size: 0.9rem;
        line-height: 1.35;
      }}
      table.schedule-tbl th {{
        background-color: #1e293b;
        color: #f8fafc;
        text-align: left;
        padding: 10px 12px;
        border-bottom: 2px solid #334155;
        white-space: nowrap;
      }}
      table.schedule-tbl tr.schedule-row {{
        height: {row_height}px;
      }}
      table.schedule-tbl td {{
        height: {row_height}px;
        padding: 0 12px;
        border-bottom: 1px solid rgba(148, 163, 184, 0.22);
        vertical-align: middle;
        position: relative;
      }}
      table.schedule-tbl tr.schedule-row:hover td {{
        background-color: rgba(148, 163, 184, 0.08);
      }}
      th.col-year, td.col-year {{
        width: 76px;
        white-space: nowrap;
      }}
      th.col-month, td.col-month {{
        width: 82px;
        white-space: nowrap;
      }}
      th.col-title, td.col-title {{
        width: 210px;
      }}
      th.col-detail, td.col-detail {{
        width: 340px;
      }}
      th.col-industry, td.col-industry {{
        width: 210px;
      }}
      th.col-link, td.col-link {{
        width: 105px;
        white-space: nowrap;
      }}
      .cell-single-ellipsis {{
        display: block;
        width: 100%;
        white-space: nowrap;
        overflow: hidden;
        text-overflow: ellipsis;
      }}
      .hover-popup-trigger {{
        position: relative;
        display: flex;
        align-items: center;
        width: 100%;
        height: {row_height}px;
        cursor: help;
      }}
      .hover-ellipsis {{
        display: -webkit-box;
        -webkit-line-clamp: 2;
        -webkit-box-orient: vertical;
        overflow: hidden;
        text-overflow: ellipsis;
        word-break: break-word;
        line-height: 1.3;
        max-height: {row_height - 6}px;
        width: 100%;
      }}
      .hover-popup-box {{
        display: none;
        position: absolute;
        bottom: calc(100% + 8px);
        left: 50%;
        transform: translateX(-50%);
        width: max-content;
        min-width: 220px;
        max-width: 480px;
        background-color: #0f172a;
        color: #f8fafc;
        border: 1px solid #38bdf8;
        border-radius: 8px;
        padding: 10px 14px;
        font-size: 0.88rem;
        line-height: 1.5;
        white-space: pre-wrap;
        word-break: break-word;
        box-shadow: 0 10px 25px rgba(0, 0, 0, 0.45);
        z-index: 9999;
        pointer-events: none;
      }}
      .hover-popup-trigger:hover .hover-popup-box,
      .hover-popup-trigger:focus .hover-popup-box {{
        display: block;
      }}
      .col-link a {{
        color: #38bdf8;
        text-decoration: none;
        font-weight: 600;
      }}
      .col-link a:hover {{
        text-decoration: underline;
      }}
    </style>
    """

    headers_html = (
        '<th class="col-year">년도</th>'
        '<th class="col-month">월</th>'
        '<th class="col-title">내용</th>'
        '<th class="col-detail">상세내용</th>'
        '<th class="col-industry">산업/기업</th>'
        '<th class="col-link">근거</th>'
    )

    rows_html_list: list[str] = []

    for _, row in df.iterrows():
        yr = html.escape(str(row.get("년도", "") or ""))
        mo = html.escape(str(row.get("월", "") or ""))
        raw_title = str(row.get("내용", "") or "").strip()
        esc_title = html.escape(raw_title)

        detail_html = _build_hover_cell_html(str(row.get("상세내용", "") or ""))
        industry_html = _build_hover_cell_html(str(row.get("산업/기업", "") or ""))

        raw_ev = str(row.get("근거", "") or "").strip()
        url = _extract_first_url(raw_ev)
        if url:
            safe_url = html.escape(url, quote=True)
            ev_cell_html = f'<a href="{safe_url}" target="_blank" rel="noopener noreferrer">링크 열기</a>'
        else:
            ev_cell_html = f'<span class="cell-single-ellipsis">{html.escape(raw_ev)}</span>'

        row_html = (
            '<tr class="schedule-row">'
            f'<td class="col-year"><span class="cell-single-ellipsis">{yr}</span></td>'
            f'<td class="col-month"><span class="cell-single-ellipsis">{mo}</span></td>'
            f'<td class="col-title"><span class="cell-single-ellipsis" title="{esc_title}">{esc_title}</span></td>'
            f'<td class="col-detail">{detail_html}</td>'
            f'<td class="col-industry">{industry_html}</td>'
            f'<td class="col-link">{ev_cell_html}</td>'
            "</tr>"
        )
        rows_html_list.append(row_html)

    table_html = (
        f"{style_block}"
        '<div class="schedule-table-wrap">'
        '<table class="schedule-tbl">'
        f"<thead><tr>{headers_html}</tr></thead>"
        f"<tbody>{''.join(rows_html_list)}</tbody>"
        "</table>"
        "</div>"
    )
    st.markdown(table_html, unsafe_allow_html=True)


def render():
    now = datetime.now(KST)
    run_timestamp = now.strftime("%Y-%m-%d %H:%M:%S (KST)")

    st.markdown("## 📅 주요 일정")
    st.caption(
        f"컬럼: `년도` · `월` · `내용` · `상세내용(마우스 오버 팝업)` · `산업/기업(마우스 오버 팝업)` · `근거(링크)` | 조회 시각: {run_timestamp}"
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

    _render_schedule_table_with_hover_popup(filtered_df)

    st.markdown("---")
    st.markdown("### 📊 월별 · 핵심테마/섹터별 이벤트 통계")
    stats_df = _build_monthly_sector_stats(filtered_df)
    if stats_df.empty:
        st.info("집계할 통계 데이터가 없습니다.")
    else:
        st.dataframe(stats_df, use_container_width=True, hide_index=True)
