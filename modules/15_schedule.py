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


def _build_hover_cell_html(raw_text: str, max_width_px: int) -> str:
    """일정 행 높이를 유지하면서 긴 텍스트를 생략하고 마우스 오버 시 팝업으로 전체 내용을 표시"""
    cleaned = (raw_text or "").strip()
    if not cleaned:
        return ""
    esc = html.escape(cleaned)
    return (
        f'<div class="hover-popup-trigger" tabindex="0" style="max-width:{max_width_px}px;">'
        f'<span class="hover-ellipsis">{esc}</span>'
        f'<div class="hover-popup-box">{esc}</div>'
        f"</div>"
    )


def _render_schedule_table_with_hover_popup(df: pd.DataFrame) -> None:
    """
    모든 행의 높이를 일정하게 유지하고, '상세내용' 및 '산업/기업' 위에 마우스를 올리면
    전체 내용이 팝업으로 표시되는 테이블 렌더링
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
        padding-bottom: 10px;
      }}
      table.schedule-tbl {{
        width: 100%;
        border-collapse: collapse;
        table-layout: fixed;
        font-size: 0.9rem;
        line-height: 1.35;
      }}
      table.schedule-tbl th {{
        position: sticky;
        top: 0;
        background-color: #1e293b;
        color: #f8fafc;
        text-align: left;
        padding: 10px 12px;
        border-bottom: 2px solid #334155;
        white-space: nowrap;
        z-index: 2;
      }}
      table.schedule-tbl tr.schedule-row {{
        height: {row_height}px;
      }}
      table.schedule-tbl td {{
        height: {row_height}px;
        max-height: {row_height}px;
        padding: 0 12px;
        border-bottom: 1px solid rgba(148, 163, 184, 0.22);
        vertical-align: middle;
        overflow: hidden;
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
        height: 100%;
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
      }}
      .hover-popup-box {{
        visibility: hidden;
        opacity: 0;
        position: fixed;
        left: var(--popup-x, 50%);
        top: var(--popup-y, 50%);
        transform: translate(-50%, var(--popup-offset-y, calc(-100% - 10px)));
        width: max-content;
        max-width: min(520px, 85vw);
        max-height: 60vh;
        overflow-y: auto;
        background-color: #0f172a;
        color: #f8fafc;
        border: 1px solid #38bdf8;
        border-radius: 8px;
        padding: 10px 14px;
        font-size: 0.88rem;
        line-height: 1.5;
        white-space: pre-wrap;
        word-break: break-word;
        box-shadow: 0 12px 28px rgba(0, 0, 0, 0.45);
        z-index: 99999;
        pointer-events: none;
        transition: opacity 0.12s ease;
      }}
      .hover-popup-trigger:hover .hover-popup-box {{
        visibility: visible;
        opacity: 1;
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
    <script>
      (function() {{
        if (window.__scheduleHoverPopupBound) return;
        window.__scheduleHoverPopupBound = true;
        document.addEventListener("mousemove", function(e) {{
          const trigger = e.target.closest(".hover-popup-trigger");
          if (!trigger) return;
          const popup = trigger.querySelector(".hover-popup-box");
          if (!popup) return;
          const rect = trigger.getBoundingClientRect();
          const x = Math.min(Math.max(rect.left + rect.width / 2, 180), window.innerWidth - 180);
          const showBelow = rect.top < 140;
          const y = showBelow ? rect.bottom : rect.top;
          const offsetY = showBelow ? "10px" : "calc(-100% - 10px)";
          trigger.style.setProperty("--popup-x", x + "px");
          trigger.style.setProperty("--popup-y", y + "px");
          trigger.style.setProperty("--popup-offset-y", offsetY);
        }}, {{ passive: true }});
      }})();
    </script>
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

        detail_html = _build_hover_cell_html(str(row.get("상세내용", "") or ""), max_width_px=316)
        industry_html = _build_hover_cell_html(str(row.get("산업/기업", "") or ""), max_width_px=186)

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
