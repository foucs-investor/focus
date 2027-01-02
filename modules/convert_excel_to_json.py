# convert_excel_to_json.py
"""
전종목 엑셀 파일(A:종목코드, B:종목명, C:시장구분, D:섹터, E:WI26, F:네이버증권_업종별)을
assets/naver_sector_mapping.json 파일로 변환합니다.

사용법:
    python convert_excel_to_json.py 전종목_네이버증권_업종별.xlsx
"""
from __future__ import annotations

import json
from pathlib import Path
import re
import sys

import pandas as pd


def normalize_code(raw) -> str:
    s = re.sub(r"[^0-9A-Za-z]", "", str(raw or "")).upper()
    if len(s) == 6:
        return s
    return s.zfill(6) if s.isdigit() and len(s) <= 6 else ""


def normalize_market(raw) -> str:
    m = str(raw or "").strip().upper()
    if "KQ" in m or "코스닥" in m or "KOSDAQ" in m:
        return "KOSDAQ"
    return "KOSPI"


def convert(excel_path: str, out_path: str = "assets/naver_sector_mapping.json") -> None:
    df = pd.read_excel(excel_path, sheet_name=0, dtype=str).dropna(how="all")
    cols = list(df.columns)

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
        "종목코드": df[c_code].map(normalize_code) if c_code else "",
        "종목명": df[c_name].astype(str).str.strip() if c_name else "",
        "시장구분": df[c_mkt].map(normalize_market) if c_mkt else "KOSPI",
        "섹터": df[c_sec].astype(str).str.strip() if c_sec else "",
        "WI26": df[c_wi26].astype(str).str.strip() if c_wi26 else "",
        "네이버증권_업종별": df[c_ind].astype(str).str.strip() if c_ind else "",
    })
    out = out[
        (out["종목코드"].str.len() == 6)
        & (out["네이버증권_업종별"] != "")
        & (out["네이버증권_업종별"].str.lower() != "nan")
    ].drop_duplicates(subset=["종목코드", "네이버증권_업종별"]).reset_index(drop=True)

    target = Path(out_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(out.to_dict(orient="records"), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"변환 완료: {len(out):,}건 -> {target}")


if __name__ == "__main__":
    src = sys.argv[1] if len(sys.argv) > 1 else "전종목_네이버증권_업종별.xlsx"
    convert(src)
