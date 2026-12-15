# 17_Top_Buys_Today.py
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from io import BytesIO
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import quote_plus
from zoneinfo import ZoneInfo

import matplotlib.dates as mdates
import matplotlib.font_manager as fm
from matplotlib.backends.backend_pdf import PdfPages
import matplotlib.pyplot as plt
import numpy as np
import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import streamlit as st
import yfinance as yf

MENU_NAME = "투자자별 (순)매수상위"
KST = ZoneInfo("Asia/Seoul")
FNGUIDE_URL_TEMPLATE = "https://wcomp.fnguide.com/?c_id=AA&menu_type=01&cmp_cd={code}"
GOOGLE_SEARCH_URL_TEMPLATE = "https://www.google.com/search?q={query}"
TRADINGVIEW_URL_TEMPLATE = "https://kr.tradingview.com/chart/juv6fv8r/?symbol=KRX%3A{code}"

# (접두번호, 투자자명) — 파일명 패턴: "{prefix}_data_숫자4개_날짜"
INVESTOR_FILE_SPECS: list[tuple[str, str]] = [
    ("1", "금융투자"),
    ("2", "투신"),
    ("3", "사모"),
    ("4", "연기금"),
    ("5", "외국인"),
]
INVESTOR_ORDER: list[str] = ["금융투자", "투신", "사모", "연기금", "외국인"]
SHEET_ORDER_ALL: list[str] = [*INVESTOR_ORDER, "합계"]
RANK_COLUMNS_WITH_TOTAL: list[str] = [*INVESTOR_ORDER, "합계"]

STAGE_SORT_ORDER: dict[str, int] = {
    "1단계 (바닥/기초)": 1,
    "2단계 (상승 국면)": 2,
    "3단계 (천장/횡보)": 3,
    "4단계 (하락 국면)": 4,
    "데이터 부족": 99,
}

STAGE_VISUAL_STYLE: dict[str, dict[str, str]] = {
    "1단계 (바닥/기초)": {
        "line": "#10b981",
        "fill": "rgba(16, 185, 129, 0.10)",
        "pdf_fill": "#10b981",
        "short": "1단계 (S1)",
    },
    "2단계 (상승 국면)": {
        "line": "#22c55e",
        "fill": "rgba(34, 197, 94, 0.14)",
        "pdf_fill": "#22c55e",
        "short": "2단계 (S2)",
    },
    "3단계 (천장/횡보)": {
        "line": "#f59e0b",
        "fill": "rgba(245, 158, 11, 0.12)",
        "pdf_fill": "#f59e0b",
        "short": "3단계 (S3)",
    },
    "4단계 (하락 국면)": {
        "line": "#ef4444",
        "fill": "rgba(239, 68, 68, 0.12)",
        "pdf_fill": "#ef4444",
        "short": "4단계 (S4)",
    },
    "데이터 부족": {
        "line": "#94a3b8",
        "fill": "rgba(148, 163, 184, 0.08)",
        "pdf_fill": "#94a3b8",
        "short": "N/A",
    },
}


def _build_fnguide_url(code: str) -> str:
    clean_code = (code or "").strip().upper()
    return FNGUIDE_URL_TEMPLATE.format(code=clean_code)


def _build_google_search_url(code: str, name: str = "") -> str:
    clean_name = (name or "").strip()
    clean_code = (code or "").strip()
    query_text = clean_name if clean_name else clean_code
    return GOOGLE_SEARCH_URL_TEMPLATE.format(query=quote_plus(query_text))


def _build_tradingview_url(code: str) -> str:
    clean_code = (code or "").strip().upper()
    return TRADINGVIEW_URL_TEMPLATE.format(code=clean_code)


def _is_spac_stock(name: str = "", sector: str = "", market: str = "") -> bool:
    """스팩/스택 종목 여부 판별 (종목명·업종·시장구분에 스팩/스택/SPAC 포함 시 제외)"""
    combined = f"{name or ''} {sector or ''} {market or ''}".strip().lower()
    return bool(re.search(r"(스팩|스택|spac)", combined))


def _select_top_non_spac_rows(
    df: pd.DataFrame,
    market_map: dict[str, str],
    display_limit: int,
) -> pd.DataFrame:
    """
    정렬된 순위 DataFrame에서 스팩/스택 종목을 제외한 뒤
    각 투자자/구분별 출력 갯수(display_limit)만큼 순차적으로 채워 반환합니다.
    """
    if df is None or df.empty or display_limit <= 0:
        return pd.DataFrame(columns=df.columns if df is not None else [])

    keep_indices: list[int] = []
    for idx, row in df.iterrows():
        code_val = str(row[("종목 기본정보", "종목코드")] or "").strip()
        name_val = str(row[("종목 기본정보", "종목명")] or "").strip()
        sector_val = str(row[("종목 기본정보", "업종")] or "").strip()
        market_val = market_map.get(code_val, "")

        if _is_spac_stock(name=name_val, sector=sector_val, market=market_val):
            continue

        keep_indices.append(idx)
        if len(keep_indices) >= display_limit:
            break

    if not keep_indices:
        return df.iloc[0:0].copy()

    return df.loc[keep_indices].reset_index(drop=True)


def _build_investor_pdf_filename(mode: str, label: str, today_str: str) -> str:
    prefix = "투자자별 매수상위" if mode == "매수상위" else "투자자별 순매수상위"
    return f"{prefix}_{label}_{today_str}.pdf"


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


def _parse_base_info_excel(df: pd.DataFrame) -> pd.DataFrame:
    """
    기본정보(0_data_숫자4개_오늘날짜.xlsx) 파싱:
    A열(0): 종목코드(티커), B열(1): 종목명, M열(12): 시가총액
    """
    if df is None or df.empty:
        return pd.DataFrame(columns=["종목코드", "기본_종목명", "시가총액"])

    code_s = _normalize_code_series(_get_col_by_index(df, 0, "기본정보(0_data)"))
    name_s = _get_col_by_index(df, 1, "기본정보(0_data)").astype(str).str.strip()
    mcap_s = _to_numeric_series(_get_col_by_index(df, 12, "기본정보(0_data)"))

    out = pd.DataFrame({
        "종목코드": code_s,
        "기본_종목명": name_s,
        "시가총액": mcap_s,
    })
    out = out[out["종목코드"] != ""].drop_duplicates(subset=["종목코드"], keep="first").reset_index(drop=True)
    return out


def _parse_all_stocks_excel(df: pd.DataFrame) -> pd.DataFrame:
    """
    전종목.xlsx 파싱:
    A열(0): 종목코드, B열(1): 종목명, C열(2): 시장구분, D열(3): 섹터 -> 업종으로 사용
    """
    if df is None or df.empty:
        return pd.DataFrame(columns=["종목코드", "전종목_종목명", "시장구분", "업종"])

    code_s = _normalize_code_series(_get_col_by_index(df, 0, "전종목"))
    name_s = _get_col_by_index(df, 1, "전종목").astype(str).str.strip()
    market_s = _get_col_by_index(df, 2, "전종목").astype(str).str.strip()
    sector_s = _get_col_by_index(df, 3, "전종목").astype(str).str.strip()

    out = pd.DataFrame({
        "종목코드": code_s,
        "전종목_종목명": name_s,
        "시장구분": market_s,
        "업종": sector_s,
    })
    out = out[out["종목코드"] != ""].drop_duplicates(subset=["종목코드"], keep="first").reset_index(drop=True)
    return out


def _match_investor_prefix(filename_stem: str) -> str | None:
    """
    '1_data_숫자4개_날짜' ~ '5_data_숫자4개_날짜' 형식의 파일명을 투자자명으로 매핑.
    """
    stem = (filename_stem or "").strip().lower()
    for prefix_num, inv_name in INVESTOR_FILE_SPECS:
        pattern = rf"^{re.escape(prefix_num)}_data_\d{{4}}_"
        if re.match(pattern, stem):
            return inv_name
    return None


def _is_base_info_file(filename_stem: str, today_str: str) -> tuple[bool, bool]:
    """
    '0_data_숫자4개_오늘날짜' 패턴 매칭 여부 반환.
    반환: (패턴_일치_여부, 오늘날짜_일치_여부)
    """
    stem = (filename_stem or "").strip().lower()
    m = re.match(r"^0_data_\d{4}_(.+)$", stem)
    if not m:
        return False, False
    date_part = m.group(1)
    is_today = bool(today_str) and (today_str.lower() in date_part)
    return True, is_today


def _classify_stored_files(
    stored_files: dict[str, bytes],
    today_str: str,
) -> tuple[dict[str, tuple[str, bytes]], tuple[str, bytes] | None, tuple[str, bytes] | None, list[str]]:
    """
    세션에 누적 저장된 파일들을 투자자별(1_data_~5_data_), 기본정보(0_data_숫자4개_오늘날짜), 전종목으로 분류
    """
    investor_files: dict[str, tuple[str, bytes]] = {}
    today_base_file: tuple[str, bytes] | None = None
    fallback_base_file: tuple[str, bytes] | None = None
    all_stocks_file: tuple[str, bytes] | None = None
    unmatched: list[str] = []

    for fname, raw_bytes in stored_files.items():
        clean_name = (fname or "").strip()
        stem = Path(clean_name).stem.lower()
        matched = False

        inv_name = _match_investor_prefix(stem)
        if inv_name is not None:
            investor_files[inv_name] = (clean_name, raw_bytes)
            matched = True

        is_base_pat, is_today_match = _is_base_info_file(stem, today_str)
        if not matched and is_base_pat:
            if is_today_match:
                today_base_file = (clean_name, raw_bytes)
            elif fallback_base_file is None:
                fallback_base_file = (clean_name, raw_bytes)
            matched = True

        if not matched and "전종목" in clean_name:
            all_stocks_file = (clean_name, raw_bytes)
            matched = True

        if not matched:
            unmatched.append(clean_name)

    base_info_file = today_base_file or fallback_base_file
    return investor_files, base_info_file, all_stocks_file, unmatched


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
    base_info_df: pd.DataFrame | None,
    all_stocks_df: pd.DataFrame | None,
    mode: str,
    sort_investor: str,
    sort_metric: str,
    unit_divisor: float = 100_000_000.0,
) -> tuple[pd.DataFrame, dict[str, str]]:
    """
    1. 종목 기본정보: 종목코드, 종목명, 업종(전종목 D열 섹터), 시가총액(억원, 0_data M열)
    2. 시가총액 대비 (순)매수 순위: 금융투자, 투신, 사모, 연기금, 외국인, 합계
    3. (순)매수대금 순위: 금융투자, 투신, 사모, 연기금, 외국인, 합계
    선택된 투자자 및 순위 기준 오름차순(1위부터) 정렬
    반환: (순위 DataFrame, 종목코드 -> 시장구분 딕셔너리)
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
        return pd.DataFrame(), {}

    for inv in INVESTOR_ORDER:
        c_name = f"{inv}_val"
        if c_name not in merged.columns:
            merged[c_name] = 0.0
        else:
            merged[c_name] = merged[c_name].fillna(0.0)

    merged["합계_val"] = sum(merged[f"{inv}_val"] for inv in INVESTOR_ORDER)

    if all_stocks_df is not None and not all_stocks_df.empty:
        merged = pd.merge(merged, all_stocks_df, on="종목코드", how="left")
        merged["종목명"] = (
            merged["전종목_종목명"]
            .fillna("")
            .replace("", np.nan)
            .fillna(merged["종목명"])
        )
        merged["시장구분"] = merged["시장구분"].fillna("").replace("", "KRX")
        merged["업종"] = merged["업종"].fillna("")
    else:
        merged["시장구분"] = "KRX"
        merged["업종"] = ""

    if base_info_df is not None and not base_info_df.empty:
        merged = pd.merge(merged, base_info_df, on="종목코드", how="left")
        merged["종목명"] = (
            merged["종목명"]
            .fillna("")
            .replace("", np.nan)
            .fillna(merged["기본_종목명"])
            .fillna(merged["종목코드"])
        )
        merged["시가총액"] = merged["시가총액"].fillna(0.0)
    else:
        merged["종목명"] = merged["종목명"].fillna("").replace("", np.nan).fillna(merged["종목코드"])
        merged["시가총액"] = 0.0

    market_map = dict(zip(merged["종목코드"].astype(str), merged["시장구분"].astype(str)))

    col_tuples: list[tuple[str, str]] = [
        ("종목 기본정보", "종목코드"),
        ("종목 기본정보", "종목명"),
        ("종목 기본정보", "업종"),
        ("종목 기본정보", "시가총액(억원)"),
    ]
    for col_lbl in RANK_COLUMNS_WITH_TOTAL:
        col_tuples.append((mcap_rank_group, col_lbl))
    for col_lbl in RANK_COLUMNS_WITH_TOTAL:
        col_tuples.append((amt_rank_group, col_lbl))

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

    total_ratio_s = np.where(
        merged["시가총액"] > 0,
        merged["합계_val"] / merged["시가총액"],
        np.nan,
    )
    res[(mcap_rank_group, "합계")] = _compute_desc_rank(pd.Series(total_ratio_s, index=merged.index))

    for inv in INVESTOR_ORDER:
        res[(amt_rank_group, inv)] = _compute_desc_rank(merged[f"{inv}_val"])

    res[(amt_rank_group, "합계")] = _compute_desc_rank(merged["합계_val"])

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

    return res, market_map


def _format_sector_stats_summary(df: pd.DataFrame) -> str:
    """표시된 종목들의 업종(섹터)별 종목 수 통계를 '업종명 N' 형태로 요약"""
    if df is None or df.empty:
        return "업종 정보 없음"
    sector_s = df[("종목 기본정보", "업종")].astype(str).str.strip().replace("", "미분류")
    counts = sector_s.value_counts()
    parts = [f"{sec} {int(cnt)}" for sec, cnt in counts.items()]
    return " · ".join(parts)


def _write_single_rank_sheet(
    ws,
    df: pd.DataFrame,
    mode: str,
    sheet_label: str,
) -> None:
    """
    단일 워크시트에 업종별 갯수 통계, 2단 병합 헤더 및 순위 데이터를 기록:
    1행: 업종별 갯수 통계 요약 배너
    2행: 그룹 헤더 (종목 기본정보 / 시가총액 대비 순위 / 매수대금 순위)
    3행: 세부 컬럼 헤더
    4행~: 종목 데이터
    """
    ws.freeze_panes = "G4"

    mcap_rank_group = "시가총액 대비 매수 순위" if mode == "매수상위" else "시가총액 대비 순매수 순위"
    amt_rank_group = "매수대금 순위" if mode == "매수상위" else "순매수대금 순위"

    thin_side = Side(border_style="thin", color="CBD5E1")
    med_divider = Side(border_style="medium", color="475569")

    sector_summary = _format_sector_stats_summary(df)
    stats_text = f"[{sheet_label}] 업종별 갯수 통계 (스팩/스택 제외, {len(df):,}개 종목): {sector_summary}"
    ws.row_dimensions[1].height = 24
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=18)
    stats_fill = PatternFill(start_color="EFF6FF", end_color="EFF6FF", fill_type="solid")
    stats_font = Font(name="맑은 고딕", size=9.5, bold=True, color="1E3A8A")
    for c_idx in range(1, 19):
        scell = ws.cell(row=1, column=c_idx)
        if c_idx == 1:
            scell.value = stats_text
        scell.fill = stats_fill
        scell.font = stats_font
        scell.alignment = Alignment(
            horizontal="left",
            vertical="center",
            wrap_text=True,
        )
        scell.border = Border(
            left=thin_side,
            right=thin_side,
            top=thin_side,
            bottom=med_divider,
        )

    group_specs = [
        (1, 6, f"종목 기본정보 ({sheet_label})", "164E63"),
        (7, 12, mcap_rank_group, "0F766E"),
        (13, 18, amt_rank_group, "15803D"),
    ]
    ws.row_dimensions[2].height = 24
    for start_col, end_col, title_text, hex_bg in group_specs:
        ws.merge_cells(start_row=2, start_column=start_col, end_row=2, end_column=end_col)
        fill = PatternFill(start_color=hex_bg, end_color=hex_bg, fill_type="solid")
        font = Font(name="맑은 고딕", size=10, bold=True, color="FFFFFF")
        for c_idx in range(start_col, end_col + 1):
            cell = ws.cell(row=2, column=c_idx)
            if c_idx == start_col:
                cell.value = title_text
            cell.fill = fill
            cell.font = font
            cell.alignment = Alignment(horizontal="center", vertical="center")
            cell.border = Border(
                left=med_divider if c_idx in {7, 13} else thin_side,
                right=thin_side,
                top=thin_side,
                bottom=thin_side,
            )

    orig_sub_headers = [col_tuple[1] for col_tuple in df.columns]
    sub_headers = [
        orig_sub_headers[0],
        orig_sub_headers[1],
        orig_sub_headers[2],
        "FnGuide",
        "구글검색",
        *orig_sub_headers[3:],
    ]

    ws.row_dimensions[3].height = 22
    for c_idx, h_text in enumerate(sub_headers, start=1):
        cell = ws.cell(row=3, column=c_idx, value=h_text)
        bg_hex = "1E293B" if c_idx <= 12 else "1D4ED8"
        cell.fill = PatternFill(start_color=bg_hex, end_color=bg_hex, fill_type="solid")
        cell.font = Font(name="맑은 고딕", size=10, bold=True, color="FFFFFF")
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = Border(
            left=med_divider if c_idx in {7, 13} else thin_side,
            right=thin_side,
            top=thin_side,
            bottom=med_divider,
        )

    body_font = Font(name="맑은 고딕", size=10, color="111827")
    fnguide_link_font = Font(name="맑은 고딕", size=10, bold=True, color="0369A1", underline="single")
    google_link_font = Font(name="맑은 고딕", size=10, bold=True, color="047857", underline="single")
    top_rank_fill = PatternFill(start_color="FEF9C3", end_color="FEF9C3", fill_type="solid")
    top_rank_font = Font(name="맑은 고딕", size=10, bold=True, color="B91C1C")
    zebra_fill = PatternFill(start_color="F8FAFC", end_color="F8FAFC", fill_type="solid")

    for r_offset, row_vals in enumerate(df.itertuples(index=False), start=4):
        ws.row_dimensions[r_offset].height = 20
        code_val = str(row_vals[0] or "").strip()
        name_val = str(row_vals[1] or "").strip()
        fnguide_url = _build_fnguide_url(code_val)
        google_url = _build_google_search_url(code_val, name_val)

        fnguide_label = f"FnGuide-{name_val}" if name_val else "FnGuide"
        google_label = f"{name_val}-구글검색" if name_val else "구글검색"

        expanded_vals = [
            row_vals[0],
            row_vals[1],
            row_vals[2],
            fnguide_label,
            google_label,
            *row_vals[3:],
        ]

        for c_idx, val in enumerate(expanded_vals, start=1):
            cell = ws.cell(row=r_offset, column=c_idx, value=val)
            cell.font = body_font
            if r_offset % 2 == 0:
                cell.fill = zebra_fill

            cell.border = Border(
                left=med_divider if c_idx in {7, 13} else thin_side,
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
                cell.alignment = Alignment(horizontal="left", vertical="center")
                if code_val:
                    cell.hyperlink = fnguide_url
                    cell.font = fnguide_link_font
            elif c_idx == 5:
                cell.alignment = Alignment(horizontal="left", vertical="center")
                if name_val or code_val:
                    cell.hyperlink = google_url
                    cell.font = google_link_font
            elif c_idx == 6:
                cell.alignment = Alignment(horizontal="right", vertical="center")
                cell.number_format = "#,##0"
            else:
                cell.alignment = Alignment(horizontal="center", vertical="center")
                cell.number_format = "#,##0"
                if isinstance(val, (int, float)) and 1 <= val <= 10:
                    cell.fill = top_rank_fill
                    cell.font = top_rank_font

    col_widths = {1: 12, 2: 20, 3: 18, 4: 22, 5: 22, 6: 15}
    for c_idx in range(1, len(sub_headers) + 1):
        col_letter = get_column_letter(c_idx)
        ws.column_dimensions[col_letter].width = col_widths.get(c_idx, 11)


def _write_sector_stats_sheet(
    ws,
    sheet_dfs_by_label: dict[str, pd.DataFrame],
    mode: str,
    sort_metric: str,
    display_limit: int,
) -> None:
    """
    금융투자 ~ 합계 시트 각각의 실제 출력 자료를 바탕으로
    업종별 종목 수·비중 매트릭스 및 시트별 TOP 5 업종 요약을 '통계' 시트에 기록합니다.
    """
    counts_by_sheet: dict[str, pd.Series] = {}
    totals_by_sheet: dict[str, int] = {}
    all_sectors: set[str] = set()

    for label in SHEET_ORDER_ALL:
        s_df = sheet_dfs_by_label.get(label)
        if s_df is None or s_df.empty or ("종목 기본정보", "업종") not in s_df.columns:
            counts_by_sheet[label] = pd.Series(dtype=int)
            totals_by_sheet[label] = 0
            continue
        sec_s = s_df[("종목 기본정보", "업종")].astype(str).str.strip().replace("", "미분류")
        vc = sec_s.value_counts()
        counts_by_sheet[label] = vc
        totals_by_sheet[label] = int(len(s_df))
        all_sectors.update(vc.index.tolist())

    if not all_sectors:
        ws.cell(row=1, column=1, value="업종별 통계를 집계할 데이터가 없습니다.")
        return

    rows_data: list[dict] = []
    for sec in all_sectors:
        per_sheet = {lbl: int(counts_by_sheet[lbl].get(sec, 0)) for lbl in SHEET_ORDER_ALL}
        inv_sum = sum(per_sheet[inv] for inv in INVESTOR_ORDER)
        present_sheets = sum(1 for lbl in SHEET_ORDER_ALL if per_sheet[lbl] > 0)
        rows_data.append({
            "업종": sec,
            **per_sheet,
            "5투자자_누적": inv_sum,
            "출현시트수": present_sheets,
        })

    rows_data.sort(
        key=lambda r: (-r["합계"], -r["5투자자_누적"], -r["출현시트수"], r["업종"])
    )

    top3_cutoff: dict[str, int | None] = {}
    for lbl in SHEET_ORDER_ALL:
        pos_vals = sorted({int(r[lbl]) for r in rows_data if r[lbl] > 0}, reverse=True)
        top3_cutoff[lbl] = pos_vals[min(2, len(pos_vals) - 1)] if pos_vals else None

    ws.freeze_panes = "C5"

    thin_side = Side(border_style="thin", color="CBD5E1")
    med_divider = Side(border_style="medium", color="475569")
    total_cols = 16

    ws.row_dimensions[1].height = 26
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=total_cols)
    banner_fill = PatternFill(start_color="EFF6FF", end_color="EFF6FF", fill_type="solid")
    banner_font = Font(name="맑은 고딕", size=11, bold=True, color="1E3A8A")
    title_str = (
        f"[업종별 통계] 투자자별 {mode} ({sort_metric} 기준 · 스팩/스택 제외 · "
        f"시트별 최대 {display_limit:,}개 기준)"
    )
    for c_idx in range(1, total_cols + 1):
        cell = ws.cell(row=1, column=c_idx)
        if c_idx == 1:
            cell.value = title_str
        cell.fill = banner_fill
        cell.font = banner_font
        cell.alignment = Alignment(horizontal="left", vertical="center")
        cell.border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)

    ws.row_dimensions[2].height = 20
    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=total_cols)
    sub_fill = PatternFill(start_color="F8FAFC", end_color="F8FAFC", fill_type="solid")
    sub_font = Font(name="맑은 고딕", size=9.5, color="334155")
    sub_str = (
        f"집계 시트: 금융투자 · 투신 · 사모 · 연기금 · 외국인 · 합계  |  "
        f"전체 고유 업종: {len(rows_data):,}개  |  "
        f"정렬 기준: 합계 시트 종목 수 → 5개 투자자 누적 → 출현 시트 수 내림차순"
    )
    for c_idx in range(1, total_cols + 1):
        cell = ws.cell(row=2, column=c_idx)
        if c_idx == 1:
            cell.value = sub_str
        cell.fill = sub_fill
        cell.font = sub_font
        cell.alignment = Alignment(horizontal="left", vertical="center")
        cell.border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=med_divider)

    group_specs = [
        (1, 2, "업종 구분", "164E63"),
        (3, 8, "시트별 업종 종목 수 (개)", "0F766E"),
        (9, 10, "종합 집계", "334155"),
        (11, 16, "시트별 업종 비중 (%)", "15803D"),
    ]
    ws.row_dimensions[3].height = 24
    for start_col, end_col, g_title, hex_bg in group_specs:
        ws.merge_cells(start_row=3, start_column=start_col, end_row=3, end_column=end_col)
        g_fill = PatternFill(start_color=hex_bg, end_color=hex_bg, fill_type="solid")
        g_font = Font(name="맑은 고딕", size=10, bold=True, color="FFFFFF")
        for c_idx in range(start_col, end_col + 1):
            cell = ws.cell(row=3, column=c_idx)
            if c_idx == start_col:
                cell.value = g_title
            cell.fill = g_fill
            cell.font = g_font
            cell.alignment = Alignment(horizontal="center", vertical="center")
            cell.border = Border(
                left=med_divider if c_idx in {3, 9, 11} else thin_side,
                right=thin_side,
                top=thin_side,
                bottom=thin_side,
            )

    sub_headers = [
        "순위",
        "업종",
        *SHEET_ORDER_ALL,
        "5투자자 누적",
        "출현시트(/6)",
        *[f"{lbl}(%)" for lbl in SHEET_ORDER_ALL],
    ]
    ws.row_dimensions[4].height = 22
    for c_idx, h_text in enumerate(sub_headers, start=1):
        cell = ws.cell(row=4, column=c_idx, value=h_text)
        if c_idx <= 8:
            bg_hex = "1E293B"
        elif c_idx <= 10:
            bg_hex = "475569"
        else:
            bg_hex = "1D4ED8"
        cell.fill = PatternFill(start_color=bg_hex, end_color=bg_hex, fill_type="solid")
        cell.font = Font(name="맑은 고딕", size=9.5, bold=True, color="FFFFFF")
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = Border(
            left=med_divider if c_idx in {3, 9, 11} else thin_side,
            right=thin_side,
            top=thin_side,
            bottom=med_divider,
        )

    body_font = Font(name="맑은 고딕", size=10, color="111827")
    bold_body_font = Font(name="맑은 고딕", size=10, bold=True, color="111827")
    muted_font = Font(name="맑은 고딕", size=10, color="94A3B8")
    top_fill = PatternFill(start_color="FEF9C3", end_color="FEF9C3", fill_type="solid")
    top_font = Font(name="맑은 고딕", size=10, bold=True, color="B91C1C")
    zebra_fill = PatternFill(start_color="F8FAFC", end_color="F8FAFC", fill_type="solid")
    total_fill = PatternFill(start_color="E2E8F0", end_color="E2E8F0", fill_type="solid")
    total_font = Font(name="맑은 고딕", size=10, bold=True, color="0F172A")

    for idx_r, row_dict in enumerate(rows_data, start=1):
        r_num = 4 + idx_r
        ws.row_dimensions[r_num].height = 20

        counts_vals = [int(row_dict[lbl]) for lbl in SHEET_ORDER_ALL]
        ratio_vals = [
            (int(row_dict[lbl]) / totals_by_sheet[lbl]) if totals_by_sheet[lbl] > 0 else 0.0
            for lbl in SHEET_ORDER_ALL
        ]
        row_values = [
            idx_r,
            row_dict["업종"],
            *counts_vals,
            int(row_dict["5투자자_누적"]),
            int(row_dict["출현시트수"]),
            *ratio_vals,
        ]

        for c_idx, val in enumerate(row_values, start=1):
            cell = ws.cell(row=r_num, column=c_idx, value=val)
            cell.font = body_font
            if r_num % 2 == 0:
                cell.fill = zebra_fill
            cell.border = Border(
                left=med_divider if c_idx in {3, 9, 11} else thin_side,
                right=thin_side,
                top=thin_side,
                bottom=thin_side,
            )

            if c_idx == 1:
                cell.alignment = Alignment(horizontal="center", vertical="center")
                cell.number_format = "#,##0"
            elif c_idx == 2:
                cell.alignment = Alignment(horizontal="left", vertical="center")
                cell.font = bold_body_font
            elif 3 <= c_idx <= 8:
                lbl = SHEET_ORDER_ALL[c_idx - 3]
                cell.alignment = Alignment(horizontal="center", vertical="center")
                cell.number_format = "#,##0"
                cutoff = top3_cutoff.get(lbl)
                if val == 0:
                    cell.font = muted_font
                elif cutoff is not None and val >= cutoff:
                    cell.fill = top_fill
                    cell.font = top_font
            elif c_idx in {9, 10}:
                cell.alignment = Alignment(horizontal="center", vertical="center")
                cell.number_format = "#,##0"
                cell.font = bold_body_font if val > 0 else muted_font
            else:
                cell.alignment = Alignment(horizontal="right", vertical="center")
                cell.number_format = "0.0%"
                if val == 0:
                    cell.font = muted_font

    total_row = 5 + len(rows_data)
    ws.row_dimensions[total_row].height = 22
    total_inv_sum = sum(totals_by_sheet[inv] for inv in INVESTOR_ORDER)
    total_row_vals = [
        "",
        "합계 (총 종목 수)",
        *[totals_by_sheet[lbl] for lbl in SHEET_ORDER_ALL],
        total_inv_sum,
        f"{len(rows_data)}개 업종",
        *[1.0 if totals_by_sheet[lbl] > 0 else 0.0 for lbl in SHEET_ORDER_ALL],
    ]
    for c_idx, val in enumerate(total_row_vals, start=1):
        cell = ws.cell(row=total_row, column=c_idx, value=val)
        cell.fill = total_fill
        cell.font = total_font
        cell.border = Border(
            left=med_divider if c_idx in {3, 9, 11} else thin_side,
            right=thin_side,
            top=med_divider,
            bottom=med_divider,
        )
        if c_idx == 2:
            cell.alignment = Alignment(horizontal="left", vertical="center")
        elif 3 <= c_idx <= 9:
            cell.alignment = Alignment(horizontal="center", vertical="center")
            cell.number_format = "#,##0"
        elif c_idx == 10:
            cell.alignment = Alignment(horizontal="center", vertical="center")
        elif c_idx >= 11:
            cell.alignment = Alignment(horizontal="right", vertical="center")
            cell.number_format = "0.0%"
        else:
            cell.alignment = Alignment(horizontal="center", vertical="center")

    summary_title_row = total_row + 3
    ws.row_dimensions[summary_title_row].height = 24
    ws.merge_cells(start_row=summary_title_row, start_column=1, end_row=summary_title_row, end_column=total_cols)
    for c_idx in range(1, total_cols + 1):
        cell = ws.cell(row=summary_title_row, column=c_idx)
        if c_idx == 1:
            cell.value = "📌 시트별 상위 업종 TOP 5 요약 (금융투자 → 합계)"
        cell.fill = PatternFill(start_color="164E63", end_color="164E63", fill_type="solid")
        cell.font = Font(name="맑은 고딕", size=10, bold=True, color="FFFFFF")
        cell.alignment = Alignment(horizontal="left", vertical="center")
        cell.border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)

    summary_hdr_row = summary_title_row + 1
    ws.row_dimensions[summary_hdr_row].height = 22
    summary_col_specs = [
        (1, 2, "시트명"),
        (3, 3, "종목 수"),
        (4, 4, "고유 업종"),
        (5, 6, "1위 업종"),
        (7, 8, "2위 업종"),
        (9, 10, "3위 업종"),
        (11, 12, "4위 업종"),
        (13, 14, "5위 업종"),
        (15, 16, "TOP 5 합계 비중"),
    ]
    for sc, ec, h_lbl in summary_col_specs:
        if ec > sc:
            ws.merge_cells(start_row=summary_hdr_row, start_column=sc, end_row=summary_hdr_row, end_column=ec)
        for c_idx in range(sc, ec + 1):
            cell = ws.cell(row=summary_hdr_row, column=c_idx)
            if c_idx == sc:
                cell.value = h_lbl
            cell.fill = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
            cell.font = Font(name="맑은 고딕", size=9.5, bold=True, color="FFFFFF")
            cell.alignment = Alignment(horizontal="center", vertical="center")
            cell.border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=med_divider)

    for s_offset, lbl in enumerate(SHEET_ORDER_ALL, start=1):
        r_num = summary_hdr_row + s_offset
        ws.row_dimensions[r_num].height = 22
        vc = counts_by_sheet[lbl]
        tot_n = totals_by_sheet[lbl]
        top5_items = list(vc.head(5).items())
        top5_cnt_sum = sum(int(cnt) for _, cnt in top5_items)
        top5_ratio = (top5_cnt_sum / tot_n) if tot_n > 0 else 0.0

        top5_strs: list[str] = []
        for idx_t in range(5):
            if idx_t < len(top5_items):
                sec_name, sec_cnt = top5_items[idx_t]
                sec_pct = (int(sec_cnt) / tot_n * 100.0) if tot_n > 0 else 0.0
                top5_strs.append(f"{sec_name} ({int(sec_cnt)}개, {sec_pct:.1f}%)")
            else:
                top5_strs.append("-")

        row_blocks = [
            (1, 2, lbl, "center", None, bold_body_font),
            (3, 3, tot_n, "center", "#,##0", body_font),
            (4, 4, int(len(vc)), "center", "#,##0", body_font),
            (5, 6, top5_strs[0], "left", None, top_font if top5_strs[0] != "-" else muted_font),
            (7, 8, top5_strs[1], "left", None, body_font if top5_strs[1] != "-" else muted_font),
            (9, 10, top5_strs[2], "left", None, body_font if top5_strs[2] != "-" else muted_font),
            (11, 12, top5_strs[3], "left", None, body_font if top5_strs[3] != "-" else muted_font),
            (13, 14, top5_strs[4], "left", None, body_font if top5_strs[4] != "-" else muted_font),
            (15, 16, top5_ratio, "center", "0.0%", bold_body_font),
        ]
        for sc, ec, val, h_align, num_fmt, fnt in row_blocks:
            if ec > sc:
                ws.merge_cells(start_row=r_num, start_column=sc, end_row=r_num, end_column=ec)
            for c_idx in range(sc, ec + 1):
                cell = ws.cell(row=r_num, column=c_idx)
                if c_idx == sc:
                    cell.value = val
                cell.font = fnt
                if lbl == "합계":
                    cell.fill = total_fill
                elif r_num % 2 == 0:
                    cell.fill = zebra_fill
                if sc == 5 and top5_strs[0] != "-" and lbl != "합계":
                    cell.fill = top_fill
                cell.alignment = Alignment(horizontal=h_align, vertical="center", wrap_text=True)
                if num_fmt:
                    cell.number_format = num_fmt
                cell.border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)

    col_widths = {
        1: 8,
        2: 24,
        3: 11,
        4: 11,
        5: 12,
        6: 12,
        7: 12,
        8: 12,
        9: 13,
        10: 12,
        11: 12,
        12: 12,
        13: 12,
        14: 12,
        15: 12,
        16: 12,
    }
    for c_idx, width in col_widths.items():
        ws.column_dimensions[get_column_letter(c_idx)].width = width


def _export_multi_sheet_xlsx(
    investor_dfs: dict[str, pd.DataFrame],
    base_info_df: pd.DataFrame | None,
    all_stocks_df: pd.DataFrame | None,
    mode: str,
    sort_metric: str,
    display_limit: int,
) -> bytes:
    """
    단일 엑셀 워크북에 시트 순서대로 생성 (스팩/스택 종목 제외 후 각 시트별 출력갯수만큼 채움):
    1) 통계 (금융투자~합계 업종별 통계 집계),
    2) 금융투자, 3) 투신, 4) 사모, 5) 연기금, 6) 외국인, 7) 합계
    """
    wb = openpyxl.Workbook()
    stats_ws = wb.active
    stats_ws.title = "통계"

    sheet_dfs_by_label: dict[str, pd.DataFrame] = {}

    for sheet_label in SHEET_ORDER_ALL:
        ws = wb.create_sheet(title=sheet_label)

        sheet_df, m_map = _build_rank_dataframe(
            investor_dfs=investor_dfs,
            base_info_df=base_info_df,
            all_stocks_df=all_stocks_df,
            mode=mode,
            sort_investor=sheet_label,
            sort_metric=sort_metric,
        )
        if sheet_df.empty:
            ws.cell(row=1, column=1, value=f"[{sheet_label}] 집계할 데이터가 없습니다.")
            sheet_dfs_by_label[sheet_label] = pd.DataFrame()
            continue

        sliced_sheet_df = _select_top_non_spac_rows(sheet_df, m_map, display_limit)
        sheet_dfs_by_label[sheet_label] = sliced_sheet_df
        _write_single_rank_sheet(ws, sliced_sheet_df, mode=mode, sheet_label=sheet_label)

    _write_sector_stats_sheet(
        ws=stats_ws,
        sheet_dfs_by_label=sheet_dfs_by_label,
        mode=mode,
        sort_metric=sort_metric,
        display_limit=display_limit,
    )

    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf.getvalue()


# ==============================================================================
# 13_RS.py 기준 Mansfield RS & 스탠 와인스타인 4단계 차트 및 PDF 생성 로직
# ==============================================================================
def _normalize_market_label(raw_market: str) -> str:
    m = (raw_market or "").strip().upper()
    if "KOSDAQ" in m or "코스닥" in m or m in {"KQ", "KOSDAQ GLOBAL"}:
        return "KOSDAQ GLOBAL" if ("GLOBAL" in m or "글로벌" in m) else "KOSDAQ"
    if "KOSPI" in m or "코스피" in m or m in {"KS", "STK", "유가증권"}:
        return "KOSPI"
    if "KONEX" in m or "코넥스" in m:
        return "KONEX"
    return raw_market.strip() if raw_market else "KRX"


def _is_kosdaq_market(market: str) -> bool:
    m = (market or "").strip().upper()
    return "KOSDAQ" in m or "코스닥" in m or m == "KQ"


@st.cache_data(ttl=1800, show_spinner=False)
def _fetch_index_history(fdr_symbol: str, yf_symbol: str) -> pd.Series:
    try:
        import FinanceDataReader as fdr

        idx_df = fdr.DataReader(fdr_symbol)
        if isinstance(idx_df, pd.DataFrame) and not idx_df.empty and "Close" in idx_df.columns:
            idx_df.index = pd.to_datetime(idx_df.index)
            idx_df = idx_df.loc[~idx_df.index.duplicated(keep="last")].sort_index()
            cutoff = idx_df.index.max() - pd.DateOffset(years=3, months=2)
            s = pd.to_numeric(idx_df.loc[idx_df.index >= cutoff, "Close"], errors="coerce").dropna()
            if len(s) >= 30:
                return s
    except Exception:
        pass

    try:
        yf_df = yf.download(yf_symbol, period="3y", auto_adjust=True, progress=False)
        if isinstance(yf_df, pd.DataFrame) and not yf_df.empty:
            if isinstance(yf_df.columns, pd.MultiIndex):
                yf_df.columns = yf_df.columns.get_level_values(0)
            yf_df.index = pd.to_datetime(yf_df.index)
            yf_df = yf_df.loc[~yf_df.index.duplicated(keep="last")].sort_index()
            if "Close" in yf_df.columns:
                s = pd.to_numeric(yf_df["Close"], errors="coerce").dropna()
                if not s.empty:
                    return s
    except Exception:
        pass

    return pd.Series(dtype=float)


@st.cache_data(ttl=1800, show_spinner=False)
def _fetch_stock_ohlcv_history(code: str, market: str) -> pd.DataFrame:
    df = pd.DataFrame()
    is_direct_ticker = "." in code or not code.isalnum()

    if not is_direct_ticker:
        try:
            import FinanceDataReader as fdr

            fdr_df = fdr.DataReader(code)
            if isinstance(fdr_df, pd.DataFrame) and not fdr_df.empty and "Close" in fdr_df.columns:
                df = fdr_df.copy()
        except Exception:
            pass

    if df.empty:
        if is_direct_ticker:
            yf_candidates = [code]
        else:
            suffixes = [".KS", ".KQ"]
            if _is_kosdaq_market(market):
                suffixes = [".KQ", ".KS"]
            yf_candidates = [f"{code}{sfx}" for sfx in suffixes]

        for sym in yf_candidates:
            try:
                yf_df = yf.download(sym, period="3y", auto_adjust=True, progress=False)
                if isinstance(yf_df, pd.DataFrame) and not yf_df.empty:
                    if isinstance(yf_df.columns, pd.MultiIndex):
                        yf_df.columns = yf_df.columns.get_level_values(0)
                    if "Close" in yf_df.columns:
                        df = yf_df.copy()
                        break
            except Exception:
                continue

    if df.empty or "Close" not in df.columns:
        return pd.DataFrame(columns=["Close", "Volume"])

    df.index = pd.to_datetime(df.index)
    df = df.loc[~df.index.duplicated(keep="last")].sort_index()
    cutoff = df.index.max() - pd.DateOffset(years=3, months=2)
    sub = df.loc[df.index >= cutoff].copy()

    close_s = pd.to_numeric(sub["Close"], errors="coerce")
    vol_s = (
        pd.to_numeric(sub["Volume"], errors="coerce").fillna(0.0)
        if "Volume" in sub.columns
        else pd.Series(0.0, index=sub.index)
    )
    return pd.DataFrame({"Close": close_s, "Volume": vol_s}).dropna(subset=["Close"])


def _compute_mansfield_rs(
    s_series: pd.Series,
    bench_daily: pd.Series,
    timeframe: str,
) -> tuple[pd.Series, pd.Series]:
    s_clean = pd.to_numeric(s_series, errors="coerce").ffill().bfill()
    if bench_daily is None or bench_daily.empty:
        zeros = pd.Series(0.0, index=s_series.index, dtype=float)
        ones = pd.Series(1.0, index=s_series.index, dtype=float)
        return zeros, ones

    b_clean = pd.to_numeric(bench_daily, errors="coerce").ffill().bfill()
    if timeframe == "주봉":
        bench_aligned = b_clean.resample("W-FRI").last().ffill().bfill().reindex(s_series.index).ffill().bfill()
        rs_window = 52
        min_p = 12
    else:
        bench_aligned = b_clean.reindex(s_series.index).ffill().bfill()
        rs_window = 252
        min_p = 60

    rs_ratio = s_clean / bench_aligned.replace(0.0, np.nan)
    rs_ratio = rs_ratio.replace([np.inf, -np.inf], np.nan).ffill().bfill()

    rs_ma = rs_ratio.rolling(window=rs_window, min_periods=min_p).mean()
    mrs = ((rs_ratio / rs_ma.replace(0.0, np.nan)) - 1.0) * 100.0
    mrs = (
        mrs.replace([np.inf, -np.inf], np.nan)
        .interpolate(method="linear", limit_direction="both")
        .fillna(0.0)
    )

    t_ret = s_clean.pct_change(1)
    b_ret = bench_aligned.pct_change(1)
    denom = np.where(b_ret.abs() >= 1e-5, b_ret, np.where(b_ret >= 0, 1e-5, -1e-5))
    rs_1p_ratio = pd.Series(t_ret.to_numpy(dtype=float) / denom, index=s_series.index, dtype=float)
    rs_1p_ratio = (
        rs_1p_ratio.replace([np.inf, -np.inf], np.nan)
        .interpolate(method="linear", limit_direction="both")
        .fillna(1.0)
    )
    return mrs, rs_1p_ratio


def _classify_stage_sequence(price_s: pd.Series, ma_s: pd.Series, slope_lookback: int) -> list[str]:
    stages: list[str] = []
    closes = price_s.to_numpy(dtype=float)
    mas = ma_s.to_numpy(dtype=float)
    prev_trend: str | None = None

    for i in range(len(price_s)):
        c_val = closes[i]
        m_val = mas[i]
        prev_idx = max(0, i - slope_lookback)
        prev_m = mas[prev_idx]

        if not (np.isfinite(c_val) and np.isfinite(m_val) and np.isfinite(prev_m)) or m_val <= 0:
            stages.append("데이터 부족")
            continue

        ma_slope_pct = ((m_val - prev_m) / prev_m * 100.0) if prev_m > 0 else 0.0

        if c_val >= m_val and ma_slope_pct > 0.15:
            stage = "2단계 (상승 국면)"
            prev_trend = "2단계"
        elif c_val < m_val and ma_slope_pct < -0.15:
            stage = "4단계 (하락 국면)"
            prev_trend = "4단계"
        else:
            if prev_trend == "2단계":
                stage = "3단계 (천장/횡보)"
            elif prev_trend == "4단계":
                stage = "1단계 (바닥/기초)"
            else:
                stage = "3단계 (천장/횡보)" if c_val >= m_val else "1단계 (바닥/기초)"

        stages.append(stage)

    return stages


def _build_stage_blocks(price_s: pd.Series, stages: list[str]) -> list[dict]:
    blocks: list[dict] = []
    if len(price_s) == 0 or not stages:
        return blocks

    start_idx = 0
    cur_stage = stages[0]
    for i in range(1, len(stages)):
        if stages[i] != cur_stage:
            blocks.append({
                "stage": cur_stage,
                "start_idx": start_idx,
                "end_idx": i - 1,
                "start_date": price_s.index[start_idx],
                "end_date": price_s.index[i - 1],
            })
            start_idx = i
            cur_stage = stages[i]

    blocks.append({
        "stage": cur_stage,
        "start_idx": start_idx,
        "end_idx": len(stages) - 1,
        "start_date": price_s.index[start_idx],
        "end_date": price_s.index[len(stages) - 1],
    })
    return blocks


def _find_most_recent_breakout(
    price_s: pd.Series,
    ma_s: pd.Series,
    vol_s: pd.Series,
    vol_lookback: int = 4,
    vol_mult: float = 2.0,
) -> dict:
    n = len(price_s)
    curr_vol_last = float(vol_s.iloc[-1]) if n > 0 and not vol_s.empty else 0.0
    prior_vol_last = vol_s.iloc[-(vol_lookback + 1) : -1] if n >= (vol_lookback + 1) else vol_s.iloc[:-1]
    avg_prior_last = float(prior_vol_last.mean()) if not prior_vol_last.empty else 0.0
    last_ratio = (curr_vol_last / avg_prior_last) if avg_prior_last > 0 else 0.0

    if n < 2 or vol_s.empty:
        return {
            "has_recent_breakout": False,
            "latest_breakout_date": None,
            "latest_breakout_date_str": None,
            "latest_breakout_price": None,
            "vol_ratio_4w": float(last_ratio),
        }

    for pos in range(n - 1, 0, -1):
        curr_close = float(price_s.iloc[pos])
        prev_close = float(price_s.iloc[pos - 1])
        curr_ma = float(ma_s.iloc[pos]) if pd.notna(ma_s.iloc[pos]) else np.nan
        prev_ma = float(ma_s.iloc[pos - 1]) if pd.notna(ma_s.iloc[pos - 1]) else np.nan

        crossed = bool(
            np.isfinite(curr_ma)
            and np.isfinite(prev_ma)
            and prev_close <= prev_ma
            and curr_close >= curr_ma
        )
        if not crossed:
            continue

        curr_vol = float(vol_s.iloc[pos])
        prior_start = max(0, pos - vol_lookback)
        prior_vol = vol_s.iloc[prior_start:pos]
        avg_prior_vol = float(prior_vol.mean()) if not prior_vol.empty else 0.0
        vol_ratio = (curr_vol / avg_prior_vol) if avg_prior_vol > 0 else 0.0

        if vol_ratio >= vol_mult:
            dt_obj = pd.Timestamp(price_s.index[pos])
            return {
                "has_recent_breakout": True,
                "latest_breakout_date": dt_obj,
                "latest_breakout_date_str": dt_obj.strftime("%Y-%m-%d"),
                "latest_breakout_price": curr_close,
                "vol_ratio_4w": float(vol_ratio),
            }

    return {
        "has_recent_breakout": False,
        "latest_breakout_date": None,
        "latest_breakout_date_str": None,
        "latest_breakout_price": None,
        "vol_ratio_4w": float(last_ratio),
    }


def _prepare_company_item(
    code: str,
    name: str,
    market: str,
    ohlcv_df: pd.DataFrame,
    kospi_daily: pd.Series,
    kosdaq_daily: pd.Series,
    timeframe: str,
) -> dict | None:
    if ohlcv_df.empty or len(ohlcv_df) < 30 or "Close" not in ohlcv_df.columns:
        return None

    s_daily = pd.to_numeric(ohlcv_df["Close"], errors="coerce").dropna()
    if len(s_daily) < 30:
        return None

    v_daily = (
        pd.to_numeric(ohlcv_df["Volume"], errors="coerce").reindex(s_daily.index).fillna(0.0)
        if "Volume" in ohlcv_df.columns
        else pd.Series(0.0, index=s_daily.index)
    )

    if timeframe == "주봉":
        s_full = s_daily.resample("W-FRI").last().dropna()
        v_full = v_daily.resample("W-FRI").sum().reindex(s_full.index).fillna(0.0)
        ma_win = 30
        ma_min = 10
        slope_lb = 4
        ma_label = "30주선"
        vol_ma_label = "4주 평균 거래량"
        vol_ratio_label = "4주평균비"
    else:
        s_full = s_daily
        v_full = v_daily
        ma_win = 150
        ma_min = 30
        slope_lb = 20
        ma_label = "150일선"
        vol_ma_label = "4일 평균 거래량"
        vol_ratio_label = "4일평균비"

    if len(s_full) < 10:
        return None

    v_ma4_full = v_full.shift(1).rolling(window=4, min_periods=1).mean()
    ma_full = s_full.rolling(window=ma_win, min_periods=ma_min).mean()
    mrs_full, rs_1p_full = _compute_mansfield_rs(
        s_full, kosdaq_daily if _is_kosdaq_market(market) else kospi_daily, timeframe
    )
    stages_full = _classify_stage_sequence(s_full, ma_full, slope_lookback=slope_lb)
    stage_full_s = pd.Series(stages_full, index=s_full.index, dtype=str)

    chart_cutoff = s_full.index.max() - pd.DateOffset(years=2)
    mask_2y = s_full.index >= chart_cutoff
    if mask_2y.sum() < 8:
        mask_2y = pd.Series(True, index=s_full.index)

    s_view = s_full.loc[mask_2y]
    v_view = v_full.loc[mask_2y]
    v_ma4_view = v_ma4_full.loc[mask_2y]
    ma_view = ma_full.loc[mask_2y]
    mrs_view = mrs_full.loc[mask_2y]
    rs_1p_view = rs_1p_full.loc[mask_2y]
    stage_view = stage_full_s.loc[mask_2y]
    stage_blocks = _build_stage_blocks(s_view, stage_view.tolist())

    norm_market = _normalize_market_label(market)
    use_kosdaq = _is_kosdaq_market(norm_market)
    bench_label = "KOSDAQ" if use_kosdaq else "KOSPI"

    curr_stage = str(stage_view.iloc[-1]) if not stage_view.empty else "데이터 부족"
    stage_order = STAGE_SORT_ORDER.get(curr_stage, 99)
    stage_color = STAGE_VISUAL_STYLE.get(curr_stage, STAGE_VISUAL_STYLE["데이터 부족"])["line"]

    curr_price = float(s_view.iloc[-1])
    curr_ma = float(ma_view.dropna().iloc[-1]) if not ma_view.dropna().empty else np.nan
    curr_mrs = float(mrs_view.iloc[-1]) if not mrs_view.empty else np.nan
    curr_rs_1p = float(rs_1p_view.iloc[-1]) if not rs_1p_view.empty else np.nan
    dist_pct = ((curr_price - curr_ma) / curr_ma * 100.0) if (np.isfinite(curr_ma) and curr_ma > 0) else 0.0

    recent_brk = _find_most_recent_breakout(s_view, ma_view, v_view, vol_lookback=4, vol_mult=2.0)

    return {
        "timeframe": timeframe,
        "ma_label": ma_label,
        "vol_ma_label": vol_ma_label,
        "vol_ratio_label": vol_ratio_label,
        "code": code,
        "name": name,
        "market": norm_market,
        "benchmark": bench_label,
        "fnguide_url": _build_fnguide_url(code),
        "google_url": _build_google_search_url(code, name),
        "tradingview_url": _build_tradingview_url(code),
        "stage": curr_stage,
        "stage_order": stage_order,
        "stage_color": stage_color,
        "curr_price": curr_price,
        "curr_ma": curr_ma,
        "curr_rs": curr_mrs,
        "curr_rs_1p": curr_rs_1p,
        "dist_pct": dist_pct,
        "is_breakout": bool(recent_brk["has_recent_breakout"]),
        "latest_breakout_date": recent_brk["latest_breakout_date"],
        "latest_breakout_date_str": recent_brk.get("latest_breakout_date_str"),
        "latest_breakout_price": recent_brk["latest_breakout_price"],
        "vol_ratio_4p": float(recent_brk["vol_ratio_4w"]),
        "series_close": s_view,
        "series_vol": v_view,
        "series_vol_ma4": v_ma4_view,
        "series_ma": ma_view,
        "rs": mrs_view,
        "rs_1p": rs_1p_view,
        "stage_series": stage_view,
        "stage_blocks": stage_blocks,
    }


def _to_pdf_serializable_items(rs_items: list[dict]) -> list[dict]:
    return [
        {
            "timeframe": it["timeframe"],
            "ma_label": it["ma_label"],
            "code": it["code"],
            "name": it["name"],
            "market": it["market"],
            "benchmark": it["benchmark"],
            "fnguide_url": it["fnguide_url"],
            "google_url": it["google_url"],
            "tradingview_url": it.get("tradingview_url") or _build_tradingview_url(it["code"]),
            "stage": it["stage"],
            "stage_order": it["stage_order"],
            "curr_price": it["curr_price"],
            "curr_ma": it["curr_ma"],
            "curr_rs": it["curr_rs"],
            "dist_pct": it["dist_pct"],
            "is_breakout": it["is_breakout"],
            "latest_breakout_date_str": it.get("latest_breakout_date_str"),
            "latest_breakout_price": it.get("latest_breakout_price"),
            "vol_ratio_4p": it["vol_ratio_4p"],
            "dates": [d.strftime("%Y-%m-%d") for d in it["series_close"].index],
            "closes": it["series_close"].tolist(),
            "vols": it["series_vol"].tolist(),
            "vol_ma4": [float(v) if pd.notna(v) else 0.0 for v in it["series_vol_ma4"].tolist()],
            "ma": it["series_ma"].tolist(),
            "stages": it["stage_series"].tolist(),
            "rs": [float(v) if pd.notna(v) else 0.0 for v in it["rs"].tolist()],
        }
        for it in rs_items
    ]


def _render_company_header(item: dict) -> None:
    safe_name = item["name"].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    safe_code = item["code"].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    safe_mkt = item["market"].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    safe_bench = item["benchmark"].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    safe_stage = item["stage"].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    safe_tf = item["timeframe"].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    fnguide_url = item.get("fnguide_url") or _build_fnguide_url(item["code"])
    google_url = item.get("google_url") or _build_google_search_url(item["code"], item["name"])
    tradingview_url = item.get("tradingview_url") or _build_tradingview_url(item["code"])
    stage_color = item["stage_color"]

    breakout_badge = ""
    if item.get("is_breakout"):
        brk_d_str = str(item.get("latest_breakout_date_str") or "").strip()
        brk_txt = f"최근돌파: {brk_d_str}" if brk_d_str else "돌파"
        breakout_badge = (
            f'<span style="background-color:#f59e0b;color:#0f172a;padding:2px 8px;'
            f'border-radius:10px;font-size:11px;font-weight:800;flex-shrink:0;margin-left:8px;">'
            f"{brk_txt}</span>"
        )

    html = (
        f'<div style="display:flex;justify-content:space-between;align-items:center;'
        f'background-color:#1e293b;border-left:5px solid {stage_color};padding:9px 14px;'
        f'border-radius:8px;margin-bottom:6px;">'
        f'<div style="display:flex;align-items:center;flex-wrap:wrap;gap:6px;">'
        f'<span style="color:#f8fafc;font-weight:700;font-size:14px;">'
        f"[{safe_mkt} · {safe_tf} · vs {safe_bench}] {safe_name} ({safe_code})</span>"
        f'<a href="{google_url}" target="_blank" rel="noopener noreferrer" style="'
        f"color:#a7f3d0;background-color:rgba(16,185,129,0.14);border:1px solid rgba(16,185,129,0.45);"
        f'padding:1px 7px;border-radius:6px;font-size:11px;font-weight:700;text-decoration:none;line-height:1.4;">'
        f"{safe_name}-구글검색 ↗</a>"
        f'<a href="{fnguide_url}" target="_blank" rel="noopener noreferrer" style="'
        f"color:#38bdf8;background-color:rgba(56,189,248,0.14);border:1px solid rgba(56,189,248,0.45);"
        f'padding:1px 7px;border-radius:6px;font-size:11px;font-weight:700;text-decoration:none;line-height:1.4;">'
        f"FnGuide-{safe_name} ↗</a>"
        f'<a href="{tradingview_url}" target="_blank" rel="noopener noreferrer" style="'
        f"color:#ddd6fe;background-color:rgba(124,58,237,0.18);border:1px solid rgba(167,139,250,0.50);"
        f'padding:1px 7px;border-radius:6px;font-size:11px;font-weight:700;text-decoration:none;line-height:1.4;">'
        f"트레이딩뷰-{safe_name} ↗</a>"
        f"{breakout_badge}</div>"
        f'<span style="background-color:{stage_color};color:#ffffff;padding:2px 10px;'
        f'border-radius:12px;font-size:12px;font-weight:700;flex-shrink:0;margin-left:8px;">'
        f"{safe_stage}</span></div>"
    )
    st.markdown(html, unsafe_allow_html=True)


def _build_plotly_chart(item: dict) -> go.Figure:
    s_close: pd.Series = item["series_close"]
    s_vol: pd.Series = item["series_vol"]
    s_vol_ma4: pd.Series = item["series_vol_ma4"]
    s_ma: pd.Series = item["series_ma"]
    mrs_trend: pd.Series = item["rs"]
    rs_1p: pd.Series = item["rs_1p"]
    bench_label: str = str(item["benchmark"])
    ma_label: str = str(item["ma_label"])
    vol_ma_label: str = str(item["vol_ma_label"])
    vol_ratio_label: str = str(item["vol_ratio_label"])
    timeframe: str = str(item["timeframe"])
    stage_series: pd.Series = item["stage_series"]
    stage_blocks: list[dict] = item["stage_blocks"]
    is_breakout: bool = bool(item.get("is_breakout", False))
    brk_date_str: str = str(item.get("latest_breakout_date_str") or "")
    brk_dt_marker = item.get("latest_breakout_date")
    brk_px_marker = item.get("latest_breakout_price")

    fig = make_subplots(
        rows=3,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.055,
        row_heights=[0.54, 0.20, 0.26],
    )

    for blk in stage_blocks:
        st_label = blk["stage"]
        style = STAGE_VISUAL_STYLE.get(st_label, STAGE_VISUAL_STYLE["데이터 부족"])
        x0 = blk["start_date"]
        x1 = blk["end_date"]
        span_bars = blk["end_idx"] - blk["start_idx"] + 1
        min_span = 4 if timeframe == "주봉" else 15

        fig.add_vrect(
            x0=x0,
            x1=x1,
            fillcolor=style["fill"],
            line_width=0,
            layer="below",
            row=1,
            col=1,
        )
        if span_bars >= min_span:
            mid_dt = x0 + (x1 - x0) / 2
            fig.add_annotation(
                x=mid_dt,
                y=1.0,
                yref="y domain",
                text=style["short"],
                showarrow=False,
                yshift=8,
                font=dict(size=9.5, color=style["line"]),
            )

    seen_stages: set[str] = set()
    for blk in stage_blocks:
        s_idx = blk["start_idx"]
        e_idx = min(len(s_close) - 1, blk["end_idx"] + 1)
        seg_slice = s_close.iloc[s_idx : e_idx + 1]
        if seg_slice.empty:
            continue
        st_label = blk["stage"]
        style = STAGE_VISUAL_STYLE.get(st_label, STAGE_VISUAL_STYLE["데이터 부족"])
        show_leg = st_label not in seen_stages
        seen_stages.add(st_label)
        seg_stages = stage_series.iloc[s_idx : e_idx + 1].tolist()

        fig.add_trace(
            go.Scatter(
                x=seg_slice.index,
                y=seg_slice.values,
                mode="lines",
                name=st_label,
                legendgroup=st_label,
                showlegend=show_leg,
                line=dict(color=style["line"], width=2.2),
                customdata=seg_stages,
                hovertemplate=(
                    "날짜: %{x|%Y-%m-%d}<br>"
                    f"{timeframe} 종가: " + "%{y:,.0f}원<br>"
                    "단계: %{customdata}<extra></extra>"
                ),
            ),
            row=1,
            col=1,
        )

    fig.add_trace(
        go.Scatter(
            x=s_ma.index,
            y=s_ma.values,
            mode="lines",
            name=ma_label,
            line=dict(color="#f97316", width=2.2, dash="dash"),
            hovertemplate=f"날짜: %{{x|%Y-%m-%d}}<br>{ma_label}: %{{y:,.0f}}원<extra></extra>",
        ),
        row=1,
        col=1,
    )

    if is_breakout and brk_dt_marker is not None and brk_px_marker is not None:
        brk_ts = pd.Timestamp(brk_dt_marker)
        brk_x_val = brk_ts.to_pydatetime()
        marker_name = f"최근 돌파 ({brk_date_str})" if brk_date_str else "돌파 (Breakout)"
        box_label = f"<b>최근돌파 · {brk_date_str}</b>" if brk_date_str else "<b>돌파</b>"
        fig.add_trace(
            go.Scatter(
                x=[brk_x_val],
                y=[float(brk_px_marker)],
                mode="markers",
                name=marker_name,
                marker=dict(symbol="triangle-up", size=14, color="#facc15", line=dict(color="#0f172a", width=1.3)),
                hovertemplate=(
                    "최근 돌파 시기: %{x|%Y-%m-%d}<br>"
                    "돌파 시점 종가: %{y:,.0f}원<br>"
                    f"{vol_ratio_label}: {item.get('vol_ratio_4p', 0.0):.2f}배 ({ma_label} 돌파)<extra></extra>"
                ),
            ),
            row=1,
            col=1,
        )
        for xref_name, yref_name in [("x", "y domain"), ("x2", "y2 domain"), ("x3", "y3 domain")]:
            fig.add_shape(
                type="line",
                x0=brk_x_val,
                x1=brk_x_val,
                y0=0,
                y1=1,
                xref=xref_name,
                yref=yref_name,
                line=dict(color="#facc15", width=1.3, dash="dot"),
                opacity=0.85,
                layer="above",
            )
        fig.add_annotation(
            x=0.015,
            y=0.96,
            xref="x domain",
            yref="y domain",
            text=box_label,
            showarrow=False,
            xanchor="left",
            yanchor="top",
            bgcolor="#f59e0b",
            bordercolor="#fef08a",
            borderwidth=1.2,
            borderpad=4,
            font=dict(size=12, color="#0f172a"),
        )

    vol_arr = s_vol.to_numpy(dtype=float)
    close_arr = s_close.to_numpy(dtype=float)
    prev_close_arr = np.roll(close_arr, 1)
    prev_close_arr[0] = close_arr[0] if len(close_arr) > 0 else 0.0
    vol_colors = ["#22c55e" if c >= p else "#ef4444" for c, p in zip(close_arr, prev_close_arr)]

    fig.add_trace(
        go.Bar(
            x=s_vol.index,
            y=vol_arr,
            name=f"{timeframe} 거래량",
            marker=dict(color=vol_colors, opacity=0.75),
            hovertemplate="날짜: %{x|%Y-%m-%d}<br>거래량: %{y:,.0f}주<extra></extra>",
        ),
        row=2,
        col=1,
    )
    fig.add_trace(
        go.Scatter(
            x=s_vol_ma4.index,
            y=s_vol_ma4.to_numpy(dtype=float),
            mode="lines",
            name=vol_ma_label,
            line=dict(color="#38bdf8", width=1.5, dash="dot"),
            hovertemplate=f"날짜: %{{x|%Y-%m-%d}}<br>{vol_ma_label}: %{{y:,.0f}}주<extra></extra>",
        ),
        row=2,
        col=1,
    )

    mrs_arr = mrs_trend.to_numpy(dtype=float)
    mrs_finite = mrs_arr[np.isfinite(mrs_arr)]
    if mrs_finite.size > 0:
        abs_bound = max(abs(float(np.min(mrs_finite))), abs(float(np.max(mrs_finite))), 5.0)
        mrs_y_min = -abs_bound * 1.15
        mrs_y_max = abs_bound * 1.15
        fig.add_hrect(y0=0.0, y1=mrs_y_max, fillcolor="rgba(16, 185, 129, 0.08)", line_width=0, row=3, col=1)
        fig.add_hrect(y0=mrs_y_min, y1=0.0, fillcolor="rgba(239, 68, 68, 0.08)", line_width=0, row=3, col=1)
        fig.add_hline(y=0.0, line=dict(color="#38bdf8", width=1.2, dash="solid"), row=3, col=1)
    else:
        mrs_y_min, mrs_y_max = -15.0, 15.0

    fig.add_trace(
        go.Scatter(
            x=mrs_trend.index,
            y=mrs_trend.values,
            mode="lines",
            name=f"Mansfield RS (vs {bench_label})",
            line=dict(color="#eab308", width=2.0),
            connectgaps=True,
            customdata=rs_1p.reindex(mrs_trend.index).to_numpy(dtype=float),
            hovertemplate=(
                "날짜: %{x|%Y-%m-%d}<br>"
                f"Mansfield RS (vs {bench_label}): " + "%{y:+.2f}%<br>"
                "1봉 등락률 비율: %{customdata:.2f}<extra></extra>"
            ),
        ),
        row=3,
        col=1,
    )

    ma_str = f"{item['curr_ma']:,.0f}" if pd.notna(item["curr_ma"]) else "-"
    mrs_str = f"{item['curr_rs']:+.2f}%" if pd.notna(item["curr_rs"]) else "-"
    vol_ratio_str = f"{item.get('vol_ratio_4p', 0.0):.2f}배"
    brk_part = f" | 최근 돌파일: {brk_date_str} (거래량 {vol_ratio_str})" if (is_breakout and brk_date_str) else ""

    footer_summary = (
        f"시장: {item['market']} ({timeframe} · 기준: {bench_label}) | 현재가: {item['curr_price']:,.0f}원 | "
        f"{ma_label}: {ma_str}원 ({item['dist_pct']:+.2f}%) | 거래량({vol_ratio_label}): {vol_ratio_str} | "
        f"Mansfield RS: {mrs_str}{brk_part}"
    )

    fig.add_annotation(
        x=0.0,
        y=-0.28,
        xref="paper",
        yref="paper",
        text=footer_summary,
        showarrow=False,
        xanchor="left",
        yanchor="top",
        font=dict(size=11, color="#94a3b8"),
    )

    fig.update_layout(
        title=dict(
            text=f"<b>{item['name']}</b> ({item['code']}) · {timeframe}",
            font=dict(size=15, color="#f8fafc"),
            x=0.02,
            y=0.97,
        ),
        paper_bgcolor="#0f172a",
        plot_bgcolor="#0f172a",
        height=550,
        margin=dict(l=55, r=20, t=68, b=86),
        legend=dict(
            orientation="h",
            yanchor="bottom",
            y=1.01,
            xanchor="right",
            x=1.0,
            font=dict(size=10, color="#e2e8f0"),
        ),
        xaxis=dict(showgrid=True, gridcolor="#1e293b", tickfont=dict(color="#cbd5e1", size=10)),
        xaxis2=dict(showgrid=True, gridcolor="#1e293b", tickfont=dict(color="#cbd5e1", size=10)),
        xaxis3=dict(
            tickformat="%Y-%m-%d",
            tickangle=-30,
            showgrid=True,
            gridcolor="#1e293b",
            tickfont=dict(color="#cbd5e1", size=10),
        ),
        yaxis=dict(
            title=dict(text="가격 (원)", font=dict(size=10, color="#94a3b8")),
            showgrid=True,
            gridcolor="#1e293b",
            tickformat=",",
            tickfont=dict(color="#cbd5e1", size=10),
        ),
        yaxis2=dict(
            title=dict(text="거래량", font=dict(size=10, color="#94a3b8")),
            showgrid=True,
            gridcolor="#1e293b",
            tickformat=",",
            tickfont=dict(color="#cbd5e1", size=9.5),
        ),
        yaxis3=dict(
            title=dict(text="Mansfield RS (%)", font=dict(size=10, color="#facc15")),
            showgrid=True,
            gridcolor="#1e293b",
            ticksuffix="%",
            tickformat=".1f",
            autorange=False,
            range=[mrs_y_min, mrs_y_max],
            tickfont=dict(color="#facc15", size=9.5),
        ),
    )
    return fig


def _find_or_install_korean_font_path() -> str | None:
    here = Path(__file__).resolve()
    candidate_paths = [
        here.parent / "fonts" / "NanumGothic.ttf",
        here.parent.parent / "fonts" / "NanumGothic.ttf",
        here.parent / "NanumGothic.ttf",
        here.parent.parent / "NanumGothic.ttf",
        here.parent / "fonts" / "NotoSansKR-Regular.ttf",
        here.parent.parent / "fonts" / "NotoSansKR-Regular.ttf",
        Path("C:/Windows/Fonts/malgun.ttf"),
        Path("C:/Windows/Fonts/NanumGothic.ttf"),
        Path("/System/Library/Fonts/AppleSDGothicNeo.ttc"),
        Path("/usr/share/fonts/truetype/nanum/NanumGothic.ttf"),
        Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
    ]
    for p in candidate_paths:
        if p.exists():
            return str(p)

    kr_keywords = ("nanum", "malgun", "noto sans cjk", "applegothic", "applesdgothic", "unbatang", "baekmuk")
    for f in fm.fontManager.ttflist:
        low_name = (f.name or "").lower()
        if any(k in low_name for k in kr_keywords) and Path(f.fname).exists():
            return f.fname

    if sys.platform.startswith("linux"):
        try:
            subprocess.run(["apt-get", "update", "-qq"], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)
            subprocess.run(["apt-get", "install", "-y", "-qq", "fonts-nanum"], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=40)
            for p in fm.findSystemFonts(fontpaths=["/usr/share/fonts"], fontext="ttf"):
                if "nanum" in Path(p).name.lower():
                    return p
        except Exception:
            pass

    return None


def _write_pdf_page_with_links(
    pdf: PdfPages,
    fig: plt.Figure,
    link_specs: list[tuple[object, str]],
) -> None:
    """
    텍스트 객체에 set_url(url)을 먼저 설정한 뒤 페이지를 저장하고,
    직전 페이지의 /Annots 배열에도 외부 URL(/URI) 링크 주석을 추가합니다.
    """
    for text_obj, url in link_specs:
        if url and text_obj is not None and hasattr(text_obj, "set_url"):
            try:
                text_obj.set_url(url)
            except Exception:
                pass

    pdf.savefig(fig, dpi=150)

    if not link_specs:
        return

    try:
        from matplotlib.backends.backend_pdf import Name, pdfRepr

        pdf_file = getattr(pdf, "_file", None)
        pages = getattr(pdf_file, "pages", None) if pdf_file is not None else None
        if not pages:
            return

        page_obj = pages[-1]
        page_dict = getattr(page_obj, "page_dict", None) or getattr(page_obj, "dict", None)
        if page_dict is None:
            return

        fig.canvas.draw()
        renderer = fig.canvas.get_renderer()
        fig_w_px, fig_h_px = fig.canvas.get_width_height()
        fig_w_pt, fig_h_pt = fig.get_size_inches() * 72.0
        if fig_w_px <= 0 or fig_h_px <= 0:
            return

        annots = page_dict.get(Name("Annots"))
        if annots is None:
            annots = []
            page_dict[Name("Annots")] = annots

        existing_rects = set()
        for existing in annots:
            try:
                r_val = existing.get(Name("Rect")) if hasattr(existing, "get") else None
                if r_val:
                    existing_rects.add(tuple(round(float(x), 1) for x in r_val))
            except Exception:
                continue

        for text_obj, url in link_specs:
            if not url or text_obj is None:
                continue
            bbox_px = text_obj.get_window_extent(renderer=renderer)
            if bbox_px is None or bbox_px.width <= 0 or bbox_px.height <= 0:
                continue

            pad_x = 2.0
            pad_y = 1.5
            x0 = (bbox_px.x0 / fig_w_px) * fig_w_pt - pad_x
            x1 = (bbox_px.x1 / fig_w_px) * fig_w_pt + pad_x
            y0 = (bbox_px.y0 / fig_h_px) * fig_h_pt - pad_y
            y1 = (bbox_px.y1 / fig_h_px) * fig_h_pt + pad_y
            rect_key = (round(x0, 1), round(y0, 1), round(x1, 1), round(y1, 1))
            if rect_key in existing_rects:
                continue
            existing_rects.add(rect_key)

            action_dict = {
                Name("Type"): Name("Action"),
                Name("S"): Name("URI"),
                Name("URI"): pdfRepr(url),
            }
            annot_dict = {
                Name("Type"): Name("Annot"),
                Name("Subtype"): Name("Link"),
                Name("Rect"): [float(x0), float(y0), float(x1), float(y1)],
                Name("Border"): [0, 0, 0],
                Name("A"): action_dict,
            }
            annots.append(pdf_file.writeObject(annot_dict))
    except Exception:
        pass


@st.cache_data(ttl=1800, show_spinner=False)
def _generate_pdf_bytes(
    items_serializable: list[dict],
    run_date_str: str,
    timeframe: str,
    report_header_title: str,
) -> bytes:
    """캐시된 PDF 바이트 반환 (다운로드 버튼 클릭 시 재실행되어도 재생성하지 않음)"""
    font_path = _find_or_install_korean_font_path()
    kr_prop = fm.FontProperties(fname=font_path) if font_path else None

    if font_path:
        try:
            fm.fontManager.addfont(font_path)
            plt.rcParams["font.family"] = fm.FontProperties(fname=font_path).get_name()
        except Exception:
            pass

    plt.rcParams["axes.unicode_minus"] = False
    buf = BytesIO()

    with PdfPages(buf) as pdf:
        per_page = 2
        total_pages = max(1, (len(items_serializable) + per_page - 1) // per_page)

        for page_idx in range(total_pages):
            batch = items_serializable[page_idx * per_page : (page_idx + 1) * per_page]
            page_link_specs: list[tuple[object, str]] = []

            fig = plt.figure(figsize=(11.69, 7.05))
            fig.patch.set_facecolor("#ffffff")
            outer_gs = fig.add_gridspec(1, 2, wspace=0.22, left=0.06, right=0.98, top=0.86, bottom=0.13)

            title_text = f"{report_header_title} ({timeframe})  |  기준일: {run_date_str}  ({page_idx + 1}/{total_pages})"
            if kr_prop:
                fig.suptitle(title_text, fontsize=11, fontweight="bold", y=0.96, fontproperties=kr_prop)
            else:
                fig.suptitle(title_text, fontsize=11, fontweight="bold", y=0.96)

            for idx in range(2):
                sub_gs = outer_gs[0, idx].subgridspec(3, 1, height_ratios=[2.2, 0.9, 1.1], hspace=0.14)
                ax_top = fig.add_subplot(sub_gs[0, 0])
                ax_vol = fig.add_subplot(sub_gs[1, 0], sharex=ax_top)
                ax_bot = fig.add_subplot(sub_gs[2, 0], sharex=ax_top)

                if idx >= len(batch):
                    ax_top.axis("off")
                    ax_vol.axis("off")
                    ax_bot.axis("off")
                    continue

                item = batch[idx]
                code_str = str(item.get("code", "")).strip()
                name_str = str(item.get("name", "")).strip()
                google_url = str(item.get("google_url") or _build_google_search_url(code_str, name_str))
                fnguide_url = str(item.get("fnguide_url") or _build_fnguide_url(code_str))
                tradingview_url = str(item.get("tradingview_url") or _build_tradingview_url(code_str))

                bench_label = str(item.get("benchmark", "KOSPI"))
                ma_label = str(item.get("ma_label", "30주선" if timeframe == "주봉" else "150일선"))
                dates = pd.to_datetime(item["dates"])
                closes = np.array(item["closes"], dtype=float)
                vols = np.array(item.get("vols", [0.0] * len(dates)), dtype=float)
                vol_ma4 = np.array(item.get("vol_ma4", [0.0] * len(dates)), dtype=float)
                ma_vals = np.array(item["ma"], dtype=float)
                stages = item.get("stages", ["데이터 부족"] * len(dates))
                mrs_vals = (
                    pd.Series(item.get("rs", [0.0] * len(dates)), dtype=float)
                    .interpolate(method="linear", limit_direction="both")
                    .to_numpy(dtype=float)
                )

                for i in range(len(dates) - 1):
                    st_lbl = stages[i]
                    style = STAGE_VISUAL_STYLE.get(st_lbl, STAGE_VISUAL_STYLE["데이터 부족"])
                    ax_top.axvspan(dates[i], dates[i + 1], color=style["pdf_fill"], alpha=0.12, lw=0)
                    ax_top.plot(dates[i : i + 2], closes[i : i + 2], color=style["pdf_fill"], linewidth=1.5)

                ax_top.plot(dates, ma_vals, color="#ea580c", linewidth=1.4, linestyle="--", label=ma_label)

                if item.get("is_breakout") and len(dates) > 0:
                    brk_d_str = str(item.get("latest_breakout_date_str") or "").strip()
                    brk_px = item.get("latest_breakout_price")
                    if brk_d_str:
                        brk_dt = pd.to_datetime(brk_d_str)
                        if brk_px is None:
                            brk_px = float(closes[-1])
                    else:
                        brk_dt = dates[-1]
                        brk_px = float(closes[-1])
                        brk_d_str = pd.Timestamp(brk_dt).strftime("%Y-%m-%d")

                    ax_top.scatter([brk_dt], [float(brk_px)], marker="^", color="#ef4444", edgecolor="#111827", s=44, zorder=5)
                    for ax_sub in (ax_top, ax_vol, ax_bot):
                        ax_sub.axvline(brk_dt, color="#ef4444", linewidth=1.0, linestyle=":", alpha=0.85)
                    brk_box = ax_top.text(
                        0.03,
                        0.84,
                        f"최근돌파: {brk_d_str}",
                        transform=ax_top.transAxes,
                        fontsize=7.5,
                        fontweight="bold",
                        color="#ffffff",
                        bbox=dict(boxstyle="round,pad=0.22", facecolor="#ef4444", edgecolor="#991b1b", lw=0.8),
                    )
                    if kr_prop and brk_box:
                        brk_box.set_fontproperties(kr_prop)

                ma_str = f"{item['curr_ma']:,.0f}" if pd.notna(item.get("curr_ma", np.nan)) else "-"
                mrs_str = f"{item['curr_rs']:+.2f}%" if pd.notna(item.get("curr_rs", np.nan)) else "-"
                short_name = name_str[:14]
                sub_title = (
                    f"{short_name}({code_str}) [{item['stage'][:4]}] "
                    f"{item['curr_price']:,.0f}원 | {ma_label} {item['dist_pct']:+.1f}% | RS {mrs_str}"
                )
                if kr_prop:
                    ax_top.set_title(sub_title, fontsize=7.5, fontweight="bold", pad=16, loc="left", fontproperties=kr_prop)
                else:
                    ax_top.set_title(sub_title, fontsize=7.5, fontweight="bold", pad=16, loc="left")

                # 렌더링된 텍스트 폭 기준으로 [구글검색] → [FnGuide] → [트레이딩뷰] 순서대로 겹치지 않게 배치
                fig.canvas.draw()
                renderer = fig.canvas.get_renderer()
                axes_bbox_px = ax_top.get_window_extent(renderer=renderer)
                axes_w_px = max(float(axes_bbox_px.width), 1.0)
                gap_axes_x = 6.0 / axes_w_px

                g_link_obj = ax_top.text(
                    0.0,
                    1.03,
                    f"[{name_str}-구글검색]",
                    transform=ax_top.transAxes,
                    fontsize=7.0,
                    fontweight="bold",
                    color="#047857",
                    va="bottom",
                    ha="left",
                    url=google_url,
                )
                if kr_prop:
                    g_link_obj.set_fontproperties(kr_prop)

                fig.canvas.draw()
                g_bbox_px = g_link_obj.get_window_extent(renderer=renderer)
                f_x_axes = ((g_bbox_px.x1 - axes_bbox_px.x0) / axes_w_px) + gap_axes_x

                f_link_obj = ax_top.text(
                    f_x_axes,
                    1.03,
                    f"[FnGuide-{name_str}]",
                    transform=ax_top.transAxes,
                    fontsize=7.0,
                    fontweight="bold",
                    color="#0369a1",
                    va="bottom",
                    ha="left",
                    url=fnguide_url,
                )
                if kr_prop:
                    f_link_obj.set_fontproperties(kr_prop)

                fig.canvas.draw()
                f_bbox_px = f_link_obj.get_window_extent(renderer=renderer)
                tv_x_axes = ((f_bbox_px.x1 - axes_bbox_px.x0) / axes_w_px) + gap_axes_x

                tv_link_obj = ax_top.text(
                    tv_x_axes,
                    1.03,
                    f"[트레이딩뷰-{name_str}]",
                    transform=ax_top.transAxes,
                    fontsize=7.0,
                    fontweight="bold",
                    color="#7c3aed",
                    va="bottom",
                    ha="left",
                    url=tradingview_url,
                )
                if kr_prop:
                    tv_link_obj.set_fontproperties(kr_prop)

                page_link_specs.append((g_link_obj, google_url))
                page_link_specs.append((f_link_obj, fnguide_url))
                page_link_specs.append((tv_link_obj, tradingview_url))

                ax_top.tick_params(axis="x", labelbottom=False)
                ax_top.tick_params(axis="y", labelsize=7)
                ax_top.grid(True, linestyle="--", alpha=0.3)

                leg = ax_top.legend(loc="upper right", fontsize=6.5, frameon=True)
                if kr_prop and leg:
                    for txt in leg.get_texts():
                        txt.set_fontproperties(kr_prop)

                prev_c = np.roll(closes, 1)
                prev_c[0] = closes[0] if len(closes) > 0 else 0.0
                bar_colors = ["#22c55e" if c >= p else "#ef4444" for c, p in zip(closes, prev_c)]
                ax_vol.bar(dates, vols, width=1.2 if timeframe == "일봉" else 4.2, color=bar_colors, alpha=0.68)
                ax_vol.plot(dates, vol_ma4, color="#0284c7", linewidth=1.0, linestyle=":")
                vol_lbl = ax_vol.set_ylabel("거래량", fontsize=7, color="#334155")
                if kr_prop and vol_lbl:
                    vol_lbl.set_fontproperties(kr_prop)
                ax_vol.tick_params(axis="x", labelbottom=False)
                ax_vol.tick_params(axis="y", labelsize=6.5)
                ax_vol.grid(True, linestyle="--", alpha=0.25)

                ax_bot.axhline(0.0, color="#2563eb", linewidth=0.8, linestyle="-", alpha=0.8)
                ax_bot.plot(dates, mrs_vals, color="#b45309", linewidth=1.2, label=f"RS vs {bench_label}")
                mrs_finite = mrs_vals[np.isfinite(mrs_vals)]
                if mrs_finite.size > 0:
                    abs_b = max(abs(float(np.min(mrs_finite))), abs(float(np.max(mrs_finite))), 5.0)
                    ax_bot.set_ylim(-abs_b * 1.15, abs_b * 1.15)
                ax_bot.set_ylabel("RS (%)", fontsize=7, color="#92400e")
                ax_bot.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m"))
                ax_bot.xaxis.set_major_locator(mdates.MonthLocator(interval=5))
                ax_bot.tick_params(axis="x", labelsize=7, rotation=20)
                ax_bot.tick_params(axis="y", labelsize=6.5)
                ax_bot.grid(True, linestyle="--", alpha=0.25)

                brk_foot = (
                    f" | 최근돌파 {item['latest_breakout_date_str']}"
                    if item.get("is_breakout") and item.get("latest_breakout_date_str")
                    else ""
                )
                foot_txt = (
                    f"{item['market']}({timeframe} · vs {bench_label}) | {ma_label} {ma_str}원 | "
                    f"거래량 {item.get('vol_ratio_4p', 0.0):.1f}배{brk_foot}"
                )
                foot_obj = ax_bot.text(
                    0.0,
                    -0.50,
                    foot_txt,
                    transform=ax_bot.transAxes,
                    fontsize=10.2,
                    color="#475569",
                )
                if kr_prop and foot_obj:
                    foot_obj.set_fontproperties(kr_prop)

            _write_pdf_page_with_links(pdf, fig, page_link_specs)
            plt.close(fig)

    buf.seek(0)
    return buf.getvalue()


def _build_all_sheets_rs_and_pdfs(
    investor_dfs: dict[str, pd.DataFrame],
    base_info_df: pd.DataFrame | None,
    all_stocks_df: pd.DataFrame | None,
    mode: str,
    sort_metric: str,
    display_limit: int,
    selected_sort_investor: str,
    timeframe: str,
    run_date_str: str,
    today_str: str,
) -> tuple[list[dict], list[str], dict[str, dict]]:
    """
    금융투자 → 투신 → 사모 → 연기금 → 외국인 → 합계 순서로
    스팩/스택 종목을 제외하고 각 투자자별 출력갯수(display_limit)만큼 종목을 구성하며,
    중복 여부와 무관하게 각 구분별 차트 목록과 PDF 파일을 생성합니다.
    """
    sheet_targets: dict[str, list[tuple[str, str, str]]] = {}
    unique_stocks_map: dict[str, tuple[str, str, str]] = {}

    for sheet_label in SHEET_ORDER_ALL:
        s_df, m_map = _build_rank_dataframe(
            investor_dfs=investor_dfs,
            base_info_df=base_info_df,
            all_stocks_df=all_stocks_df,
            mode=mode,
            sort_investor=sheet_label,
            sort_metric=sort_metric,
        )
        if s_df.empty:
            sheet_targets[sheet_label] = []
            continue

        sliced_s_df = _select_top_non_spac_rows(s_df, m_map, display_limit)
        t_list: list[tuple[str, str, str]] = []
        for _, r in sliced_s_df.iterrows():
            c_code = str(r[("종목 기본정보", "종목코드")]).strip()
            c_name = str(r[("종목 기본정보", "종목명")]).strip()
            c_mkt = m_map.get(c_code, "KRX")
            t_list.append((c_code, c_name, c_mkt))
            if c_code and c_code not in unique_stocks_map:
                unique_stocks_map[c_code] = (c_code, c_name, c_mkt)
        sheet_targets[sheet_label] = t_list

    unique_stocks_list = list(unique_stocks_map.values())
    total_unique = len(unique_stocks_list)
    analyzed_by_code: dict[str, dict] = {}
    failed_list: list[str] = []

    with st.status(
        f"⏳ 금융투자 → 합계 전체 {timeframe} 차트 및 PDF 일괄 생성 중... (스팩/스택 제외 · 조회 대상 {total_unique}개 종목)",
        expanded=True,
    ) as status_box:
        step_txt = st.empty()
        prog_bar = st.progress(0.0)

        step_txt.markdown("1/3 단계: **KOSPI / KOSDAQ 지수 데이터 조회 중...**")
        kospi_daily = _fetch_index_history("KS11", "^KS11")
        kosdaq_daily = _fetch_index_history("KQ11", "^KQ11")
        prog_bar.progress(0.05)

        step_txt.markdown(f"2/3 단계: **종목별 주가·이평선·Mansfield RS 계산 중...** (`0 / {total_unique}`)")

        def _worker(code: str, name: str, market: str):
            ohlcv_df = _fetch_stock_ohlcv_history(code, market)
            item = _prepare_company_item(code, name, market, ohlcv_df, kospi_daily, kosdaq_daily, timeframe)
            return code, name, item

        max_workers = min(8, max(2, max(1, total_unique)))
        done_cnt = 0
        if total_unique > 0:
            with ThreadPoolExecutor(max_workers=max_workers) as executor:
                futures = [
                    executor.submit(_worker, code, name, market)
                    for code, name, market in unique_stocks_list
                ]
                for fut in as_completed(futures):
                    done_cnt += 1
                    curr_name = ""
                    curr_code = ""
                    try:
                        curr_code, curr_name, item = fut.result()
                        if item is not None:
                            analyzed_by_code[curr_code] = item
                        else:
                            failed_list.append(f"{curr_name}({curr_code})")
                    except Exception:
                        failed_list.append("조회오류")

                    ratio = min(1.0, done_cnt / max(1, total_unique))
                    prog_bar.progress(0.05 + ratio * 0.55)
                    label_tail = f" — 최근 완료: **{curr_name}**(`{curr_code}`)" if curr_name else ""
                    step_txt.markdown(
                        f"2/3 단계: **종목별 RS & 4단계 분석 중...** (`{done_cnt} / {total_unique}` 완료, {ratio * 100:.0f}%){label_tail}"
                    )

        pdf_bundles_by_sheet: dict[str, dict] = {}
        mode_prefix = "투자자별 매수상위" if mode == "매수상위" else "투자자별 순매수상위"
        num_sheets = len(SHEET_ORDER_ALL)

        for s_idx, sheet_label in enumerate(SHEET_ORDER_ALL):
            s_stocks = sheet_targets.get(sheet_label, [])
            s_items = [analyzed_by_code[c] for c, _, _ in s_stocks if c in analyzed_by_code]
            s_pdf_name = _build_investor_pdf_filename(mode, sheet_label, today_str)
            s_header = f"{mode_prefix} ({sheet_label} 기준)"

            step_txt.markdown(
                f"3/3 단계: **PDF 생성 중 ({s_idx + 1}/{num_sheets})** — `{sheet_label}` (`{s_pdf_name}`, {len(s_items)}개 종목)"
            )
            s_serializable = _to_pdf_serializable_items(s_items)
            s_pdf_bytes = (
                _generate_pdf_bytes(
                    s_serializable,
                    run_date_str=run_date_str,
                    timeframe=timeframe,
                    report_header_title=s_header,
                )
                if s_serializable
                else b""
            )
            pdf_bundles_by_sheet[sheet_label] = {
                "pdf_bytes": s_pdf_bytes,
                "pdf_filename": s_pdf_name,
                "item_count": len(s_items),
            }
            prog_bar.progress(0.60 + ((s_idx + 1) / num_sheets) * 0.40)

        selected_stocks = sheet_targets.get(selected_sort_investor, [])
        selected_rs_items = [analyzed_by_code[c] for c, _, _ in selected_stocks if c in analyzed_by_code]

        status_box.update(
            label=f"✅ 금융투자 → 합계 전체 {timeframe} 차트 및 6개 PDF 생성 완료 (투자자별 최대 {display_limit}개 반영)",
            state="complete",
            expanded=False,
        )

    return selected_rs_items, failed_list, pdf_bundles_by_sheet


def render():
    now = datetime.now(KST)
    run_date_str = now.strftime("%Y-%m-%d")
    today_str = now.strftime("%Y%m%d")

    if "top_buys_file_store" not in st.session_state:
        st.session_state["top_buys_file_store"] = {}
    if "top_buys_uploader_gen" not in st.session_state:
        st.session_state["top_buys_uploader_gen"] = 0
    if "top_buys_generated_bundle" not in st.session_state:
        st.session_state["top_buys_generated_bundle"] = None

    st.markdown(f"## 📊 {MENU_NAME}")
    st.markdown(
        "자료 가져오는 곳: "
        "[https://data.krx.co.kr/contents/MDC/MAIN/main/index.cmd]"
        "(https://data.krx.co.kr/contents/MDC/MAIN/main/index.cmd), \n"
        "[12010] 투자자별 순매수상위종목, \n"
        "[12001] 전종목 시세"
    )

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
            "2️⃣ 화면 정렬 기준 투자자 (오름차순)",
            options=RANK_COLUMNS_WITH_TOTAL,
            index=0,
            horizontal=True,
            key="top_buys_sort_investor_radio",
        )
    with col_m3:
        sort_metric = st.radio(
            "3️⃣ 정렬 순위 기준",
            options=["대금 순위", "시가총액 대비 순위"],
            index=1,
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
    xlsx_filename = (
        f"투자자별 매수상위_{today_str}.xlsx"
        if mode == "매수상위"
        else f"투자자별 순매수상위_{today_str}.xlsx"
    )
    selected_pdf_filename = _build_investor_pdf_filename(mode, sort_investor, today_str)

    st.caption(
        f"집계 기준: **{mode}** ({col_name_used}) | "
        f"화면 정렬: **{sort_investor} · {sort_metric} 오름차순(1위→)** | "
        f"**스팩/스택 종목 제외 및 다음 순번 대체** | "
        f"각 투자자·합계별 **중복 무관 최대 {display_limit:,}개** 작성"
    )

    with st.expander("📁 업로드 파일 구조 안내", expanded=False):
        st.markdown(
            f"""
            * **기본정보**: `0_data_숫자4개_{today_str}.xlsx` (`A열`: 종목코드/티커, `B열`: 종목명, `M열`: 시가총액)
            * **전종목**: `전종목.xlsx` (`A열`: 종목코드, `B열`: 종목명, `C열`: 시장구분, `D열`: 섹터 → `업종` 반영)
            * **금융투자**: `1_data_숫자4개_{today_str}.xlsx` (`A열`: 종목코드, `B열`: 종목명, `G열`: 거래대금_매수, `H열`: 거래대금_순매수)
            * **투신**: `2_data_숫자4개_{today_str}.xlsx` (`A열`: 종목코드, `B열`: 종목명, `G열`: 거래대금_매수, `H열`: 거래대금_순매수)
            * **사모**: `3_data_숫자4개_{today_str}.xlsx` (`A열`: 종목코드, `B열`: 종목명, `G열`: 거래대금_매수, `H열`: 거래대금_순매수)
            * **연기금**: `4_data_숫자4개_{today_str}.xlsx` (`A열`: 종목코드, `B열`: 종목명, `G열`: 거래대금_매수, `H열`: 거래대금_순매수)
            * **외국인**: `5_data_숫자4개_{today_str}.xlsx` (`A열`: 종목코드, `B열`: 종목명, `G열`: 거래대금_매수, `H열`: 거래대금_순매수)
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
            st.session_state["top_buys_generated_bundle"] = None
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
            st.session_state["top_buys_generated_bundle"] = None
            st.session_state["top_buys_uploader_gen"] += 1
            st.rerun()

    stored_files: dict[str, bytes] = st.session_state["top_buys_file_store"]

    if not stored_files:
        st.info("엑셀 파일들을 업로드하면 투자자별 시가총액 대비 순위, (순)매수대금 순위 및 13_RS 기준 차트/PDF를 제공합니다.")
        return

    investor_files, base_info_file, all_stocks_file, unmatched = _classify_stored_files(
        stored_files, today_str=today_str
    )

    st_cols = st.columns(7)
    with st_cols[0]:
        if base_info_file is not None:
            st.success("✅ 기본정보(0_data)")
        else:
            st.warning("⬜ 기본정보(0_data)")
    with st_cols[1]:
        if all_stocks_file is not None:
            st.success("✅ 전종목")
        else:
            st.warning("⬜ 전종목")
    for idx, (_, inv_name) in enumerate(INVESTOR_FILE_SPECS, start=2):
        with st_cols[idx]:
            if inv_name in investor_files:
                st.success(f"✅ {inv_name}")
            else:
                st.warning(f"⬜ {inv_name}")

    st.caption(f"현재 누적 업로드된 파일 ({len(stored_files)}개): {', '.join(stored_files.keys())}")

    if unmatched:
        st.warning(f"분류되지 않은 파일: {', '.join(unmatched)}")

    if not investor_files:
        st.error("최소 1개 이상의 투자자 엑셀 파일(1_data_ ~ 5_data_)을 업로드해 주세요.")
        return

    try:
        investor_dfs: dict[str, pd.DataFrame] = {}
        for inv_name, (fname, raw_bytes) in investor_files.items():
            raw_df = _read_excel_bytes(raw_bytes, fname)
            investor_dfs[inv_name] = _parse_investor_excel(raw_df, inv_name)

        base_info_df = None
        if base_info_file is not None:
            raw_base = _read_excel_bytes(base_info_file[1], base_info_file[0])
            base_info_df = _parse_base_info_excel(raw_base)

        all_stocks_df = None
        if all_stocks_file is not None:
            raw_all = _read_excel_bytes(all_stocks_file[1], all_stocks_file[0])
            all_stocks_df = _parse_all_stocks_excel(raw_all)
    except Exception as exc:
        st.error(f"엑셀 처리 중 오류가 발생했습니다: {exc}")
        return

    full_result_df, market_map = _build_rank_dataframe(
        investor_dfs=investor_dfs,
        base_info_df=base_info_df,
        all_stocks_df=all_stocks_df,
        mode=mode,
        sort_investor=sort_investor,
        sort_metric=sort_metric,
    )

    if full_result_df.empty:
        st.error("집계할 유효한 데이터가 없습니다.")
        return

    sliced_result_df = _select_top_non_spac_rows(full_result_df, market_map, display_limit)
    xlsx_bytes = _export_multi_sheet_xlsx(
        investor_dfs=investor_dfs,
        base_info_df=base_info_df,
        all_stocks_df=all_stocks_df,
        mode=mode,
        sort_metric=sort_metric,
        display_limit=display_limit,
    )
    sector_stats_str = _format_sector_stats_summary(sliced_result_df)

    col_info, col_btn = st.columns([6.5, 3.5])
    with col_info:
        st.metric(
            f"{sort_investor} 출력 종목 수 (스팩/스택 제외 · 목표 {display_limit:,}개)",
            f"{len(sliced_result_df):,}개",
        )
        st.caption(f"**섹터별 통계:** {sector_stats_str}")
    with col_btn:
        st.download_button(
            label=f"📥 {xlsx_filename} 다운로드 (통계 포함 7개 시트)",
            data=xlsx_bytes,
            file_name=xlsx_filename,
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            use_container_width=True,
            type="primary",
            key="download_top_buys_today_xlsx",
        )

    codes_col = sliced_result_df[("종목 기본정보", "종목코드")].astype(str)
    names_col = sliced_result_df[("종목 기본정보", "종목명")].astype(str)
    fnguide_urls = [_build_fnguide_url(c) for c in codes_col]
    google_urls = [_build_google_search_url(c, n) for c, n in zip(codes_col, names_col)]

    flat_df = pd.DataFrame(index=sliced_result_df.index)
    flat_df["종목코드"] = sliced_result_df[("종목 기본정보", "종목코드")]
    flat_df["종목명"] = sliced_result_df[("종목 기본정보", "종목명")]
    flat_df["업종"] = sliced_result_df[("종목 기본정보", "업종")]
    flat_df["FnGuide"] = fnguide_urls
    flat_df["구글검색"] = google_urls
    flat_df["시가총액(억원)"] = sliced_result_df[("종목 기본정보", "시가총액(억원)")].map(
        lambda x: f"{x:,}"
    )
    for grp_name, sub_name in sliced_result_df.columns[4:]:
        flat_df[f"{grp_name} - {sub_name}"] = sliced_result_df[(grp_name, sub_name)]

    st.dataframe(
        flat_df,
        use_container_width=True,
        height=520,
        column_config={
            "FnGuide": st.column_config.LinkColumn("FnGuide", display_text="FnGuide 열기 ↗"),
            "구글검색": st.column_config.LinkColumn("구글검색", display_text="구글검색 열기 ↗"),
        },
    )

    # ==========================================================================
    # 하단: 버튼 클릭 시 금융투자 → 합계 전체 PDF 일괄 생성 및 차트 표시
    # ==========================================================================
    st.markdown("---")
    st.markdown(f"### 📈 화면 결과 기업 상대강도(Mansfield RS) & 4단계 차트 ({len(sliced_result_df):,}개 종목)")

    target_stocks: list[tuple[str, str, str]] = []
    for _, r in sliced_result_df.iterrows():
        c_code = str(r[("종목 기본정보", "종목코드")]).strip()
        c_name = str(r[("종목 기본정보", "종목명")]).strip()
        c_mkt = market_map.get(c_code, "KRX")
        target_stocks.append((c_code, c_name, c_mkt))

    files_sig = tuple(sorted((k, len(v)) for k, v in stored_files.items()))
    current_sig = (
        mode,
        sort_investor,
        sort_metric,
        display_limit,
        run_date_str,
        files_sig,
        tuple(target_stocks),
    )

    col_tf, col_gen_btn, col_pdf_box = st.columns([3.0, 3.0, 4.0])
    with col_tf:
        chart_timeframe = st.radio(
            "차트 및 PDF 주기 선택 (13_RS 기준)",
            options=["일봉", "주봉"],
            index=0,
            horizontal=True,
            key="top_buys_rs_timeframe_radio",
        )
    with col_gen_btn:
        st.markdown("<div style='height:24px;'></div>", unsafe_allow_html=True)
        generate_clicked = st.button(
            "🚀 차트 및 PDF 일괄 생성",
            use_container_width=True,
            type="primary",
            key="generate_top_buys_rs_bundle_btn",
        )

    if generate_clicked:
        rs_items, failed_rs, pdf_bundles_by_sheet = _build_all_sheets_rs_and_pdfs(
            investor_dfs=investor_dfs,
            base_info_df=base_info_df,
            all_stocks_df=all_stocks_df,
            mode=mode,
            sort_metric=sort_metric,
            display_limit=display_limit,
            selected_sort_investor=sort_investor,
            timeframe=chart_timeframe,
            run_date_str=run_date_str,
            today_str=today_str,
        )
        st.session_state["top_buys_generated_bundle"] = {
            "sig": (*current_sig, chart_timeframe),
            "rs_items": rs_items,
            "failed_rs": failed_rs,
            "pdf_bundles_by_sheet": pdf_bundles_by_sheet,
        }

    bundle = st.session_state.get("top_buys_generated_bundle")
    is_bundle_valid = (
        isinstance(bundle, dict)
        and bundle.get("sig") == (*current_sig, chart_timeframe)
    )

    if not is_bundle_valid:
        with col_pdf_box:
            st.markdown("<div style='height:24px;'></div>", unsafe_allow_html=True)
            st.button(
                f"📥 PDF 다운로드 ({selected_pdf_filename})",
                disabled=True,
                use_container_width=True,
                key="download_top_buys_rs_pdf_disabled",
            )
        st.info(
            "상위 조건과 주기를 확인한 뒤 **'🚀 차트 및 PDF 일괄 생성'** 버튼을 누르면 "
            "스팩/스택 종목을 제외한 **금융투자 → 투신 → 사모 → 연기금 → 외국인 → 합계** PDF가 한꺼번에 생성됩니다."
        )
        return

    rs_items: list[dict] = bundle.get("rs_items", [])
    failed_rs: list[str] = bundle.get("failed_rs", [])
    pdf_bundles_by_sheet: dict[str, dict] = bundle.get("pdf_bundles_by_sheet", {})
    active_sheet_pdf = pdf_bundles_by_sheet.get(sort_investor, {})
    saved_pdf_bytes: bytes = active_sheet_pdf.get("pdf_bytes", b"")
    saved_pdf_filename: str = active_sheet_pdf.get("pdf_filename", selected_pdf_filename)

    with col_pdf_box:
        st.markdown("<div style='height:24px;'></div>", unsafe_allow_html=True)
        st.download_button(
            label=f"📥 현재({sort_investor}) PDF ({saved_pdf_filename})",
            data=saved_pdf_bytes,
            file_name=saved_pdf_filename,
            mime="application/pdf",
            use_container_width=True,
            type="primary",
            disabled=not bool(saved_pdf_bytes),
            key=f"download_top_buys_rs_pdf_{mode}_{sort_investor}_{chart_timeframe}",
        )

    if pdf_bundles_by_sheet:
        st.markdown("#### 📑 일괄 생성된 PDF 다운로드 (금융투자 → 투신 → 사모 → 연기금 → 외국인 → 합계)")
        dl_cols = st.columns(3)
        for s_idx, sheet_label in enumerate(SHEET_ORDER_ALL):
            p_info = pdf_bundles_by_sheet.get(sheet_label, {})
            p_bytes = p_info.get("pdf_bytes", b"")
            p_fname = p_info.get("pdf_filename", _build_investor_pdf_filename(mode, sheet_label, today_str))
            p_cnt = p_info.get("item_count", 0)
            with dl_cols[s_idx % 3]:
                st.download_button(
                    label=f"📥 {sheet_label} ({p_cnt}종목) · {p_fname}",
                    data=p_bytes,
                    file_name=p_fname,
                    mime="application/pdf",
                    use_container_width=True,
                    disabled=not bool(p_bytes),
                    key=f"batch_pdf_dl_{mode}_{sheet_label}_{chart_timeframe}",
                )

    if failed_rs:
        st.warning(
            f"시세 데이터가 부족하여 차트에서 제외된 종목 ({len(failed_rs)}개): "
            f"{', '.join(failed_rs[:10])}{' 외' if len(failed_rs) > 10 else ''}"
        )

    if not rs_items:
        st.info("차트를 표시할 수 있는 유효한 주가 데이터가 없습니다.")
        return

    for i in range(0, len(rs_items), 2):
        cols = st.columns(2)
        for col_idx in range(2):
            item_idx = i + col_idx
            if item_idx >= len(rs_items):
                break
            item = rs_items[item_idx]
            with cols[col_idx]:
                _render_company_header(item)
                fig = _build_plotly_chart(item)
                st.plotly_chart(
                    fig,
                    use_container_width=True,
                    key=f"top_buys_rs_chart_{mode}_{sort_investor}_{chart_timeframe}_{item['code']}_{item_idx}",
                )


if __name__ == "__main__":
    st.set_page_config(page_title=MENU_NAME, layout="wide")
    render()
