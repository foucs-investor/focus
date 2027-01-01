# modules/naver_sectors.py
from __future__ import annotations

from datetime import datetime
from io import BytesIO
import json
import os
import re
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd
import requests
import streamlit as st

# 사이드바 라디오 버튼에 표시될 메뉴명
MENU_NAME = "네이버 업종"

KST = ZoneInfo("Asia/Seoul")
PC_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Referer": "https://finance.naver.com/",
}
MOBILE_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
        "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
    ),
    "Referer": "https://m.stock.naver.com/",
}

FALLBACK_SECTORS: list[dict[str, Any]] = [
    {"업종코드": "285", "업종명": "방송과엔터테인먼트", "업종등락률(%)": 6.13, "상승": 38, "보합": 5, "하락": 10, "종목수": 53},
    {"업종코드": "263", "업종명": "소프트웨어", "업종등락률(%)": 5.31, "상승": 62, "보합": 5, "하락": 9, "종목수": 76},
    {"업종코드": "261", "업종명": "제약", "업종등락률(%)": 5.28, "상승": 145, "보합": 3, "하락": 15, "종목수": 163},
    {"업종코드": "279", "업종명": "건강관리기술", "업종등락률(%)": 4.94, "상승": 10, "보합": 0, "하락": 3, "종목수": 13},
    {"업종코드": "270", "업종명": "해운사", "업종등락률(%)": 4.27, "상승": 10, "보합": 0, "하락": 0, "종목수": 10},
]

FALLBACK_STOCKS: list[dict[str, Any]] = [
    {"업종코드": "285", "업종명": "방송과엔터테인먼트", "업종등락률(%)": 6.13, "종목코드": "352820", "종목명": "하이브", "현재가": 245000, "등락률(%)": 7.20, "거래량": 820000, "거래대금(백만)": 198000, "시장구분": "KOSPI", "수집상태": "샘플수집"},
    {"업종코드": "285", "업종명": "방송과엔터테인먼트", "업종등락률(%)": 6.13, "종목코드": "035900", "종목명": "JYP Ent.", "현재가": 78500, "등락률(%)": 6.40, "거래량": 510000, "거래대금(백만)": 39800, "시장구분": "KOSDAQ", "수집상태": "샘플수집"},
    {"업종코드": "285", "업종명": "방송과엔터테인먼트", "업종등락률(%)": 6.13, "종목코드": "041510", "종목명": "에스엠", "현재가": 104200, "등락률(%)": 5.90, "거래량": 430000, "거래대금(백만)": 44500, "시장구분": "KOSDAQ", "수집상태": "샘플수집"},
    {"업종코드": "285", "업종명": "방송과엔터테인먼트", "업종등락률(%)": 6.13, "종목코드": "122870", "종목명": "와이지엔터테인먼트", "현재가": 52300, "등락률(%)": 5.10, "거래량": 310000, "거래대금(백만)": 16100, "시장구분": "KOSDAQ", "수집상태": "샘플수집"},
    {"업종코드": "263", "업종명": "소프트웨어", "업종등락률(%)": 5.31, "종목코드": "035420", "종목명": "NAVER", "현재가": 218000, "등락률(%)": 5.80, "거래량": 1250000, "거래대금(백만)": 271000, "시장구분": "KOSPI", "수집상태": "샘플수집"},
    {"업종코드": "263", "업종명": "소프트웨어", "업종등락률(%)": 5.31, "종목코드": "035720", "종목명": "카카오", "현재가": 48900, "등락률(%)": 4.90, "거래량": 2400000, "거래대금(백만)": 116000, "시장구분": "KOSPI", "수집상태": "샘플수집"},
    {"업종코드": "261", "업종명": "제약", "업종등락률(%)": 5.28, "종목코드": "068270", "종목명": "셀트리온", "현재가": 192000, "등락률(%)": 5.60, "거래량": 980000, "거래대금(백만)": 187000, "시장구분": "KOSPI", "수집상태": "샘플수집"},
    {"업종코드": "261", "업종명": "제약", "업종등락률(%)": 5.28, "종목코드": "196170", "종목명": "알테오젠", "현재가": 342000, "등락률(%)": 6.10, "거래량": 610000, "거래대금(백만)": 207000, "시장구분": "KOSDAQ", "수집상태": "샘플수집"},
]


def _to_float(val: Any) -> float | None:
    if val is None:
        return None
    s = re.sub(r"[,%\s+]", "", str(val))
    if s in ("", "-", "N/A", "null", "None"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _to_int(val: Any) -> int | None:
    num = _to_float(val)
    return int(round(num)) if num is not None else None


@st.cache_data(ttl=900, show_spinner=False)
def fetch_all_sectors() -> tuple[pd.DataFrame, str]:
    """네이버 증권 전체 업종 목록 조회 (모바일 API 우선 → PC finance.naver.com 폴백)"""
    for url in (
        "https://m.stock.naver.com/api/stocks/upjong/group",
        "https://m.stock.naver.com/api/stocks/industry",
    ):
        try:
            resp = requests.get(url, headers=MOBILE_HEADERS, timeout=6)
            resp.raise_for_status()
            data = json.loads(resp.text)
            items = (
                data
                if isinstance(data, list)
                else (data.get("groups") or data.get("industries") or data.get("result") or [])
            )
            rows = []
            for it in items:
                if not isinstance(it, dict):
                    continue
                no = str(it.get("no") or it.get("code") or it.get("industryCode") or "").strip()
                name = str(it.get("name") or it.get("industryName") or "").strip()
                if not no or not name:
                    continue
                up = _to_int(it.get("risingCount") or it.get("upCount") or 0) or 0
                flat = _to_int(it.get("steadyCount") or it.get("flatCount") or 0) or 0
                down = _to_int(it.get("fallingCount") or it.get("downCount") or 0) or 0
                cnt = _to_int(it.get("stockCount") or it.get("totalCount")) or (up + flat + down)
                rows.append({
                    "업종코드": no,
                    "업종명": name,
                    "업종등락률(%)": _to_float(it.get("fluctuationsRatio") or it.get("changeRate")),
                    "상승": up,
                    "보합": flat,
                    "하락": down,
                    "종목수": cnt,
                })
            if rows:
                return pd.DataFrame(rows), "모바일 증권 API"
        except Exception:
            continue

    try:
        url = "https://finance.naver.com/sise/sise_group.naver?type=upjong"
        resp = requests.get(url, headers=PC_HEADERS, timeout=8)
        resp.raise_for_status()
        resp.encoding = "euc-kr"
        tables = pd.read_html(resp.text)
        rows = []
        for t in tables:
            if "업종명" not in t.columns:
                continue
            for _, r in t.dropna(subset=["업종명"]).iterrows():
                name = str(r["업종명"]).strip()
                if not name or name == "업종명":
                    continue
                up = _to_int(r.get("상승") or 0) or 0
                flat = _to_int(r.get("보합") or 0) or 0
                down = _to_int(r.get("하락") or 0) or 0
                rows.append({
                    "업종코드": "",
                    "업종명": name,
                    "업종등락률(%)": _to_float(r.get("전일대비")),
                    "상승": up,
                    "보합": flat,
                    "하락": down,
                    "종목수": up + flat + down,
                })
        if rows:
            return pd.DataFrame(rows), "PC 금융(sise_group)"
    except Exception:
        pass

    return pd.DataFrame(FALLBACK_SECTORS), "오프라인 샘플 폴백"


@st.cache_data(ttl=900, show_spinner=False)
def fetch_sector_stocks(sector_no: str, sector_name: str = "") -> pd.DataFrame:
    """특정 업종(no)의 전체 구성 종목 조회"""
    no = str(sector_no).strip()
    if no:
        for url in (
            f"https://m.stock.naver.com/api/stocks/upjong/{no}",
            f"https://m.stock.naver.com/api/stocks/industry/{no}/stocks",
        ):
            try:
                resp = requests.get(url, headers=MOBILE_HEADERS, timeout=6)
                resp.raise_for_status()
                data = json.loads(resp.text)
                items = (
                    data
                    if isinstance(data, list)
                    else (data.get("stocks") or data.get("items") or data.get("result") or [])
                )
                rows = []
                for it in items:
                    if not isinstance(it, dict):
                        continue
                    code = str(it.get("itemCode") or it.get("code") or "").strip().zfill(6)
                    name = str(it.get("stockName") or it.get("name") or "").strip()
                    if not code or not name:
                        continue
                    rows.append({
                        "업종코드": no,
                        "업종명": sector_name,
                        "종목코드": code,
                        "종목명": name,
                        "현재가": _to_int(it.get("closePrice") or it.get("nowVal") or it.get("price")),
                        "등락률(%)": _to_float(it.get("fluctuationsRatio") or it.get("changeRate")),
                        "거래량": _to_int(it.get("accumulatedTradingVolume") or it.get("quant")),
                        "거래대금(백만)": _to_int(it.get("accumulatedTradingValue") or it.get("amount")),
                        "시장구분": str(it.get("marketName") or it.get("market") or ""),
                        "수집상태": "수집완료",
                    })
                if rows:
                    return pd.DataFrame(rows)
            except Exception:
                continue

        try:
            url = f"https://finance.naver.com/sise/sise_group_detail.naver?type=upjong&no={no}"
            resp = requests.get(url, headers=PC_HEADERS, timeout=8)
            resp.raise_for_status()
            resp.encoding = "euc-kr"
            tables = pd.read_html(resp.text)
            rows = []
            for t in tables:
                if "종목명" not in t.columns:
                    continue
                for _, r in t.dropna(subset=["종목명"]).iterrows():
                    name = str(r["종목명"]).replace("*", "").strip()
                    if not name or name == "종목명":
                        continue
                    rows.append({
                        "업종코드": no,
                        "업종명": sector_name,
                        "종목코드": "",
                        "종목명": name,
                        "현재가": _to_int(r.get("현재가")),
                        "등락률(%)": _to_float(r.get("등락률")),
                        "거래량": _to_int(r.get("거래량")),
                        "거래대금(백만)": _to_int(r.get("거래대금")),
                        "시장구분": "",
                        "수집상태": "수집완료",
                    })
            if rows:
                return pd.DataFrame(rows)
        except Exception:
            pass

    sub = [s for s in FALLBACK_STOCKS if str(s["업종코드"]) == no]
    return pd.DataFrame(sub)


def build_excel_bytes(df_sectors: pd.DataFrame, df_all_stocks: pd.DataFrame, source_label: str) -> bytes:
    """전체 업종 요약 + 전체 소속 기업 엑셀(.xlsx) 생성"""
    buf = BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        df_sectors.to_excel(writer, sheet_name="대시보드_요약", index=False)
        df_all_stocks.to_excel(writer, sheet_name="업종별_전체종목", index=False)

        wb = writer.book
        for sheet_name in ("대시보드_요약", "업종별_전체종목"):
            ws = wb[sheet_name]
            ws.freeze_panes = "A2"
            ws.auto_filter.ref = ws.dimensions
            for col in ws.columns:
                col_letter = col[0].column_letter
                max_len = max((len(str(c.value or "")) for c in col), default=10)
                ws.column_dimensions[col_letter].width = min(max(max_len + 4, 12), 34)

        meta = pd.DataFrame([
            {"항목": "메뉴명", "값": MENU_NAME},
            {"항목": "데이터 출처", "값": source_label},
            {"항목": "생성시각(KST)", "값": datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S")},
            {"항목": "업종 수", "값": len(df_sectors)},
            {"항목": "총 종목 행 수", "값": len(df_all_stocks)},
        ])
        meta.to_excel(writer, sheet_name="수집_안내", index=False)
    buf.seek(0)
    return buf.getvalue()


def render() -> None:
    st.markdown(f"## 🏭 {MENU_NAME}")
    st.caption("네이버 증권 전체 업종 및 업종별 전체 소속 기업 조회 · 엑셀(.xlsx) 다운로드")

    df_sectors, source_label = fetch_all_sectors()
    st.info(f"데이터 출처: **{source_label}** | 업종 수: **{len(df_sectors)}개**")

    col_a, col_b, col_c = st.columns([2, 2, 2])
    with col_a:
        sort_col = st.selectbox("정렬 기준", ["업종등락률(%)", "종목수", "업종명"], index=0)
    with col_b:
        search_txt = st.text_input("업종명 검색", placeholder="예: 방송과엔터테인먼트, 반도체")
    with col_c:
        collect_all = st.checkbox("엑셀에 전 업종 소속 종목 일괄 수집 포함", value=False)

    view_sectors = df_sectors.copy()
    if search_txt.strip():
        view_sectors = view_sectors[view_sectors["업종명"].str.contains(search_txt.strip(), case=False, na=False)]
    if sort_col in view_sectors.columns:
        ascending = sort_col == "업종명"
        view_sectors = view_sectors.sort_values(sort_col, ascending=ascending, na_position="last")

    st.markdown("### 1. 전체 업종 현황")
    st.dataframe(view_sectors, use_container_width=True, hide_index=True)

    st.markdown("### 2. 선택 업종 소속 기업")
    options = [f"{r['업종코드']} | {r['업종명']} ({r['종목수']}개)" for _, r in view_sectors.iterrows()]
    if options:
        selected = st.selectbox("업종 선택", options, index=0)
        sel_code = selected.split("|")[0].strip()
        sel_name = selected.split("|")[1].split("(")[0].strip()
        df_sel_stocks = fetch_sector_stocks(sel_code, sel_name)
        st.dataframe(df_sel_stocks, use_container_width=True, hide_index=True)
    else:
        df_sel_stocks = pd.DataFrame(FALLBACK_STOCKS)

    if collect_all:
        frames = []
        prog = st.progress(0.0, text="전체 업종 소속 종목 수집 중...")
        total_n = max(len(df_sectors), 1)
        for i, (_, r) in enumerate(df_sectors.iterrows()):
            sub_df = fetch_sector_stocks(str(r["업종코드"]), str(r["업종명"]))
            if not sub_df.empty:
                frames.append(sub_df)
            prog.progress((i + 1) / total_n, text=f"수집 중: {r['업종명']} ({i+1}/{total_n})")
        prog.empty()
        df_export_stocks = pd.concat(frames, ignore_index=True) if frames else df_sel_stocks
    else:
        df_export_stocks = df_sel_stocks

    excel_bytes = build_excel_bytes(df_sectors, df_export_stocks, source_label)
    file_ts = datetime.now(KST).strftime("%Y%m%d_%H%M")
    st.download_button(
        label="📥 네이버_업종별_전체종목 엑셀 다운로드 (.xlsx)",
        data=excel_bytes,
        file_name=f"네이버_업종별_전체종목_{file_ts}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        type="primary",
    )


if __name__ == "__main__":
    st.set_page_config(page_title=MENU_NAME, layout="wide")
    render()
