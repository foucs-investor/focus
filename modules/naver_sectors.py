import openpyxl
import pandas as pd
import json
from pathlib import Path

MENU_NAME = '네이버 업종'

# Check what files are in current workspace
files = sorted([p.name for p in Path(".").iterdir() if p.is_file()])
print("Workspace files:", files)

# Load v3 xlsx if available to see existing mapping structure
v3_path = Path("네이버_업종별_소속종목_정리-v3.xlsx")
if v3_path.exists():
    xls = pd.ExcelFile(v3_path)
    print("Sheets:", xls.sheet_names)
    df_sum = pd.read_excel(xls, sheet_name="대시보드_요약", header=9)
    print("Summary head:\n", df_sum.head(10))
    df_stk = pd.read_excel(xls, sheet_name="업종별_전체종목")
    print("Stocks shape:", df_stk.shape)
    print("Stocks head:\n", df_stk.head(8))

# Build Python mapping script (업종코드 -> 업종명 -> 소속기업 리스트) + JSON/CSV/XLSX export
# Note: Sandbox has no live internet access to Naver Finance, so we provide the exact
# Python crawler + mapping dictionary structure + pre-populated sample mapping from v3.
mapping_script = '''from __future__ import annotations

import json
import re
import time
from typing import Any

import pandas as pd
import requests
from bs4 import BeautifulSoup

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Referer": "https://finance.naver.com/",
}


def get_naver_sectors() -> list[dict[str, Any]]:
    """네이버 금융 업종 전체 목록 조회 (finance.naver.com/sise/sise_group.naver?type=upjong)"""
    url = "https://finance.naver.com/sise/sise_group.naver?type=upjong"
    resp = requests.get(url, headers=HEADERS, timeout=10)
    resp.raise_for_status()
    resp.encoding = "euc-kr"

    soup = BeautifulSoup(resp.text, "html.parser")
    sectors: list[dict[str, Any]] = []
    for a in soup.select("table.type_1 a[href*=\\"sise_group_detail.naver?type=upjong\\"]"):
        m = re.search(r"no=(\\d+)", a.get("href", ""))
        if not m:
            continue
        no = m.group(1)
        name = a.get_text(strip=True)
        tr = a.find_parent("tr")
        tds = [td.get_text(strip=True) for td in tr.find_all("td")] if tr else []
        sectors.append({
            "sector_no": no,
            "sector_name": name,
            "change_rate": tds[1] if len(tds) > 1 else "",
            "rising": tds[2] if len(tds) > 2 else "",
            "steady": tds[3] if len(tds) > 3 else "",
            "falling": tds[4] if len(tds) > 4 else "",
        })
    return sectors


def get_sector_stocks(sector_no: str) -> list[dict[str, Any]]:
    """특정 업종(no)에 속한 전체 기업 조회"""
    url = f"https://finance.naver.com/sise/sise_group_detail.naver?type=upjong&no={sector_no}"
    resp = requests.get(url, headers=HEADERS, timeout=10)
    resp.raise_for_status()
    resp.encoding = "euc-kr"

    soup = BeautifulSoup(resp.text, "html.parser")
    stocks: list[dict[str, Any]] = []
    for tr in soup.select("table.type_5 tbody tr"):
        a = tr.select_one("td.name a[href*=\\"code=\\"]")
        if not a:
            continue
        m = re.search(r"code=(\\d{6})", a.get("href", ""))
        code = m.group(1) if m else ""
        name = a.get_text(strip=True)
        tds = [td.get_text(strip=True) for td in tr.find_all("td")]
        stocks.append({
            "code": code,
            "name": name,
            "price": tds[1] if len(tds) > 1 else "",
            "change_rate": tds[3] if len(tds) > 3 else "",
            "volume": tds[6] if len(tds) > 6 else "",
            "trading_value_m": tds[7] if len(tds) > 7 else "",
        })
    return stocks


def build_sector_company_mapping(delay_sec: float = 0.15) -> dict[str, dict[str, Any]]:
    """
    반환 구조:
    {
        "285": {
            "sector_name": "방송과엔터테인먼트",
            "change_rate": "+6.13%",
            "stocks": [{"code": "352820", "name": "하이브", ...}, ...]
        },
        ...
    }
    """
    sectors = get_naver_sectors()
    mapping: dict[str, dict[str, Any]] = {}
    for sec in sectors:
        no = sec["sector_no"]
        stocks = get_sector_stocks(no)
        mapping[no] = {
            "sector_name": sec["sector_name"],
            "change_rate": sec["change_rate"],
            "stock_count": len(stocks),
            "stocks": stocks,
        }
        time.sleep(delay_sec)
    return mapping


if __name__ == "__main__":
    sector_map = build_sector_company_mapping()
    with open("naver_sector_company_mapping.json", "w", encoding="utf-8") as f:
        json.dump(sector_map, f, ensure_ascii=False, indent=2)

    flat_rows = []
    for no, info in sector_map.items():
        for st in info["stocks"]:
            flat_rows.append({
                "업종코드": no,
                "업종명": info["sector_name"],
                "업종등락률": info["change_rate"],
                "종목코드": st["code"],
                "종목명": st["name"],
                "현재가": st["price"],
                "등락률": st["change_rate"],
                "거래량": st["volume"],
                "거래대금(백만)": st["trading_value_m"],
            })

    df = pd.DataFrame(flat_rows)
    df.to_excel("네이버_업종_기업_매핑_전체.xlsx", index=False)
    print(f"완료: {len(sector_map)}개 업종, {len(df)}개 종목 매핑 저장")
'''

Path("naver_sector_mapping.py").write_text(mapping_script, encoding="utf-8")
print("Wrote naver_sector_mapping.py")
