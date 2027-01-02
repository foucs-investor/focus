# convert_excel_to_json.py
"""
전종목 엑셀 파일(A:종목코드, B:종목명, C:시장구분, D:섹터, E:WI26, F:네이버증권_업종별)을
assets/naver_sector_mapping.json 파일로 변환하는 모듈 및 CLI 도구입니다.

사용법:
    python convert_excel_to_json.py 전종목_네이버증권_업종별.xlsx
"""
from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
import re
import sys
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd

# 사이드바 라디오 버튼에 표시될 메뉴명
MENU_NAME = "전종목 엑셀 json 변환"
menu_name = MENU_NAME
KST = ZoneInfo("Asia/Seoul")

DEFAULT_OUTPUT_JSON = Path("assets/naver_sector_mapping.json")


def normalize_code(raw: Any) -> str:
    s = re.sub(r"[^0-9A-Za-z]", "", str(raw or "")).upper()
    if len(s) == 6:
        return s
    return s.zfill(6) if s.isdigit() and len(s) <= 6 else ""


def normalize_market(raw: Any) -> str:
    m = str(raw or "").strip().upper()
    if "KQ" in m or "코스닥" in m or "KOSDAQ" in m:
        return "KOSDAQ"
    return "KOSPI"


def dataframe_to_mapping_records(df: pd.DataFrame) -> list[dict[str, str]]:
    if df is None or df.empty:
        return []

    work = df.dropna(how="all").copy()
    cols = list(work.columns)

    def pick(cands: list[str], fallback_idx: int) -> str | None:
        for cand in cands:
            for c in cols:
                if cand in str(c).replace(" ", "").lower():
                    return c
        return cols[fallback_idx] if len(cols) > fallback_idx else None

    c_code = pick(["종목코드", "code", "ticker"], 0)
    c_name = pick(["종목명", "name"], 1)
    c_mkt = pick(["시장구분", "market"], 2)
    c_sec = pick(["섹터", "sector"], 3)
    c_wi26 = pick(["wi26"], 4)
    c_ind = pick(["네이버증권_업종별", "업종별", "업종명", "industry"], 5)

    out = pd.DataFrame({
        "종목코드": work[c_code].map(normalize_code) if c_code else "",
        "종목명": work[c_name].astype(str).str.strip() if c_name else "",
        "시장구분": work[c_mkt].map(normalize_market) if c_mkt else "KOSPI",
        "섹터": work[c_sec].astype(str).str.strip() if c_sec else "",
        "WI26": work[c_wi26].astype(str).str.strip() if c_wi26 else "",
        "네이버증권_업종별": work[c_ind].astype(str).str.strip() if c_ind else "",
    })
    out = out[
        (out["종목코드"].str.len() == 6)
        & (out["네이버증권_업종별"] != "")
        & (out["네이버증권_업종별"].str.lower() != "nan")
    ].drop_duplicates(subset=["종목코드", "네이버증권_업종별"]).reset_index(drop=True)

    return out.to_dict(orient="records")


def convert_dataframe_to_json(
    df: pd.DataFrame,
    out_path: str | Path = DEFAULT_OUTPUT_JSON,
    source_name: str = "",
) -> tuple[Path, list[dict[str, str]]]:
    records = dataframe_to_mapping_records(df)
    target = Path(out_path)
    target.parent.mkdir(parents=True, exist_ok=True)

    payload = {
        "menu_name": MENU_NAME,
        "updated_at": datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S (KST)"),
        "source": source_name,
        "count": len(records),
        "rows": records,
    }
    target.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return target, records


def convert(excel_path: str, out_path: str | Path = DEFAULT_OUTPUT_JSON) -> None:
    src = Path(excel_path)
    if src.suffix.lower() == ".csv":
        df = pd.read_csv(src, dtype=str)
    else:
        df = pd.read_excel(src, sheet_name=0, dtype=str)

    target, records = convert_dataframe_to_json(df, out_path=out_path, source_name=src.name)
    print(f"[{MENU_NAME}] 변환 완료: {len(records):,}건 -> {target}")


def render() -> None:
    import streamlit as st

    st.markdown(f"## 🔄 {MENU_NAME}")
    st.caption("전종목 엑셀(A:종목코드 ~ F:네이버증권_업종별)을 저장용 JSON 파일로 변환합니다.")

    col1, col2 = st.columns([3, 2])
    with col1:
        uploaded = st.file_uploader(
            "전종목 엑셀/CSV 파일 선택",
            type=["xlsx", "xls", "csv"],
            key="convert_excel_json_uploader",
        )
    with col2:
        out_path_str = st.text_input(
            "저장 경로",
            value=str(DEFAULT_OUTPUT_JSON),
            key="convert_excel_json_out_path",
        )

    if uploaded is not None:
        if uploaded.name.lower().endswith(".csv"):
            df = pd.read_csv(uploaded, dtype=str)
        else:
            df = pd.read_excel(uploaded, sheet_name=0, dtype=str)

        records = dataframe_to_mapping_records(df)
        st.info(f"유효 매핑 행: **{len(records):,}건** (중복 제거 완료)")
        if records:
            st.dataframe(pd.DataFrame(records).head(30), use_container_width=True, hide_index=True)

        json_bytes = json.dumps(
            {
                "menu_name": MENU_NAME,
                "updated_at": datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S (KST)"),
                "source": uploaded.name,
                "count": len(records),
                "rows": records,
            },
            ensure_ascii=False,
            indent=2,
        ).encode("utf-8")

        c_save, c_dl = st.columns(2)
        with c_save:
            if st.button("💾 서버 JSON 파일로 저장", type="primary", key="save_excel_json_btn"):
                target, saved_rows = convert_dataframe_to_json(
                    df,
                    out_path=out_path_str,
                    source_name=uploaded.name,
                )
                st.success(f"저장 완료: `{target}` ({len(saved_rows):,}건)")
        with c_dl:
            st.download_button(
                label="📥 naver_sector_mapping.json 다운로드",
                data=json_bytes,
                file_name="naver_sector_mapping.json",
                mime="application/json",
                key="download_excel_json_btn",
            )


if __name__ == "__main__":
    if len(sys.argv) > 1:
        src_arg = sys.argv[1]
        dst_arg = sys.argv[2] if len(sys.argv) > 2 else DEFAULT_OUTPUT_JSON
        convert(src_arg, dst_arg)
    else:
        import streamlit as st
        st.set_page_config(page_title=MENU_NAME, layout="wide")
        render()
