# 99_excel_to_stocks_json.py
import json
from pathlib import Path
import tempfile
import pandas as pd
import streamlit as st

MENU_NAME = "엑셀->stocks.json변환"

# =========================================================
# 설정 영역: 기본 엑셀 파일 경로, 컬럼명 및 출력 경로
# =========================================================
DEFAULT_EXCEL_PATH = r"C:\Users\rurea\OneDrive\바탕 화면\종목리스트.xlsx"
DEFAULT_SHEET_NAME = 0
DEFAULT_NAME_COL = "종목명"
DEFAULT_CODE_COL = "종목코드"
DEFAULT_OUTPUT_JSON = r"C:\Users\rurea\OneDrive\바탕 화면\fnguide-drag-linker\stocks.json"


def normalize_code(val) -> str:
    """숫자형 코드(예: 7810 또는 7810.0)를 6자리 문자열 '007810'으로 정규화"""
    if val is None or pd.isna(val):
        return ""
    s = str(val).strip()
    if not s or s.lower() in {"nan", "none", "null"}:
        return ""
    if s.endswith(".0"):
        s = s[:-2]
    # .KS, .KQ 등 접미사가 붙은 경우 제거 후 문자/숫자 추출
    base = s.split(".")[0].strip()
    alnum = "".join(ch for ch in base if ch.isalnum())
    if not alnum:
        return ""
    if alnum.isdigit():
        return alnum.zfill(6) if len(alnum) <= 6 else alnum
    return alnum.upper()


def clean_name(val) -> str:
    """종목명 문자열 공백 및 결측값 정리"""
    if val is None or pd.isna(val):
        return ""
    s = str(val).strip()
    if not s or s.lower() in {"nan", "none", "null"}:
        return ""
    return s


def _get_excel_sheet_names(source) -> list[str]:
    """엑셀 파일(경로 또는 파일 객체)의 시트 목록 반환"""
    with pd.ExcelFile(source) as xls:
        return list(xls.sheet_names)


def _load_dataframe(source, sheet_name) -> pd.DataFrame:
    """문자열 손실 방지를 위해 dtype=str로 엑셀 시트 로드"""
    return pd.read_excel(source, sheet_name=sheet_name, dtype=str)


def build_stocks_mapping(df: pd.DataFrame, name_col: str, code_col: str) -> tuple[dict[str, str], int]:
    """DataFrame에서 {종목명: 정규화된 종목코드} 딕셔너리와 스킵된 행 수 반환"""
    if name_col not in df.columns or code_col not in df.columns:
        raise ValueError(f"컬럼을 찾을 수 없습니다. 현재 컬럼 목록: {list(df.columns)}")

    stock_map: dict[str, str] = {}
    skipped = 0

    for _, row in df.iterrows():
        name = clean_name(row[name_col])
        code = normalize_code(row[code_col])
        if not name or not code:
            skipped += 1
            continue
        stock_map[name] = code

    return stock_map, skipped


def save_stocks_json(stock_map: dict[str, str], output_json_path: str) -> Path:
    """stocks.json 파일 저장 및 경로 반환"""
    out_path = Path(output_json_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(stock_map, f, ensure_ascii=False, indent=2)
    return out_path


def _resolve_default_col_index(columns: list[str], preferred: str, fallback_idx: int) -> int:
    if preferred in columns:
        return columns.index(preferred)
    lower_map = {str(c).strip().lower(): idx for idx, c in enumerate(columns)}
    if preferred.strip().lower() in lower_map:
        return lower_map[preferred.strip().lower()]
    return min(fallback_idx, max(0, len(columns) - 1))


def render():
    """app.py에서 호출하는 Streamlit 페이지 렌더 함수"""
    st.title("🔄 엑셀 → stocks.json 변환기")
    st.caption("종목리스트 엑셀 파일(.xlsx, .xls)을 읽어 `stocks.json` 매핑 파일을 생성합니다.")
    st.markdown("---")

    col_src1, col_src2 = st.columns([1.3, 1.0])
    with col_src1:
        uploaded_file = st.file_uploader(
            "엑셀 파일 업로드 (선택 — 미업로드 시 기본 경로 파일 사용)",
            type=["xlsx", "xls"],
            key="excel_to_json_uploader",
        )
    with col_src2:
        default_path_input = st.text_input(
            "기본 엑셀 파일 경로",
            value=DEFAULT_EXCEL_PATH,
            key="excel_to_json_default_path",
        )

    output_json_input = st.text_input(
        "저장할 stocks.json 경로",
        value=DEFAULT_OUTPUT_JSON,
        key="excel_to_json_output_path",
    )

    source = None
    source_label = ""
    temp_file_path: Path | None = None

    if uploaded_file is not None:
        suffix = Path(uploaded_file.name).suffix or ".xlsx"
        tmp = tempfile.NamedTemporaryFile(delete=False, suffix=suffix)
        tmp.write(uploaded_file.getvalue())
        tmp.close()
        temp_file_path = Path(tmp.name)
        source = str(temp_file_path)
        source_label = f"업로드 파일: {uploaded_file.name}"
    else:
        p = Path(default_path_input.strip())
        if p.exists():
            source = str(p)
            source_label = f"기본 파일: {p}"
        else:
            st.warning(
                f"기본 엑셀 파일을 찾을 수 없습니다 (`{default_path_input}`). "
                "위에서 엑셀 파일을 업로드하거나 올바른 파일 경로를 입력해 주세요."
            )
            return

    try:
        sheet_names = _get_excel_sheet_names(source)
    except Exception as exc:
        st.error(f"엑셀 시트 목록을 불러오는 중 오류가 발생했습니다: {exc}")
        if temp_file_path and temp_file_path.exists():
            temp_file_path.unlink(missing_ok=True)
        return

    if not sheet_names:
        st.error("엑셀 파일에 시트가 없습니다.")
        if temp_file_path and temp_file_path.exists():
            temp_file_path.unlink(missing_ok=True)
        return

    default_sheet_idx = 0
    if isinstance(DEFAULT_SHEET_NAME, int) and 0 <= DEFAULT_SHEET_NAME < len(sheet_names):
        default_sheet_idx = DEFAULT_SHEET_NAME
    elif isinstance(DEFAULT_SHEET_NAME, str) and DEFAULT_SHEET_NAME in sheet_names:
        default_sheet_idx = sheet_names.index(DEFAULT_SHEET_NAME)

    col_opt1, col_opt2, col_opt3 = st.columns(3)
    with col_opt1:
        selected_sheet = st.selectbox(
            "시트 선택",
            options=sheet_names,
            index=default_sheet_idx,
            key="excel_to_json_sheet",
        )

    try:
        df = _load_dataframe(source, selected_sheet)
    except Exception as exc:
        st.error(f"엑셀 데이터를 읽는 중 오류가 발생했습니다: {exc}")
        if temp_file_path and temp_file_path.exists():
            temp_file_path.unlink(missing_ok=True)
        return
    finally:
        if temp_file_path and temp_file_path.exists():
            temp_file_path.unlink(missing_ok=True)

    if df.empty:
        st.warning("선택한 시트에 데이터가 없습니다.")
        return

    cols = [str(c) for c in df.columns]
    name_idx = _resolve_default_col_index(cols, DEFAULT_NAME_COL, 0)
    code_idx = _resolve_default_col_index(cols, DEFAULT_CODE_COL, min(1, len(cols) - 1))

    with col_opt2:
        name_col = st.selectbox(
            "종목명 컬럼",
            options=cols,
            index=name_idx,
            key="excel_to_json_name_col",
        )
    with col_opt3:
        code_col = st.selectbox(
            "종목코드 컬럼",
            options=cols,
            index=code_idx,
            key="excel_to_json_code_col",
        )

    st.caption(f"현재 대상: **{source_label}** · 총 **{len(df):,}행** 로드됨")
    st.dataframe(df[[name_col, code_col]].head(10), use_container_width=True, hide_index=True)

    if st.button("🚀 stocks.json 생성 및 저장", type="primary", key="excel_to_json_run_btn"):
        try:
            stock_map, skipped = build_stocks_mapping(df, name_col=name_col, code_col=code_col)
            saved_path = save_stocks_json(stock_map, output_json_input.strip())
            json_text = json.dumps(stock_map, ensure_ascii=False, indent=2)

            st.session_state["excel_to_json_result"] = {
                "stock_map": stock_map,
                "skipped": skipped,
                "saved_path": str(saved_path),
                "json_text": json_text,
            }
        except Exception as exc:
            st.error(f"변환 중 오류가 발생했습니다: {exc}")

    result = st.session_state.get("excel_to_json_result")
    if isinstance(result, dict) and "stock_map" in result:
        stock_map = result["stock_map"]
        skipped = result["skipped"]
        saved_path = result["saved_path"]
        json_text = result["json_text"]

        st.success(f"변환 완료! 총 **{len(stock_map):,}개** 종목 저장 → `{saved_path}`")
        if skipped:
            st.info(f"빈 값 또는 유효하지 않은 종목코드로 **{skipped:,}건**을 건너뛰었습니다.")

        st.download_button(
            label="📥 stocks.json 다운로드",
            data=json_text.encode("utf-8"),
            file_name="stocks.json",
            mime="application/json",
            key="excel_to_json_download_btn",
        )

        search_kw = st.text_input("변환 결과 검색 (종목명 또는 코드)", value="", key="excel_to_json_search")
        if search_kw.strip():
            kw = search_kw.strip().lower()
            filtered = {
                k: v for k, v in stock_map.items() if kw in k.lower() or kw in str(v).lower()
            }
            st.json(filtered)
        else:
            preview_items = dict(list(stock_map.items())[:30])
            st.caption(f"미리보기 (상위 {len(preview_items)}개 / 전체 {len(stock_map):,}개)")
            st.json(preview_items)


if __name__ == "__main__":
    render()
