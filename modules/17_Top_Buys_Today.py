# 17_Top_Buys_Today.py
from datetime import datetime
from io import BytesIO
from zoneinfo import ZoneInfo

import numpy as np
import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
import pandas as pd
import streamlit as st

MENU_NAME = "투자자별 (순)매수상위"
KST = ZoneInfo("Asia/Seoul")

INVESTOR_FILE_SPECS: list[tuple[str, str]] = [
    ("1828", "금융투자"),
    ("1910", "투신"),
    ("1951", "사모"),
    ("2011", "연기금"),
    ("2104", "외국인"),
]
INVESTOR_ORDER: list[str] = ["금융투자", "투신", "사모", "연기금", "외국인"]
MARKET_CAP_CODE = "2209"


def _parse_display_limit(raw_text: str, default: int = 50) -> int:
    """텍스트 박스에 입력된 문자열을 양의 정수로 변환 (유효하지 않으면 기본값 50 반환)"""
    cleaned = "".join(ch for ch in str(raw_text or "").strip() if ch.isdigit())
    if not cleaned:
        return default
    val = int(cleaned)
    return val if val >= 1 else default


def _read_excel_bytes(raw_bytes: bytes, file_name: str = "") -> pd.DataFrame:
    """엑셀(.xlsx, .xls) 및 CSV 폴백을 안전하게 DataFrame으로 로드"""
    low_name = (file_name or "").lower()
    if low_name.endswith(".csv"):
        for enc in ("utf-8-sig", "cp949", "euc-kr", "utf-8"):
            try:
                return pd.read_csv(BytesIO(raw_bytes), encoding=enc, dtype=str)
            except Exception:
                continue
        raise ValueError(f"CSV 파일을 읽을 수 없습니다: {file_name}")

    try:
        return pd.read_excel(BytesIO(raw_bytes), dtype=str)
    except Exception:
        for enc in ("utf-8-sig", "cp949", "euc-kr"):
            try:
                return pd.read_csv(BytesIO(raw_bytes), encoding=enc, dtype=str)
            except Exception:
                continue
        raise ValueError(f"엑셀 파일을 읽을 수 없습니다: {file_name}")


def _to_numeric_series(s: pd.Series) -> pd.Series:
    """콤마/공백이 포함된 숫자 문자열을 float 시리즈로 변환"""
    cleaned = (
        s.astype(str)
        .str.replace(",", "", regex=False)
        .str.replace(" ", "", regex=False)
        .str.strip()
        .replace({"": np.nan, "-": np.nan, "nan": np.nan, "None": np.nan, "null": np.nan})
    )
    return pd.to_numeric(cleaned, errors="coerce").fillna(0.0)


def _normalize_code_series(s: pd.Series) -> pd.Series:
    """종목코드를 6자리 표준 문자열로 정규화"""
    def _fmt(val: str) -> str:
        raw = str(val or "").strip().split(".")[0]
        alnum = "".join(ch for ch in raw if ch.isalnum())
        if not alnum or alnum.lower() in {"nan", "none"}:
            return ""
        if alnum.isdigit():
            return alnum.zfill(6)
        return alnum.upper()

    return s.map(_fmt)


def _get_col_by_index(df: pd.DataFrame, col_idx: int, label: str) -> pd.Series:
    """0-based 열 인덱스로 Series 추출 (A=0, B=1, C=2, D=3, G=6, H=7, M=12)"""
    if df.shape[1] <= col_idx:
        col_letter = get_column_letter(col_idx + 1)
        raise ValueError(f"[{label}] 파일에 {col_letter}열이 존재하지 않습니다. (현재 열 수: {df.shape[1]})")
    return df.iloc[:, col_idx]


def _parse_investor_excel(df: pd.DataFrame, investor_label: str) -> pd.DataFrame:
    """
    투자자별 엑셀 파싱:
    A열(0): 종목코드, B열(1): 종목명, G열(6): 거래대금_매수, H열(7): 거래대금_순매수
    """
    if df is None or df.empty:
        return pd.DataFrame(columns=["종목코드", "종목명", "거래대금_매수", "거래대금_순매수"])

    code_s = _normalize_code_series(_get_col_by_index(df, 0, investor_label))
    name_s = _get_col_by_index(df, 1, investor_label).astype(str).str.strip()
    buy_s = _to_numeric_series(_get_col_by_index(df, 6, investor_label))
    net_buy_s = _to_numeric_series(_get_col_by_index(df, 7, investor_label))

    out = pd.DataFrame({
        "종목코드": code_s,
        "종목명": name_s,
        "거래대금_매수": buy_s,
        "거래대금_순매수": net_buy_s,
    })
    out = out[out["종목코드"] != ""].copy()
    out = out.groupby(["종목코드"], as_index=False).agg({
        "종목명": "first",
        "거래대금_매수": "sum",
        "거래대금_순매수": "sum",
    })
    return out


def _parse_market_cap_excel(df: pd.DataFrame) -> pd.DataFrame:
    """
    전종목시세(data_2209_날짜.XLSX) 파싱:
    A열(0): 종목코드, B열(1): 종목명, M열(12): 시가총액
    """
    if df is None or df.empty:
        return pd.DataFrame(columns=["종목코드", "시세_종목명", "시가총액"])

    code_s = _normalize_code_series(_get_col_by_index(df, 0, "전종목시세(2209)"))
    name_s = _get_col_by_index(df, 1, "전종목시세(2209)").astype(str).str.strip()
    mcap_s = _to_numeric_series(_get_col_by_index(df, 12, "전종목시세(2209)"))

    out = pd.DataFrame({
        "종목코드": code_s,
        "시세_종목명": name_s,
        "시가총액": mcap_s,
    })
    out = out[out["종목코드"] != ""].drop_duplicates(subset=["종목코드"], keep="first").reset_index(drop=True)
    return out


def _parse_all_stocks_excel(df: pd.DataFrame) -> pd.DataFrame:
    """
    전종목.XLSX 파싱:
    A열(0): 종목코드, B열(1): 종목명, C열(2): 시장구분, D열(3): 섹터 -> 업종으로 사용
    """
    if df is None or df.empty:
        return pd.DataFrame(columns=["종목코드", "전종목_종목명", "시장구분", "업종"])

    code_s = _normalize_code_series(_get_col_by_index(df, 0, "전종목"))
    name_s = _get_col_by_index(df, 1, "전종목").astype(str).str.strip()
    mkt_s = _get_col_by_index(df, 2, "전종목").astype(str).str.strip()
    sector_s = _get_col_by_index(df, 3, "전종목").astype(str).str.strip()

    out = pd.DataFrame({
        "종목코드": code_s,
        "전종목_종목명": name_s,
        "시장구분": mkt_s,
        "업종": sector_s,
    })
    out = out[out["종목코드"] != ""].drop_duplicates(subset=["종목코드"], keep="first").reset_index(drop=True)
    return out


def _classify_stored_files(
    stored_files: dict[str, bytes],
) -> tuple[dict[str, tuple[str, bytes]], tuple[str, bytes] | None, tuple[str, bytes] | None, list[str]]:
    """세션에 누적 저장된 파일들을 투자자별(1828/1910/1951/2011/2104), 전종목시세(2209), 전종목으로 분류"""
    investor_files: dict[str, tuple[str, bytes]] = {}
    mcap_file: tuple[str, bytes] | None = None
    all_stocks_file: tuple[str, bytes] | None = None
    unmatched: list[str] = []

    for fname, raw_bytes in stored_files.items():
        clean_name = (fname or "").strip()
        low = clean_name.lower()
        matched = False

        for code_str, inv_name in INVESTOR_FILE_SPECS:
            if code_str in low:
                investor_files[inv_name] = (clean_name, raw_bytes)
                matched = True
                break

        if not matched and MARKET_CAP_CODE in low:
            mcap_file = (clean_name, raw_bytes)
            matched = True

        if not matched and "전종목" in clean_name:
            all_stocks_file = (clean_name, raw_bytes)
            matched = True

        if not matched:
            unmatched.append(clean_name)

    return investor_files, mcap_file, all_stocks_file, unmatched


def _compute_desc_rank(values: pd.Series) -> pd.Series:
    """
    내림차순 순위(1, 2, 3...) 계산.
    값이 0 이하이거나 결측(NaN)인 항목은 유효 순위 뒤쪽(최하위 동일 순위)으로 배정.
    """
    s = pd.to_numeric(values, errors="coerce")
    valid_mask = s.notna() & (s > 0)
    ranks = pd.Series(np.nan, index=s.index, dtype=float)
    if valid_mask.any():
        ranks.loc[valid_mask] = s.loc[valid_mask].rank(ascending=False, method="min")
        max_valid_rank = int(ranks.loc[valid_mask].max())
        ranks.loc[~valid_mask] = max_valid_rank + 1
    else:
        ranks[:] = 1
    return ranks.astype(int)


def _build_rank_dataframe(
    investor_dfs: dict[str, pd.DataFrame],
    mcap_df: pd.DataFrame | None,
    all_stocks_df: pd.DataFrame | None,
    mode: str,
    sort_investor: str,
    sort_metric: str,
    unit_divisor: float = 100_000_000.0,
) -> pd.DataFrame:
    """
    1. 종목 기본정보: 종목코드, 종목명, 업종, 시가총액(억원)
    2. 시가총액 대비 (순)매수 순위: 금융투자, 투신, 사모, 연기금, 외국인
    3. (순)매수대금 순위: 금융투자, 투신, 사모, 연기금, 외국인
    선택된 투자자 및 순위 기준 오름차순(1위부터) 정렬
    """
    value_col = "거래대금_매수" if mode == "매수상위" else "거래대금_순매수"
    mcap_rank_group = "시가총액 대비 매수 순위" if mode == "매수상위" else "시가총액 대비 순매수 순위"
    amt_rank_group = "매수대금 순위" if mode == "매수상위" else "순매수대금 순위"

    merged: pd.DataFrame | None = None
    for inv in INVESTOR_ORDER:
        sub = investor_dfs.get(inv)
        if sub is None or sub.empty:
            continue
        slim = sub[["종목코드", "종목명", value_col]].rename(columns={value_col: f"{inv}_val"})
        if merged is None:
            merged = slim.copy()
        else:
            merged = pd.merge(merged, slim, on="종목코드", how="outer", suffixes=("", "_dup"))
            if "종목명_dup" in merged.columns:
                merged["종목명"] = merged["종목명"].fillna("").replace("", np.nan).fillna(merged["종목명_dup"])
                merged.drop(columns=["종목명_dup"], inplace=True)

    if merged is None or merged.empty:
        return pd.DataFrame()

    for inv in INVESTOR_ORDER:
        c_name = f"{inv}_val"
        if c_name not in merged.columns:
            merged[c_name] = 0.0
        else:
            merged[c_name] = merged[c_name].fillna(0.0)

    if all_stocks_df is not None and not all_stocks_df.empty:
        merged = pd.merge(merged, all_stocks_df, on="종목코드", how="left")
        merged["종목명"] = (
            merged["종목명"]
            .fillna("")
            .replace("", np.nan)
            .fillna(merged["전종목_종목명"])
        )
        merged["업종"] = merged["업종"].fillna("")
    else:
        merged["업종"] = ""

    if mcap_df is not None and not mcap_df.empty:
        merged = pd.merge(merged, mcap_df, on="종목코드", how="left")
        merged["종목명"] = (
            merged["종목명"]
            .fillna("")
            .replace("", np.nan)
            .fillna(merged["시세_종목명"])
            .fillna(merged["종목코드"])
        )
        merged["시가총액"] = merged["시가총액"].fillna(0.0)
    else:
        merged["종목명"] = merged["종목명"].fillna("").replace("", np.nan).fillna(merged["종목코드"])
        merged["시가총액"] = 0.0

    col_tuples: list[tuple[str, str]] = [
        ("종목 기본정보", "종목코드"),
        ("종목 기본정보", "종목명"),
        ("종목 기본정보", "업종"),
        ("종목 기본정보", "시가총액(억원)"),
    ]
    for inv in INVESTOR_ORDER:
        col_tuples.append((mcap_rank_group, inv))
    for inv in INVESTOR_ORDER:
        col_tuples.append((amt_rank_group, inv))

    res = pd.DataFrame(index=merged.index)
    res[("종목 기본정보", "종목코드")] = merged["종목코드"]
    res[("종목 기본정보", "종목명")] = merged["종목명"]
    res[("종목 기본정보", "업종")] = merged["업종"]
    res[("종목 기본정보", "시가총액(억원)")] = (merged["시가총액"] / unit_divisor).round(0).astype(int)

    for inv in INVESTOR_ORDER:
        ratio_s = np.where(
            merged["시가총액"] > 0,
            merged[f"{inv}_val"] / merged["시가총액"],
            np.nan,
        )
        res[(mcap_rank_group, inv)] = _compute_desc_rank(pd.Series(ratio_s, index=merged.index))

    for inv in INVESTOR_ORDER:
        res[(amt_rank_group, inv)] = _compute_desc_rank(merged[f"{inv}_val"])

    res.columns = pd.MultiIndex.from_tuples(col_tuples)

    primary_group = amt_rank_group if sort_metric == "대금 순위" else mcap_rank_group
    secondary_group = mcap_rank_group if sort_metric == "대금 순위" else amt_rank_group

    res = res.sort_values(
        by=[
            (primary_group, sort_investor),
            (secondary_group, sort_investor),
            ("종목 기본정보", "시가총액(억원)"),
        ],
        ascending=[True, True, False],
    ).reset_index(drop=True)

    return res


def _export_grouped_header_xlsx(df: pd.DataFrame, mode: str) -> bytes:
    """
    2단 병합 헤더 구조로 엑셀 파일 생성 (화면에 표시된 갯수만큼만 출력):
    1행: [종목 기본정보 (A1:D1)] | [시가총액 대비 (순)매수 순위 (E1:I1)] | [(순)매수대금 순위 (J1:N1)]
    2행: 종목코드 | 종목명 | 업종 | 시가총액(억원) | 금융투자 | 투신 | 사모 | 연기금 | 외국인 | 금융투자 | 투신 | 사모 | 연기금 | 외국인
    """
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "투자자별_순매수상위" if mode == "순매수상위" else "투자자별_매수상위"
    ws.freeze_panes = "E3"

    mcap_rank_group = "시가총액 대비 매수 순위" if mode == "매수상위" else "시가총액 대비 순매수 순위"
    amt_rank_group = "매수대금 순위" if mode == "매수상위" else "순매수대금 순위"

    group_specs = [
        (1, 4, "종목 기본정보", "164E63"),
        (5, 9, mcap_rank_group, "0F766E"),
        (10, 14, amt_rank_group, "15803D"),
    ]
    thin_side = Side(border_style="thin", color="CBD5E1")
    med_divider = Side(border_style="medium", color="475569")

    ws.row_dimensions[1].height = 24
    for start_col, end_col, title_text, hex_bg in group_specs:
        ws.merge_cells(start_row=1, start_column=start_col, end_row=1, end_column=end_col)
        fill = PatternFill(start_color=hex_bg, end_color=hex_bg, fill_type="solid")
        font = Font(name="맑은 고딕", size=10, bold=True, color="FFFFFF")
        for c_idx in range(start_col, end_col + 1):
            cell = ws.cell(row=1, column=c_idx)
            if c_idx == start_col:
                cell.value = title_text
            cell.fill = fill
            cell.font = font
            cell.alignment = Alignment(horizontal="center", vertical="center")
            cell.border = Border(
                left=med_divider if c_idx in {5, 10} else thin_side,
                right=thin_side,
                top=thin_side,
                bottom=thin_side,
            )

    sub_headers = [col_tuple[1] for col_tuple in df.columns]
    ws.row_dimensions[2].height = 22
    for c_idx, h_text in enumerate(sub_headers, start=1):
        cell = ws.cell(row=2, column=c_idx, value=h_text)
        bg_hex = "1E293B" if c_idx <= 9 else "1D4ED8"
        cell.fill = PatternFill(start_color=bg_hex, end_color=bg_hex, fill_type="solid")
        cell.font = Font(name="맑은 고딕", size=10, bold=True, color="FFFFFF")
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = Border(
            left=med_divider if c_idx in {5, 10} else thin_side,
            right=thin_side,
            top=thin_side,
            bottom=med_divider,
        )

    body_font = Font(name="맑은 고딕", size=10, color="111827")
    top_rank_fill = PatternFill(start_color="FEF9C3", end_color="FEF9C3", fill_type="solid")
    top_rank_font = Font(name="맑은 고딕", size=10, bold=True, color="B91C1C")
    zebra_fill = PatternFill(start_color="F8FAFC", end_color="F8FAFC", fill_type="solid")

    for r_offset, row_vals in enumerate(df.itertuples(index=False), start=3):
        ws.row_dimensions[r_offset].height = 20
        for c_idx, val in enumerate(row_vals, start=1):
            cell = ws.cell(row=r_offset, column=c_idx, value=val)
            cell.font = body_font
            if r_offset % 2 == 0:
                cell.fill = zebra_fill

            cell.border = Border(
                left=med_divider if c_idx in {5, 10} else thin_side,
                right=thin_side,
                top=thin_side,
                bottom=thin_side,
            )

            if c_idx == 1:
                cell.alignment = Alignment(horizontal="center", vertical="center")
                cell.number_format = "@"
            elif c_idx in {2, 3}:
                cell.alignment = Alignment(horizontal="left", vertical="center")
            elif c_idx == 4:
                cell.alignment = Alignment(horizontal="right", vertical="center")
                cell.number_format = "#,##0"
            else:
                cell.alignment = Alignment(horizontal="center", vertical="center")
                cell.number_format = "#,##0"
                if isinstance(val, (int, float)) and 1 <= val <= 10:
                    cell.fill = top_rank_fill
                    cell.font = top_rank_font

    col_widths = {
        1: 12,
        2: 20,
        3: 18,
        4: 15,
    }
    for c_idx in range(1, len(sub_headers) + 1):
        col_letter = get_column_letter(c_idx)
        ws.column_dimensions[col_letter].width = col_widths.get(c_idx, 11)

    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf.getvalue()


def render():
    now = datetime.now(KST)
    today_str = now.strftime("%Y%m%d")

    if "top_buys_file_store" not in st.session_state:
        st.session_state["top_buys_file_store"] = {}
    if "top_buys_uploader_gen" not in st.session_state:
        st.session_state["top_buys_uploader_gen"] = 0

    st.markdown(f"## 📊 {MENU_NAME}")

    col_m1, col_m2, col_m3, col_m4 = st.columns([2.4, 3.3, 2.7, 1.6])
    with col_m1:
        mode = st.radio(
            "1️⃣ 집계 기준 선택",
            options=["매수상위", "순매수상위"],
            index=0,
            horizontal=True,
            key="top_buys_mode_radio",
        )
    with col_m2:
        sort_investor = st.radio(
            "2️⃣ 정렬 기준 투자자 (오름차순)",
            options=INVESTOR_ORDER,
            index=0,
            horizontal=True,
            key="top_buys_sort_investor_radio",
        )
    with col_m3:
        sort_metric = st.radio(
            "3️⃣ 정렬 순위 기준",
            options=["대금 순위", "시가총액 대비 순위"],
            index=0,
            horizontal=True,
            key="top_buys_sort_metric_radio",
        )
    with col_m4:
        raw_limit_text = st.text_input(
            "4️⃣ 출력 갯수 (기본 50)",
            value="50",
            key="top_buys_display_limit_text",
        )
        display_limit = _parse_display_limit(raw_limit_text, default=50)

    col_name_used = "G열 (거래대금_매수)" if mode == "매수상위" else "H열 (거래대금_순매수)"
    output_filename = (
        f"투자자별_매수상위_{today_str}.XLSX"
        if mode == "매수상위"
        else f"투자자별_순매수상위_{today_str}.XLSX"
    )

    st.caption(
        f"집계 기준: **{mode}** ({col_name_used}) | "
        f"정렬 기준: **{sort_investor} · {sort_metric} 오름차순(1위→)** | "
        f"화면 및 엑셀 출력: **상위 {display_limit:,}개** | "
        f"파일명: **`{output_filename}`**"
    )

    with st.expander("📁 업로드 파일 구조 안내", expanded=False):
        st.markdown(
            """
            * **금융투자**: `data_1828_날짜.XLSX` (`A열`: 종목코드, `B열`: 종목명, `G열`: 거래대금_매수, `H열`: 거래대금_순매수)
            * **투신**: `data_1910_날짜.XLSX` (`A열`: 종목코드, `B열`: 종목명, `G열`: 거래대금_매수, `H열`: 거래대금_순매수)
            * **사모**: `data_1951_날짜.XLSX` (`A열`: 종목코드, `B열`: 종목명, `G열`: 거래대금_매수, `H열`: 거래대금_순매수)
            * **연기금**: `data_2011_날짜.XLSX` (`A열`: 종목코드, `B열`: 종목명, `G열`: 거래대금_매수, `H열`: 거래대금_순매수)
            * **외국인**: `data_2104_날짜.XLSX` (`A열`: 종목코드, `B열`: 종목명, `G열`: 거래대금_매수, `H열`: 거래대금_순매수)
            * **전종목시세(시총)**: `data_2209_날짜.XLSX` (`A열`: 종목코드, `B열`: 종목명, `M열`: 시가총액)
            * **전종목**: `전종목.XLSX` (`A열`: 종목코드, `B열`: 종목명, `C열`: 시장구분, `D열`: 섹터 → 결과 `업종` 반영)
            """
        )

    col_up, col_clear = st.columns([8.2, 1.8])
    with col_up:
        newly_uploaded = st.file_uploader(
            "엑셀 파일들을 선택하거나 드래그하여 업로드하세요 (여러 번 나누어 추가 업로드 가능)",
            type=["xlsx", "xls", "csv"],
            accept_multiple_files=True,
            key=f"top_buys_today_files_{st.session_state['top_buys_uploader_gen']}",
        )
    with col_clear:
        st.markdown("<div style='height:28px;'></div>", unsafe_allow_html=True)
        if st.button("🗑️ 업로드 초기화", use_container_width=True, key="clear_top_buys_files"):
            st.session_state["top_buys_file_store"] = {}
            st.session_state["top_buys_uploader_gen"] += 1
            st.rerun()

    if newly_uploaded:
        added_any = False
        for f_item in newly_uploaded:
            fname = (f_item.name or "").strip()
            if fname:
                st.session_state["top_buys_file_store"][fname] = f_item.getvalue()
                added_any = True
        if added_any:
            st.session_state["top_buys_uploader_gen"] += 1
            st.rerun()

    stored_files: dict[str, bytes] = st.session_state["top_buys_file_store"]

    if not stored_files:
        st.info("엑셀 파일들을 업로드하면 투자자별 시가총액 대비 순위 및 (순)매수대금 순위를 계산하고 다운로드 버튼을 표시합니다.")
        return

    investor_files, mcap_file, all_stocks_file, unmatched = _classify_stored_files(stored_files)

    st_cols = st.columns(7)
    for idx, (_, inv_name) in enumerate(INVESTOR_FILE_SPECS):
        with st_cols[idx]:
            if inv_name in investor_files:
                st.success(f"✅ {inv_name}")
            else:
                st.warning(f"⬜ {inv_name}")
    with st_cols[5]:
        if mcap_file is not None:
            st.success("✅ 시총(2209)")
        else:
            st.warning("⬜ 시총(2209)")
    with st_cols[6]:
        if all_stocks_file is not None:
            st.success("✅ 전종목")
        else:
            st.warning("⬜ 전종목")

    st.caption(f"현재 누적 업로드된 파일 ({len(stored_files)}개): {', '.join(stored_files.keys())}")

    if unmatched:
        st.warning(f"분류되지 않은 파일: {', '.join(unmatched)}")

    if not investor_files:
        st.error("최소 1개 이상의 투자자 엑셀 파일(1828, 1910, 1951, 2011, 2104)을 업로드해 주세요.")
        return

    try:
        investor_dfs: dict[str, pd.DataFrame] = {}
        for inv_name, (fname, raw_bytes) in investor_files.items():
            raw_df = _read_excel_bytes(raw_bytes, fname)
            investor_dfs[inv_name] = _parse_investor_excel(raw_df, inv_name)

        mcap_df = None
        if mcap_file is not None:
            raw_mcap = _read_excel_bytes(mcap_file[1], mcap_file[0])
            mcap_df = _parse_market_cap_excel(raw_mcap)

        all_stocks_df = None
        if all_stocks_file is not None:
            raw_all = _read_excel_bytes(all_stocks_file[1], all_stocks_file[0])
            all_stocks_df = _parse_all_stocks_excel(raw_all)
    except Exception as exc:
        st.error(f"엑셀 처리 중 오류가 발생했습니다: {exc}")
        return

    full_result_df = _build_rank_dataframe(
        investor_dfs=investor_dfs,
        mcap_df=mcap_df,
        all_stocks_df=all_stocks_df,
        mode=mode,
        sort_investor=sort_investor,
        sort_metric=sort_metric,
    )

    if full_result_df.empty:
        st.error("집계할 유효한 데이터가 없습니다.")
        return

    sliced_result_df = full_result_df.head(display_limit).reset_index(drop=True)
    xlsx_bytes = _export_grouped_header_xlsx(sliced_result_df, mode=mode)

    col_info, col_btn = st.columns([6, 4])
    with col_info:
        top_name = sliced_result_df.iloc[0][("종목 기본정보", "종목명")]
        st.metric(
            f"표시 종목 수 (전체 {len(full_result_df):,}개 중) / {sort_investor}({sort_metric}) 1위",
            f"{len(sliced_result_df):,}개 / {top_name}",
        )
    with col_btn:
        st.download_button(
            label=f"📥 {output_filename} 다운로드 ({len(sliced_result_df):,}개)",
            data=xlsx_bytes,
            file_name=output_filename,
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            use_container_width=True,
            type="primary",
            key="download_top_buys_today_xlsx",
        )

    display_df = sliced_result_df.copy()
    display_df[("종목 기본정보", "시가총액(억원)")] = display_df[("종목 기본정보", "시가총액(억원)")].map(lambda x: f"{x:,}")
    st.dataframe(display_df, use_container_width=True, height=640)
