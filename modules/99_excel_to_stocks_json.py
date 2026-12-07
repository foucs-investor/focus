import json
from pathlib import Path
import pandas as pd


MENU_NAME = "엑셀->stocks.json변환"

# =========================================================
# 설정 영역: 본인 엑셀 파일 경로와 컬럼명에 맞게 수정하세요.
# =========================================================
EXCEL_PATH = r"C:\Users\rurea\OneDrive\바탕 화면\종목리스트.xlsx"
SHEET_NAME = 0  # 시트명(예: "Sheet1") 또는 시트 번호(0 = 첫 번째 시트)
NAME_COL = "종목명"     # 기업명 컬럼명
CODE_COL = "종목코드"   # 티커/종목코드 컬럼명
OUTPUT_JSON = r"C:\Users\rurea\OneDrive\바탕 화면\fnguide-drag-linker\stocks.json"


def normalize_code(val) -> str:
    """숫자형 코드(예: 7810 또는 7810.0)를 6자리 문자열 '007810'으로 정규화"""
    if pd.isna(val):
        return ""
    s = str(val).strip()
    if s.endswith(".0"):
        s = s[:-2]
    # .KS, .KQ 등 접미사가 붙은 경우 제거 후 숫자만 추출
    s = s.split(".")[0].strip()
    digits = "".join(ch for ch in s if ch.isdigit())
    if not digits:
        return ""
    # 한국 6자리 종목코드인 경우 앞자리 0 채움
    return digits.zfill(6) if len(digits) <= 6 else digits


def clean_name(val) -> str:
    if pd.isna(val):
        return ""
    return str(val).strip()


def main():
    excel_file = Path(EXCEL_PATH)
    if not excel_file.exists():
        raise FileNotFoundError(f"엑셀 파일을 찾을 수 없습니다: {EXCEL_PATH}")

    # dtype=str로 읽되 원본 서식/숫자 손실 방지
    df = pd.read_excel(excel_file, sheet_name=SHEET_NAME)

    if NAME_COL not in df.columns or CODE_COL not in df.columns:
        raise ValueError(
            f"컬럼을 찾을 수 없습니다. 현재 컬럼 목록: {list(df.columns)}"
        )

    stock_map = {}
    skipped = 0

    for _, row in df.iterrows():
        name = clean_name(row[NAME_COL])
        code = normalize_code(row[CODE_COL])
        if not name or not code:
            skipped += 1
            continue
        stock_map[name] = code

    out_path = Path(OUTPUT_JSON)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(stock_map, f, ensure_ascii=False, indent=2)

    print(f"변환 완료: 총 {len(stock_map)}개 종목 저장 -> {out_path}")
    if skipped:
        print(f"빈 값/유효하지 않은 행 {skipped}건 건너뜀")


if __name__ == "__main__":
    main()
