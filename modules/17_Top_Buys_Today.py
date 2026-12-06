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
MARKET_CAP_CODE = "2209"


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


def _classify_uploaded_files(uploaded_files: list) -> tuple[dict[str, object], object | None, object | None, list[str]]:
    """업로드된 파일들을 투자자별(1828/1910/1951/2011/2104), 전종목시세(2209), 전종목으로 분류"""
    investor_files: dict[str, object] = {}
    mcap_file = None
    all_stocks_file = None
    unmatched: list[str] = []

    for f in uploaded_files:
        fname = (f.name or "").strip()
        low = fname.lower()
        matched = False

        for code_str, inv_name in INVESTOR_FILE_SPECS:
            if code_str in low:
                investor_files[inv_name] = f
                matched = True
                break

        if not matched and MARKET_CAP_CODE in low:
            mcap_file = f
            matched = True

        if not matched and "전종목" in fname:
            all_stocks_file = f
            matched = True

        if not matched:
            unmatched.append(fname)

    return investor_files, mcap_file, all_stocks_file, unmatched


def _build_result_dataframe(
    investor_dfs: dict[str, pd.DataFrame],
    mcap_df: pd.DataFrame | None,
    all_stocks_df: pd.DataFrame | None,
    mode: str,
    unit_divisor: float = 100_000_000.0,
) -> pd.DataFrame:
    """
    선택된 모드('매수상위' -> G열 거래대금_매수 / '순매수상위' -> H열 거래대금_순매수)에 따라
    5개 투자자 데이터, 전종목시세(M열 시가총액), 전종목(C열 시장구분, D열 섹터->업종)을 병합
    """
    value_col = "거래대금_매수" if mode == "매수상위" else "거래대금_순매수"
    metric_label = "매수" if mode == "매수상위" else "순매수"
    investor_names = [inv for _, inv in INVESTOR_FILE_SPECS]

    merged: pd.DataFrame | None = None
    for inv in investor_names:
        sub = investor_dfs.get(inv)
        if sub is None or sub.empty:
            continue
        slim = sub[["종목코드", "종목명", value_col]].rename(columns={value_col: f"{inv}_{value_col}"})
        if merged is None:
            merged = slim.copy()
        else:
            merged = pd.merge(merged, slim, on="종목코드", how="outer", suffixes=("", "_dup"))
            if "종목명_dup" in merged.columns:
                merged["종목명"] = merged["종목명"].fillna("").replace("", np.nan).fillna(merged["종목명_dup"])
                merged.drop(columns=["종목명_dup"], inplace=True)

    if merged is None or merged.empty:
        return pd.DataFrame()

    for inv in investor_names:
        c_name = f"{inv}_{value_col}"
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
        merged["시장구분"] = merged["시장구분"].fillna("")
        merged["업종"] = merged["업종"].fillna("")
    else:
        merged["시장구분"] = ""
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

    inv_raw_cols = [f"{inv}_{value_col}" for inv in investor_names]
    merged["합계_원"] = merged[inv_raw_cols].sum(axis=1)
    merged["기관합계_원"] = merged[[f"{inv}_{value_col}" for inv in ["금융투자", "투신", "사모", "연기금"]]].sum(axis=1)

    res = pd.DataFrame()
    res["순위"] = 0
    res["종목코드"] = merged["종목코드"]
    res["종목명"] = merged["종목명"]
    res["시장구분"] = merged["시장구분"]
    res["업종"] = merged["업종"]
    res["시가총액(억원)"] = (merged["시가총액"] / unit_divisor).round(1)
    res[f"합계_{metric_label}(억원)"] = (merged["합계_원"] / unit_divisor).round(2)
    res[f"기관합계_{metric_label}(억원)"] = (merged["기관합계_원"] / unit_divisor).round(2)

    for inv in investor_names:
        res[f"{inv}_{metric_label}(억원)"] = (merged[f"{inv}_{value_col}"] / unit_divisor).round(2)

    res[f"시총대비_{metric_label}(%)"] = np.where(
        merged["시가총액"] > 0,
        (merged["합계_원"] / merged["시가총액"] * 100.0).round(3),
        0.0,
    )

    sort_col = f"합계_{metric_label}(억원)"
    res = res.sort_values(by=[sort_col, f"시총대비_{metric_label}(%)"], ascending=[False, False]).reset_index(drop=True)
    res["순위"] = np.arange(1, len(res) + 1)
    return res


def _to_formatted_xlsx_bytes(df: pd.DataFrame, sheet_name: str = "투자자별_순매수상위") -> bytes:
    """결과 DataFrame을 서식이 적용된 XLSX 바이트로 변환"""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet_name[:31]
    ws.freeze_panes = "A2"

    header_fill = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
    header_font = Font(name="맑은 고딕", size=10, bold=True, color="FFFFFF")
    body_font = Font(name="맑은 고딕", size=10, color="111827")
    pos_font = Font(name="맑은 고딕", size=10, bold=True, color="B91C1C")
    neg_font = Font(name="맑은 고딕", size=10, color="1D4ED8")
    zebra_fill = PatternFill(start_color="F8FAFC", end_color="F8FAFC", fill_type="solid")
    thin_side = Side(border_style="thin", color="CBD5E1")
    border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)

    headers = list(df.columns)
    ws.append(headers)
    ws.row_dimensions[1].height = 24
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = border

    for row_idx, row_vals in enumerate(df.itertuples(index=False), start=2):
        ws.append(list(row_vals))
        ws.row_dimensions[row_idx].height = 20
        for col_idx, (col_name, val) in enumerate(zip(headers, row_vals), start=1):
            cell = ws.cell(row=row_idx, column=col_idx)
            cell.font = body_font
            cell.border = border
            if row_idx % 2 == 1:
                cell.fill = zebra_fill

            if col_name in {"순위", "종목코드", "시장구분"}:
                cell.alignment = Alignment(horizontal="center", vertical="center")
                if col_name == "순위":
                    cell.number_format = "#,##0"
            elif col_name in {"종목명", "업종"}:
                cell.alignment = Alignment(horizontal="left", vertical="center")
            else:
                cell.alignment = Alignment(horizontal="right", vertical="center")
                if "(%)" in col_name:
                    cell.number_format = "0.000"
                elif "시가총액" in col_name:
                    cell.number_format = "#,##0.0"
                else:
                    cell.number_format = "#,##0.00"

                if isinstance(val, (int, float)) and ("매수" in col_name or "순매수" in col_name):
                    if val > 0:
                        cell.font = pos_font
                    elif val < 0:
                        cell.font = neg_font

    for col_idx, col_name in enumerate(headers, start=1):
        col_letter = get_column_letter(col_idx)
        sample_vals = [str(col_name)] + [str(v) for v in df[col_name].head(100).tolist()]
        max_len = max(len(s) for s in sample_vals)
        ws.column_dimensions[col_letter].width = min(34, max(11, int(max_len * 1.35) + 3))

    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf.getvalue()


def render():
    now = datetime.now(KST)
    today_str = now.strftime("%Y%m%d")

    st.markdown(f"## 📊 {MENU_NAME}")

    mode = st.radio(
        "집계 기준 선택",
        options=["매수상위", "순매수상위"],
        index=0,
        horizontal=True,
        key="top_buys_mode_radio",
    )

    col_name_used = "G열 (거래대금_매수)" if mode == "매수상위" else "H열 (거래대금_순매수)"
    output_filename = (
        f"투자자별_매수상위_{today_str}.XLSX"
        if mode == "매수상위"
        else f"투자자별_순매수상위_{today_str}.XLSX"
    )

    st.caption(
        f"선택 기준: **{mode}** → 투자자 5개 엑셀의 **{col_name_used}** 사용 | "
        f"다운로드 파일명: **`{output_filename}`**"
    )

    with st.expander("📁 업로드 파일 구조 안내", expanded=True):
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

    uploaded_files = st.file_uploader(
        "엑셀 파일들을 선택하거나 드래그하여 업로드하세요 (.xlsx / .xls)",
        type=["xlsx", "xls", "csv"],
        accept_multiple_files=True,
        key="top_buys_today_files",
    )

    if not uploaded_files:
        st.info("엑셀 파일들을 업로드하면 자동으로 분류 및 집계 후 다운로드 버튼을 제공합니다.")
        return

    investor_files, mcap_file, all_stocks_file, unmatched = _classify_uploaded_files(uploaded_files)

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

    if unmatched:
        st.warning(f"분류되지 않은 파일: {', '.join(unmatched)}")

    if not investor_files:
        st.error("최소 1개 이상의 투자자 엑셀 파일(1828, 1910, 1951, 2011, 2104)을 업로드해 주세요.")
        return

    try:
        investor_dfs: dict[str, pd.DataFrame] = {}
        for inv_name, f_obj in investor_files.items():
            raw_df = _read_excel_bytes(f_obj.getvalue(), f_obj.name or "")
            investor_dfs[inv_name] = _parse_investor_excel(raw_df, inv_name)

        mcap_df = None
        if mcap_file is not None:
            raw_mcap = _read_excel_bytes(mcap_file.getvalue(), mcap_file.name or "")
            mcap_df = _parse_market_cap_excel(raw_mcap)

        all_stocks_df = None
        if all_stocks_file is not None:
            raw_all = _read_excel_bytes(all_stocks_file.getvalue(), all_stocks_file.name or "")
            all_stocks_df = _parse_all_stocks_excel(raw_all)
    except Exception as exc:
        st.error(f"엑셀 처리 중 오류가 발생했습니다: {exc}")
        return

    result_df = _build_result_dataframe(
        investor_dfs=investor_dfs,
        mcap_df=mcap_df,
        all_stocks_df=all_stocks_df,
        mode=mode,
    )

    if result_df.empty:
        st.error("집계할 유효한 데이터가 없습니다.")
        return

    xlsx_bytes = _to_formatted_xlsx_bytes(result_df, sheet_name="투자자별_순매수상위")

    col_info, col_btn = st.columns([6, 4])
    with col_info:
        top_name = result_df.iloc[0]["종목명"]
        st.metric("집계 종목 수 / 1위 종목", f"{len(result_df):,}개 / {top_name}")
    with col_btn:
        st.download_button(
            label=f"📥 {output_filename} 다운로드",
            data=xlsx_bytes,
            file_name=output_filename,
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            use_container_width=True,
            type="primary",
            key="download_top_buys_today_xlsx",
        )

    st.dataframe(result_df, use_container_width=True, hide_index=True, height=620)
