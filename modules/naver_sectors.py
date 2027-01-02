# market_analysis_industry.py
from __future__ import annotations

from datetime import datetime, timedelta
import html
from io import BytesIO
import json
from pathlib import Path
import re
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import plotly.express as px
import requests
import streamlit as st
import yfinance as yf

# 사이드바 라디오 버튼에 표시될 메뉴명
MENU_NAME = "시장분석(업종별)"
KST = ZoneInfo("Asia/Seoul")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Referer": "https://finance.naver.com/",
    "Accept": "application/json, text/plain, */*",
}

DEFAULT_MAPPING_ROWS: list[dict[str, str]] = [
    {"종목코드": "000210", "종목명": "DL", "시장구분": "KOSPI", "섹터": "화학", "WI26": "화학", "네이버증권_업종별": "화학"},
    {"종목코드": "004840", "종목명": "DRB동일", "시장구분": "KOSPI", "섹터": "화학", "WI26": "화학", "네이버증권_업종별": "화학"},
    {"종목코드": "298050", "종목명": "HS효성첨단소재", "시장구분": "KOSPI", "섹터": "화학", "WI26": "화학", "네이버증권_업종별": "화학"},
    {"종목코드": "025000", "종목명": "KPX케미칼", "시장구분": "KOSPI", "섹터": "화학", "WI26": "화학", "네이버증권_업종별": "화학"},
    {"종목코드": "352820", "종목명": "하이브", "시장구분": "KOSPI", "섹터": "엔터", "WI26": "미디어", "네이버증권_업종별": "방송과엔터테인먼트"},
    {"종목코드": "035900", "종목명": "JYP Ent.", "시장구분": "KOSDAQ", "섹터": "엔터", "WI26": "미디어", "네이버증권_업종별": "방송과엔터테인먼트"},
    {"종목코드": "041510", "종목명": "에스엠", "시장구분": "KOSDAQ", "섹터": "엔터", "WI26": "미디어", "네이버증권_업종별": "방송과엔터테인먼트"},
    {"종목코드": "005930", "종목명": "삼성전자", "시장구분": "KOSPI", "섹터": "IT", "WI26": "반도체", "네이버증권_업종별": "반도체"},
    {"종목코드": "000660", "종목명": "SK하이닉스", "시장구분": "KOSPI", "섹터": "IT", "WI26": "반도체", "네이버증권_업종별": "반도체"},
    {"종목코드": "042700", "종목명": "한미반도체", "시장구분": "KOSPI", "섹터": "IT", "WI26": "반도체", "네이버증권_업종별": "반도체"},
]

OFFICIAL_76_SECTORS: list[str] = ['IT서비스', '가구', '가스유틸리티', '가정용기기와용품', '가정용품', '건강관리기술', '건강관리업체및서비스', '건강관리장비와용품', '건설', '건축자재', '건축제품', '게임엔터테인먼트', '광고', '교육서비스', '기계', '기타금융', '다각화된소비자서비스', '다각화된통신서비스', '담배', '도로와철도운송', '디스플레이장비및부품', '디스플레이패널', '레저용장비와제품', '무선통신서비스', '무역회사와판매업체', '문구류', '반도체와반도체장비', '방송과엔터테인먼트', '백화점과일반상점', '복합기업', '복합유틸리티', '부동산', '비철금속', '사무용전자제품', '상업서비스와공급품', '생명과학도구및서비스', '생명보험', '생물공학', '섬유,의류,신발,호화품', '소프트웨어', '손해보험', '식품', '식품과기본식료품소매', '양방향미디어와서비스', '에너지장비및서비스', '우주항공과국방', '운송인프라', '은행', '음료', '인터넷과카탈로그소매', '자동차', '자동차부품', '전기유틸리티', '전기장비', '전기제품', '전문소매', '전자장비와기기', '전자제품', '제약', '조선', '종이와목재', '증권', '창업투자', '철강', '출판', '컴퓨터와주변기기', '통신장비', '판매업체', '포장재', '항공사', '항공화물운송과물류', '해운사', '핸드셋', '호텔,레스토랑,레저', '화장품', '화학']

def _normalize_code(raw: Any) -> str:
    s = re.sub(r"[^0-9A-Za-z]", "", str(raw or "")).upper()
    if len(s) == 6:
        return s
    return s.zfill(6) if s.isdigit() and len(s) <= 6 else ""

def _normalize_market(raw: Any) -> str:
    m = str(raw or "").strip().upper()
    if "KQ" in m or "코스닥" in m or "KOSDAQ" in m:
        return "KOSDAQ"
    return "KOSPI"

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

# 프로젝트 내 고정 JSON 매핑 파일 탐색 경로 (루트/assets/data 폴더 지원)
MAPPING_JSON_CANDIDATES: tuple[Path, ...] = (
    Path("assets/all_stocks.json"),
    Path("data/all_stocks.json"),
    Path("all_stocks.json"),
    Path(__file__).resolve().parent / "assets" / "all_stocks.json",
    Path(__file__).resolve().parent.parent / "assets" / "all_stocks.json",
)

def _clean_mapping_df(df: pd.DataFrame, src_label: str) -> tuple[pd.DataFrame, str]:
    if df.empty:
        return pd.DataFrame(DEFAULT_MAPPING_ROWS), f"{src_label} (빈 데이터 → 내장 샘플)"

    df = df.dropna(how="all").copy()
    cols = list(df.columns)

    def _pick_col(candidates: list[str], fallback_idx: int) -> str | None:
        for cand in candidates:
            for c in cols:
                if cand in str(c).replace(" ", "").lower():
                    return c
        return cols[fallback_idx] if len(cols) > fallback_idx else None

    c_code = _pick_col(["종목코드", "code", "ticker"], 0)
    c_name = _pick_col(["종목명", "name"], 1)
    c_mkt = _pick_col(["시장구분", "market"], 2)
    c_sec = _pick_col(["섹터", "sector"], 3)
    c_wi26 = _pick_col(["wi26"], 4)
    c_ind = _pick_col(["네이버증권_업종별", "업종별", "업종명", "industry"], 5)

    out = pd.DataFrame({
        "종목코드": df[c_code].map(_normalize_code) if c_code else "",
        "종목명": df[c_name].astype(str).str.strip() if c_name else "",
        "시장구분": df[c_mkt].map(_normalize_market) if c_mkt else "KOSPI",
        "섹터": df[c_sec].astype(str).str.strip() if c_sec else "",
        "WI26": df[c_wi26].astype(str).str.strip() if c_wi26 else "",
        "네이버증권_업종별": df[c_ind].astype(str).str.strip() if c_ind else "",
    })
    out = out[
        (out["종목코드"].str.len() == 6)
        & (out["네이버증권_업종별"] != "")
        & (out["네이버증권_업종별"].str.lower() != "nan")
    ].copy()
    out = out.drop_duplicates(subset=["종목코드", "네이버증권_업종별"]).reset_index(drop=True)
    if out.empty:
        return pd.DataFrame(DEFAULT_MAPPING_ROWS), f"{src_label} (유효 행 없어 내장 샘플 사용)"
    return out, src_label

@st.cache_data(ttl=3600, show_spinner=False)
def _load_local_mapping() -> tuple[pd.DataFrame, str]:
    """저장된 JSON(assets/all_stocks.json 등)을 우선 로드하고, 없으면 로컬 엑셀/CSV를 탐색."""
    for p in MAPPING_JSON_CANDIDATES:
        if p.exists():
            try:
                raw = json.loads(p.read_text(encoding="utf-8"))
                rows = raw.get("rows", raw) if isinstance(raw, dict) else raw
                if isinstance(rows, list) and rows:
                    df = pd.DataFrame(rows)
                    return _clean_mapping_df(df, f"로컬 JSON: {p}")
            except Exception:
                continue

    for cand in (
        "assets/전종목_네이버증권_업종별.xlsx",
        "전종목_네이버증권_업종별.xlsx",
        "네이버_업종별_소속종목_정리-v3.xlsx",
        "네이버_업종별_소속종목_정리.xlsx",
    ):
        p = Path(cand)
        if p.exists():
            try:
                xls = pd.ExcelFile(p)
                for sh in xls.sheet_names:
                    tmp = pd.read_excel(xls, sheet_name=sh, dtype=str)
                    if "네이버증권_업종별" in tmp.columns or tmp.shape[1] >= 6:
                        return _clean_mapping_df(tmp, f"로컬 엑셀: {cand}")
            except Exception:
                continue

    return pd.DataFrame(DEFAULT_MAPPING_ROWS), "내장 샘플 매핑(assets/all_stocks.json 없음)"

@st.cache_data(ttl=600, show_spinner=False)
def _fetch_naver_official_sectors() -> dict[str, dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}
    mobile_map: dict[str, dict[str, Any]] = {}

    for url in (
        "https://m.stock.naver.com/api/stocks/upjong/group",
        "https://m.stock.naver.com/api/stocks/industry",
    ):
        try:
            resp = requests.get(url, headers=HEADERS, timeout=6)
            resp.raise_for_status()
            data = json.loads(resp.text)
            items = (
                data
                if isinstance(data, list)
                else (data.get("groups") or data.get("industries") or data.get("result") or [])
            )
            for it in items:
                if not isinstance(it, dict):
                    continue
                name = str(it.get("name") or it.get("industryName") or "").strip()
                rate = _to_float(it.get("fluctuationsRatio") or it.get("changeRate"))
                if name and rate is not None:
                    up = int(_to_float(it.get("risingCount") or it.get("upCount")) or 0)
                    flat = int(_to_float(it.get("steadyCount") or it.get("flatCount")) or 0)
                    down = int(_to_float(it.get("fallingCount") or it.get("downCount")) or 0)
                    mobile_map[name] = {
                        "no": str(it.get("no") or it.get("code") or "").strip(),
                        "daily_ret": round(rate, 2),
                        "up": up,
                        "flat": flat,
                        "down": down,
                        "count": up + flat + down,
                    }
        except Exception:
            continue

    try:
        from bs4 import BeautifulSoup
        url = "https://finance.naver.com/sise/sise_group.naver?type=upjong"
        resp = requests.get(url, headers=HEADERS, timeout=8)
        resp.raise_for_status()
        resp.encoding = "euc-kr"
        soup = BeautifulSoup(resp.text, "html.parser")
        for tr in soup.select("table.type_1 tr"):
            tds = [td.get_text(" ", strip=True) for td in tr.find_all("td")]
            if len(tds) < 7:
                continue
            name = tds[0].strip()
            rate = _to_float(tds[1])
            if not name or name == "업종명" or rate is None:
                continue
            up = int(_to_float(tds[4]) or 0)
            flat = int(_to_float(tds[5]) or 0)
            down = int(_to_float(tds[6]) or 0)
            a_tag = tr.find("a")
            no_val = ""
            if a_tag and a_tag.get("href"):
                m = re.search(r"no=(\d+)", a_tag["href"])
                if m:
                    no_val = m.group(1)
            merged[name] = {
                "no": no_val,
                "daily_ret": round(rate, 2),
                "up": up,
                "flat": flat,
                "down": down,
                "count": up + flat + down,
            }
    except Exception:
        pass

    for name, m_info in mobile_map.items():
        if name not in merged:
            merged[name] = m_info
        else:
            p_info = merged[name]
            if not p_info.get("no") and m_info.get("no"):
                p_info["no"] = m_info["no"]
            if (p_info["up"] + p_info["flat"] + p_info["down"]) == 0 and (m_info["up"] + m_info["flat"] + m_info["down"]) > 0:
                p_info["up"] = m_info["up"]
                p_info["flat"] = m_info["flat"]
                p_info["down"] = m_info["down"]
                p_info["count"] = m_info["count"]

    return merged

@st.cache_data(ttl=900, show_spinner=False)
def _fetch_index_series(benchmark: str, start_str: str, end_str: str) -> tuple[pd.Series, float, float, float]:
    ticker = "^KQ11" if "코스닥" in benchmark or "KQ11" in benchmark else "^KS11"
    fdr_sym = "KQ11" if ticker == "^KQ11" else "KS11"
    s = pd.Series(dtype=float)
    try:
        import FinanceDataReader as fdr
        idf = fdr.DataReader(fdr_sym, start_str, end_str)
        if isinstance(idf, pd.DataFrame) and not idf.empty and "Close" in idf.columns:
            idf.index = pd.to_datetime(idf.index)
            s = pd.to_numeric(idf["Close"], errors="coerce").dropna().sort_index()
    except Exception:
        pass
    if s.empty:
        try:
            ydf = yf.download(ticker, start=start_str, end=end_str, auto_adjust=True, progress=False)
            if isinstance(ydf, pd.DataFrame) and not ydf.empty:
                if isinstance(ydf.columns, pd.MultiIndex):
                    ydf.columns = ydf.columns.get_level_values(0)
                s = pd.to_numeric(ydf["Close"], errors="coerce").dropna()
                s.index = pd.to_datetime(s.index)
                s = s.sort_index()
        except Exception:
            pass
    if s.empty:
        return pd.Series(dtype=float), 0.0, 0.0, 0.0
    last_val = float(s.iloc[-1])
    prev_val = float(s.iloc[-2]) if len(s) >= 2 else last_val
    first_val = float(s.iloc[0])
    daily_ret = ((last_val / prev_val) - 1.0) * 100.0 if prev_val > 0 else 0.0
    period_ret = ((last_val / first_val) - 1.0) * 100.0 if first_val > 0 else 0.0
    return s, last_val, daily_ret, period_ret

@st.cache_data(ttl=900, show_spinner=False)
def _fetch_stock_closes(codes_markets: tuple[tuple[str, str], ...], start_str: str, end_str: str) -> pd.DataFrame:
    if not codes_markets:
        return pd.DataFrame()
    yf_tickers: list[str] = []
    code_to_yf: dict[str, str] = {}
    for code, mkt in codes_markets:
        sfx = ".KQ" if _normalize_market(mkt) == "KOSDAQ" else ".KS"
        yt = f"{code}{sfx}"
        yf_tickers.append(yt)
        code_to_yf[code] = yt
    close_df = pd.DataFrame()
    try:
        dl = yf.download(
            list(dict.fromkeys(yf_tickers)),
            start=start_str,
            end=end_str,
            auto_adjust=True,
            progress=False,
            group_by="ticker",
            threads=True,
        )
        if isinstance(dl, pd.DataFrame) and not dl.empty:
            series_map: dict[str, pd.Series] = {}
            if isinstance(dl.columns, pd.MultiIndex):
                for code, yt in code_to_yf.items():
                    if yt in dl.columns.get_level_values(0):
                        sub = dl[yt]
                        if "Close" in sub.columns:
                            s = pd.to_numeric(sub["Close"], errors="coerce")
                            s.index = pd.to_datetime(s.index)
                            series_map[code] = s
            elif "Close" in dl.columns and len(codes_markets) == 1:
                code = codes_markets[0][0]
                s = pd.to_numeric(dl["Close"], errors="coerce")
                s.index = pd.to_datetime(s.index)
                series_map[code] = s
            if series_map:
                close_df = pd.DataFrame(series_map).sort_index()
    except Exception:
        pass
    if not close_df.empty:
        close_df = close_df.loc[~close_df.index.duplicated(keep="last")].sort_index()
    return close_df

def _build_synthetic_industry_etfs(
    mapping_df: pd.DataFrame,
    close_df: pd.DataFrame,
    idx_series: pd.Series,
    ref_idx_daily_ret: float,
    official_sectors: dict[str, dict[str, Any]],
    bitmap_mode: str = "네이버 공식 업종 등락률(권장)",
    weighting: str = "동일가중(Equal)",
    outlier_cap_pct: float = 35.0,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    ret_matrix = close_df.pct_change().replace([np.inf, -np.inf], np.nan) if not close_df.empty else pd.DataFrame()
    if not ret_matrix.empty:
        ret_matrix = ret_matrix.where(ret_matrix.abs() <= (outlier_cap_pct / 100.0))
    idx_ret = idx_series.pct_change().replace([np.inf, -np.inf], np.nan) if not idx_series.empty else pd.Series(dtype=float)
    etf_cum_series: dict[str, pd.Series] = {}
    summary_rows: list[dict[str, Any]] = []
    mapped_groups = {k: v for k, v in mapping_df.groupby("네이버증권_업종별")}
    all_sector_names = list(dict.fromkeys(
        list(OFFICIAL_76_SECTORS) + list(mapped_groups.keys()) + list(official_sectors.keys())
    ))
    for ind_name in all_sector_names:
        grp = mapped_groups.get(ind_name)
        if grp is not None:
            codes = [c for c in grp["종목코드"].unique().tolist() if not ret_matrix.empty and c in ret_matrix.columns]
            names_preview = grp["종목명"].dropna().astype(str).unique().tolist()[:5]
            holdings_txt = ", ".join(names_preview) if names_preview else "-"
            member_cnt = int(grp["종목코드"].nunique())
        else:
            codes = []
            holdings_txt = "(공식업종만)"
            member_cnt = int(official_sectors.get(ind_name, {}).get("count", 0))
        if codes:
            sub_ret = ret_matrix[codes].dropna(how="all")
            if weighting == "거래대금/가격가중(근사)" and not close_df.empty:
                w = close_df[codes].iloc[0].fillna(0.0)
                w = w / w.sum() if w.sum() > 0 else pd.Series(1.0 / len(codes), index=codes)
                port_ret = sub_ret.fillna(0.0).mul(w, axis=1).sum(axis=1)
            else:
                port_ret = sub_ret.mean(axis=1, skipna=True).fillna(0.0)
            etf_daily_ret = float(port_ret.iloc[-1] * 100.0) if not port_ret.empty else 0.0
            cum_pct = ((1.0 + port_ret).cumprod() - 1.0) * 100.0
            if not cum_pct.empty:
                cum_pct.iloc[0] = 0.0
            etf_cum_series[ind_name] = cum_pct
            period_ret = float(cum_pct.iloc[-1]) if not cum_pct.empty else 0.0
        else:
            etf_daily_ret = 0.0
            period_ret = 0.0
        off = official_sectors.get(ind_name)
        if bitmap_mode.startswith("네이버 공식") and off is not None:
            daily_ret = float(off["daily_ret"])
            daily_src = "네이버공식"
            breadth_txt = f"상승{off['up']}·보합{off['flat']}·하락{off['down']}"
        else:
            daily_ret = round(etf_daily_ret, 2)
            daily_src = "가상ETF"
            breadth_txt = "-"
        if not idx_ret.empty and ind_name in etf_cum_series:
            idx_cum = ((1.0 + idx_ret.reindex(etf_cum_series[ind_name].index).fillna(0.0)).cumprod() - 1.0) * 100.0
            idx_period_ret = float(idx_cum.iloc[-1]) if not idx_cum.empty else 0.0
        else:
            idx_period_ret = float(((idx_series.iloc[-1] / idx_series.iloc[0]) - 1.0) * 100.0) if len(idx_series) >= 2 else 0.0
        if daily_ret > 0:
            color_zone = "상승"
        elif daily_ret < 0:
            color_zone = "하락"
        else:
            color_zone = "보합"
        rel_pct = daily_ret - ref_idx_daily_ret
        period_diff = period_ret - idx_period_ret
        summary_rows.append({
            "업종명(F열)": ind_name,
            "당일기준": daily_src,
            "종목현황": breadth_txt,
            "구성종목수": member_cnt,
            "시세매칭수": len(codes),
            "당일등락률(%)": round(daily_ret, 2),
            "기준지수대비(%)": round(rel_pct, 2),
            "색상구간": color_zone,
            "기간수익률(%)": round(period_ret, 2),
            "기간_지수대비(%)": round(period_diff, 2),
            "주요구성종목": holdings_txt,
        })
    df_etf_cum = pd.DataFrame(etf_cum_series).sort_index() if etf_cum_series else pd.DataFrame()
    df_summary = pd.DataFrame(summary_rows)
    if not df_summary.empty:
        df_summary = df_summary.sort_values("기준지수대비(%)", ascending=False).reset_index(drop=True)
    return df_etf_cum, df_summary

def _build_excel_bytes(df_mapping: pd.DataFrame, df_summary: pd.DataFrame, df_etf_cum: pd.DataFrame) -> bytes:
    buf = BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        df_summary.to_excel(writer, sheet_name="업종별_ETF_요약", index=False)
        df_mapping.to_excel(writer, sheet_name="원본_업종매핑", index=False)
        if not df_etf_cum.empty:
            df_etf_cum.to_excel(writer, sheet_name="업종별_누적수익률")
        ws_chk = writer.book.create_sheet(title="76개_업종_체크")
        present_set = set(df_summary["업종명(F열)"].tolist()) if not df_summary.empty else set()
        chk_rows = [
            {"순번": i + 1, "기준업종명": name, "표시여부": "포함" if name in present_set else "누락"}
            for i, name in enumerate(OFFICIAL_76_SECTORS)
        ]
        pd.DataFrame(chk_rows).to_excel(writer, sheet_name="76개_업종_체크", index=False)
    buf.seek(0)
    return buf.getvalue()

@st.cache_data(ttl=600, show_spinner=False)
def _fetch_sector_stocks_naver(sector_name: str, group_no: str = "") -> pd.DataFrame:
    local_cand = Path(f"네이버증권_업종별_{sector_name}.xlsx")
    if local_cand.exists():
        try:
            raw = pd.read_excel(local_cand, sheet_name=0, header=None)
            hdr_idx = next(
                (i for i in range(min(10, len(raw))) if "종목명" in [str(x).strip() for x in raw.iloc[i].tolist()]),
                None,
            )
            if hdr_idx is not None:
                headers = [str(h).strip() if pd.notna(h) else f"col_{i}" for i, h in enumerate(raw.iloc[hdr_idx].tolist())]
                df = raw.iloc[hdr_idx + 1:].copy()
                df.columns = headers
                df = df.dropna(subset=["종목명"]).reset_index(drop=True)
                if not df.empty:
                    rate_col = pd.to_numeric(df.get("등락률"), errors="coerce")
                    if rate_col.notna().any() and rate_col.abs().max() <= 1.5:
                        rate_col = rate_col * 100.0
                    out = pd.DataFrame({
                        "순위": range(1, len(df) + 1),
                        "종목코드": df.get("종목코드", pd.Series([""] * len(df))).map(_normalize_code),
                        "종목명": df["종목명"].astype(str).str.strip(),
                        "현재가": pd.to_numeric(df.get("현재가"), errors="coerce"),
                        "전일대비": pd.to_numeric(df.get("전일대비"), errors="coerce"),
                        "등락률(%)": rate_col,
                        "거래량": pd.to_numeric(df.get("거래량"), errors="coerce"),
                        "거래대금(억원)": pd.to_numeric(df.get("거래대금(억원)"), errors="coerce"),
                        "시가총액(억원)": pd.to_numeric(df.get("시가총액(억원)"), errors="coerce"),
                    })
                    out = out.dropna(subset=["종목명"]).reset_index(drop=True)
                    if out["현재가"].notna().any():
                        return out
        except Exception:
            pass

    rows: list[dict[str, Any]] = []

    # 1) PC 네이버금융 업종 상세 테이블 조회
    if group_no:
        try:
            from bs4 import BeautifulSoup
            url = f"https://finance.naver.com/sise/sise_group_detail.naver?type=upjong&no={group_no}"
            resp = requests.get(url, headers=HEADERS, timeout=8)
            resp.raise_for_status()
            resp.encoding = "euc-kr"
            soup = BeautifulSoup(resp.text, "html.parser")
            for tr in soup.select("table.type_5 tr"):
                a = tr.select_one("td.name a")
                if not a:
                    continue
                href = a.get("href") or ""
                m_code = re.search(r"code=([0-9A-Za-z]{6})", href)
                code = m_code.group(1) if m_code else ""
                tds = [td.get_text(" ", strip=True) for td in tr.find_all("td")]
                name = a.get_text(strip=True)
                price = _to_float(tds[1]) if len(tds) > 1 else None
                diff_val = _to_float(tds[2]) if len(tds) > 2 else None
                rate_val = _to_float(tds[3]) if len(tds) > 3 else None
                # 네이버금융 업종 상세 테이블: 보통 4=거래량, 5=거래대금(백만원), 8=시가총액(억원) (일부 레이아웃 대비 안전 파싱)
                vol = _to_float(tds[4]) if len(tds) > 4 else None
                amt_raw = _to_float(tds[5]) if len(tds) > 5 else None
                mcap_raw = _to_float(tds[8]) if len(tds) > 8 else (_to_float(tds[6]) if len(tds) > 6 and len(tds) <= 7 else None)
                # 거래대금(백만원) -> 억원 변환 (단, 이미 억원 수준이거나 비어있으면 보완)
                amt_eok = round(amt_raw / 100.0, 2) if amt_raw is not None else None
                rows.append({
                    "순위": len(rows) + 1,
                    "종목코드": code,
                    "종목명": name,
                    "현재가": price,
                    "전일대비": diff_val,
                    "등락률(%)": rate_val,
                    "거래량": vol,
                    "거래대금(억원)": amt_eok,
                    "시가총액(억원)": mcap_raw,
                })
        except Exception:
            pass

    # 2) 모바일 네이버증권 업종 구성종목 API 보완/대체
    if not rows and group_no:
        for api_url in (
            f"https://m.stock.naver.com/api/stocks/upjong/{group_no}/stocks?page=1&pageSize=100",
            f"https://m.stock.naver.com/api/stocks/industry/{group_no}/stocks?page=1&pageSize=100",
        ):
            try:
                resp = requests.get(api_url, headers=HEADERS, timeout=6)
                resp.raise_for_status()
                data = json.loads(resp.text)
                items = data.get("stocks") or data.get("result") or (data if isinstance(data, list) else [])
                for it in items:
                    if not isinstance(it, dict):
                        continue
                    code = _normalize_code(it.get("itemCode") or it.get("code"))
                    name = str(it.get("stockName") or it.get("name") or "").strip()
                    if not name:
                        continue
                    price = _to_float(it.get("closePrice") or it.get("nowVal"))
                    diff_val = _to_float(it.get("compareToPreviousClosePrice") or it.get("changeVal"))
                    rate_val = _to_float(it.get("fluctuationsRatio") or it.get("changeRate"))
                    vol = _to_float(it.get("accumulatedTradingVolume") or it.get("quant"))
                    amt_raw = _to_float(it.get("accumulatedTradingValue"))
                    mcap_str = str(it.get("marketValue") or "")
                    mcap_val = None
                    if "조" in mcap_str:
                        m_jo = re.search(r"([0-9,]+)\s*조", mcap_str)
                        m_eo = re.search(r"조\s*([0-9,]+)", mcap_str)
                        jo = float(m_jo.group(1).replace(",", "")) if m_jo else 0.0
                        eo = float(m_eo.group(1).replace(",", "")) if m_eo else 0.0
                        mcap_val = jo * 10000.0 + eo
                    rows.append({
                        "순위": len(rows) + 1,
                        "종목코드": code,
                        "종목명": name,
                        "현재가": price,
                        "전일대비": diff_val,
                        "등락률(%)": rate_val,
                        "거래량": vol,
                        "거래대금(억원)": round(amt_raw / 1e8, 2) if amt_raw is not None else None,
                        "시가총액(억원)": mcap_val,
                    })
                if rows:
                    break
            except Exception:
                continue

    if rows:
        return pd.DataFrame(rows)
    return pd.DataFrame()


@st.cache_data(ttl=600, show_spinner=False)
def _enrich_stocks_with_yf(stocks_df: pd.DataFrame, mapping_df: pd.DataFrame) -> pd.DataFrame:
    """가장 최근일 기준으로 현재가/전일대비/등락률/거래량/시가총액을 네이버 polling API 및 yfinance로 보완."""
    if stocks_df.empty:
        return stocks_df
    out = stocks_df.copy()
    if "종목코드" not in out.columns:
        out["종목코드"] = ""

    name_to_code_mkt: dict[str, tuple[str, str]] = {}
    for _, mr in mapping_df.iterrows():
        nm = str(mr.get("종목명", "")).strip()
        cd = _normalize_code(mr.get("종목코드", ""))
        mk = _normalize_market(mr.get("시장구분", "KOSPI"))
        if nm and cd:
            name_to_code_mkt[nm] = (cd, mk)

    # 종목코드 채우기
    for idx, r in out.iterrows():
        cd = _normalize_code(r.get("종목코드", ""))
        nm = str(r.get("종목명", "")).strip()
        if not cd and nm in name_to_code_mkt:
            cd = name_to_code_mkt[nm][0]
            out.at[idx, "종목코드"] = cd

    # 1) 네이버 polling API 일괄 조회 (가장 최근일 종가/전일대비/등락률/거래량/시총)
    codes_unique = [c for c in out["종목코드"].map(_normalize_code).unique().tolist() if len(c) == 6]
    need_detail = (
        out["현재가"].isna().any()
        or out["거래대금(억원)"].isna().any()
        or out["시가총액(억원)"].isna().any()
    )
    if codes_unique and need_detail:
        try:
            for i in range(0, len(codes_unique), 60):
                chunk = codes_unique[i:i + 60]
                q = ",".join(chunk)
                url = f"https://polling.finance.naver.com/api/realtime/domestic/stock/{q}"
                resp = requests.get(url, headers=HEADERS, timeout=6)
                resp.raise_for_status()
                data = json.loads(resp.text)
                datas = data.get("datas") or []
                by_code = {str(d.get("itemCode") or "").strip(): d for d in datas if isinstance(d, dict)}
                for idx, r in out.iterrows():
                    cd = _normalize_code(r.get("종목코드", ""))
                    d = by_code.get(cd)
                    if not d:
                        continue
                    cp = _to_float(d.get("closePrice"))
                    cv = _to_float(d.get("compareToPreviousClosePrice"))
                    cr = _to_float(d.get("fluctuationsRatio"))
                    vol = _to_float(d.get("accumulatedTradingVolume"))
                    amt = _to_float(d.get("accumulatedTradingValue"))
                    if pd.isna(r.get("현재가")) and cp is not None:
                        out.at[idx, "현재가"] = cp
                    if pd.isna(r.get("전일대비")) and cv is not None:
                        out.at[idx, "전일대비"] = cv
                    if pd.isna(r.get("등락률(%)")) and cr is not None:
                        out.at[idx, "등락률(%)"] = cr
                    if pd.isna(r.get("거래량")) and vol is not None:
                        out.at[idx, "거래량"] = vol
                    if pd.isna(r.get("거래대금(억원)")):
                        if amt is not None:
                            out.at[idx, "거래대금(억원)"] = round(amt / 1e8, 2)
                        elif cp is not None and vol is not None:
                            out.at[idx, "거래대금(억원)"] = round((cp * vol) / 1e8, 2)
                    mcap_val = _to_float(d.get("marketValue"))
                    if pd.isna(r.get("시가총액(억원)")) and mcap_val is not None:
                        out.at[idx, "시가총액(억원)"] = round(mcap_val / 1e8, 2) if mcap_val > 1e7 else mcap_val
        except Exception:
            pass

    # 1-b) 여전히 거래대금/시가총액이 비어 있는 종목은 네이버 모바일 basic API로 보완
    missing_meta_codes = [
        _normalize_code(r.get("종목코드", ""))
        for _, r in out.iterrows()
        if len(_normalize_code(r.get("종목코드", ""))) == 6
        and (pd.isna(r.get("시가총액(억원)")) or pd.isna(r.get("거래대금(억원)")))
    ]
    if missing_meta_codes:
        basic_map: dict[str, tuple[float | None, float | None]] = {}
        for cd in list(dict.fromkeys(missing_meta_codes))[:40]:
            try:
                b_url = f"https://m.stock.naver.com/api/stock/{cd}/basic"
                b_resp = requests.get(b_url, headers=HEADERS, timeout=4)
                if b_resp.status_code != 200:
                    continue
                b_data = json.loads(b_resp.text)
                mcap_txt = str(b_data.get("marketValue") or "")
                mcap_eok = None
                if mcap_txt:
                    jo = 0.0
                    eok = 0.0
                    m_jo = re.search(r"([0-9,]+)\s*조", mcap_txt)
                    m_eo = re.search(r"(?:조|^)\s*([0-9,]+)\s*억?", mcap_txt)
                    if m_jo:
                        jo = float(m_jo.group(1).replace(",", ""))
                        m_eo2 = re.search(r"조\s*([0-9,]+)", mcap_txt)
                        eok = float(m_eo2.group(1).replace(",", "")) if m_eo2 else 0.0
                        mcap_eok = jo * 10000.0 + eok
                    else:
                        v = _to_float(mcap_txt)
                        if v is not None:
                            mcap_eok = v
                tv_txt = b_data.get("accumulatedTradingValue")
                tv_eok = None
                if tv_txt is not None:
                    tv_num = _to_float(tv_txt)
                    if tv_num is not None:
                        tv_eok = round(tv_num / 1e8, 2) if tv_num > 1e6 else tv_num
                basic_map[cd] = (tv_eok, mcap_eok)
            except Exception:
                continue
        if basic_map:
            for idx, r in out.iterrows():
                cd = _normalize_code(r.get("종목코드", ""))
                if cd in basic_map:
                    tv_eok, mcap_eok = basic_map[cd]
                    if pd.isna(r.get("거래대금(억원)")) and tv_eok is not None:
                        out.at[idx, "거래대금(억원)"] = tv_eok
                    if pd.isna(r.get("시가총액(억원)")) and mcap_eok is not None:
                        out.at[idx, "시가총액(억원)"] = mcap_eok

    # 1-c) 최종 안전망: 현재가·거래량이 있는데 거래대금이 비어 있으면 근사 거래대금(현재가*거래량/1억) 계산
    for idx, r in out.iterrows():
        if pd.isna(r.get("거래대금(억원)")) and pd.notna(r.get("현재가")) and pd.notna(r.get("거래량")):
            out.at[idx, "거래대금(억원)"] = round(float(r["현재가"]) * float(r["거래량"]) / 1e8, 2)

    # 2) 여전히 현재가/거래량이 비어 있는 종목은 yfinance 최근 5일 종가/거래량으로 보완
    if out["현재가"].isna().any():
        code_to_mkt = {cd: mk for cd, mk in name_to_code_mkt.values()}
        tickers: list[str] = []
        code_to_ticker: dict[str, str] = {}
        for cd in codes_unique:
            mk = code_to_mkt.get(cd, "KOSPI")
            sfx = ".KQ" if mk == "KOSDAQ" else ".KS"
            yt = f"{cd}{sfx}"
            tickers.append(yt)
            code_to_ticker[cd] = yt
        if tickers:
            try:
                dl = yf.download(
                    list(dict.fromkeys(tickers)),
                    period="5d",
                    auto_adjust=True,
                    progress=False,
                    group_by="ticker",
                    threads=True,
                )
                if isinstance(dl, pd.DataFrame) and not dl.empty:
                    for idx, r in out.iterrows():
                        cd = _normalize_code(r.get("종목코드", ""))
                        yt = code_to_ticker.get(cd)
                        if not yt:
                            continue
                        sub = dl[yt] if isinstance(dl.columns, pd.MultiIndex) and yt in dl.columns.get_level_values(0) else dl
                        if "Close" in sub.columns:
                            closes = pd.to_numeric(sub["Close"], errors="coerce").dropna()
                            if len(closes) >= 1 and pd.isna(out.at[idx, "현재가"]):
                                last_p = float(closes.iloc[-1])
                                prev_p = float(closes.iloc[-2]) if len(closes) >= 2 else last_p
                                diff_p = last_p - prev_p
                                rate_p = (diff_p / prev_p * 100.0) if prev_p > 0 else 0.0
                                out.at[idx, "현재가"] = round(last_p, 0)
                                if pd.isna(out.at[idx, "전일대비"]):
                                    out.at[idx, "전일대비"] = round(diff_p, 0)
                                if pd.isna(out.at[idx, "등락률(%)"]):
                                    out.at[idx, "등락률(%)"] = round(rate_p, 2)
                        if "Volume" in sub.columns and pd.isna(out.at[idx, "거래량"]):
                            vols = pd.to_numeric(sub["Volume"], errors="coerce").dropna()
                            if len(vols) >= 1:
                                out.at[idx, "거래량"] = float(vols.iloc[-1])
            except Exception:
                pass
    return out

def _format_krw_eok(val: Any) -> str:
    if val is None or (isinstance(val, float) and np.isnan(val)):
        return "-"
    v = float(val)
    if v >= 10000:
        jo = int(v // 10000)
        eok = int(round(v % 10000))
        return f"{jo:,}조 {eok:,}억" if eok > 0 else f"{jo:,}조"
    return f"{v:,.0f}억"

def _extract_clicked_sector(selection_event: Any, fallback_sector: str) -> str:
    try:
        pts = None
        if isinstance(selection_event, dict):
            pts = selection_event.get("selection", {}).get("points")
        else:
            sel = getattr(selection_event, "selection", None)
            pts = getattr(sel, "points", None) if sel is not None else None
        if pts and isinstance(pts, list):
            for pt in pts:
                lbl = (pt.get("label") or pt.get("id")) if isinstance(pt, dict) else (getattr(pt, "label", None) or getattr(pt, "id", None))
                if lbl and not str(lbl).startswith("기준지수") and not str(lbl).startswith("전업종 당일"):
                    return str(lbl)
    except Exception:
        pass
    return fallback_sector

import urllib.parse
import urllib.request

import os

FNGUIDE_URL_TEMPLATE = "https://wcomp.fnguide.com/?c_id=AA&menu_type=01&cmp_cd={code}"

def _get_secret_or_env(key: str, default: str = "") -> str:
    try:
        if hasattr(st, "secrets") and key in st.secrets:
            val = str(st.secrets[key]).strip()
            if val:
                return val
    except Exception:
        pass
    env_val = str(os.environ.get(key, "")).strip()
    return env_val if env_val else default

def _get_naver_credentials(override_id: str = "", override_secret: str = "") -> tuple[str, str]:
    client_id = (override_id or "").strip() or _get_secret_or_env("NAVER_CLIENT_ID", "")
    client_secret = (override_secret or "").strip() or _get_secret_or_env("NAVER_CLIENT_SECRET", "")
    return client_id, client_secret

def _clean_html_text(text: str) -> str:
    if not text:
        return ""
    no_tags = re.sub(r"<.*?>", "", str(text))
    return html.unescape(no_tags).strip()

def search_naver_blog(query: str, client_id: str = "", client_secret: str = "", display: int = 100, start: int = 1) -> list[dict]:
    import urllib.parse, urllib.request
    resolved_id, resolved_secret = _get_naver_credentials(client_id, client_secret)
    if not resolved_id or not resolved_secret:
        return []
    enc_text = urllib.parse.quote(query)
    url = f"https://openapi.naver.com/v1/search/blog.json?query={enc_text}&display={display}&start={start}&sort=date"
    req = urllib.request.Request(url)
    req.add_header("X-Naver-Client-Id", resolved_id)
    req.add_header("X-Naver-Client-Secret", resolved_secret)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            if resp.getcode() == 200:
                return json.loads(resp.read().decode("utf-8")).get("items", [])
    except Exception:
        pass
    return []




STAGE_VISUAL_STYLE: dict[str, dict[str, str]] = {
    "1단계 (바닥/기초)": {
        "line": "#10b981",
        "fill": "rgba(16, 185, 129, 0.10)",
        "short": "1단계 (S1)",
    },
    "2단계 (상승 국면)": {
        "line": "#22c55e",
        "fill": "rgba(34, 197, 94, 0.14)",
        "short": "2단계 (S2)",
    },
    "3단계 (천장/횡보)": {
        "line": "#f59e0b",
        "fill": "rgba(245, 158, 11, 0.12)",
        "short": "3단계 (S3)",
    },
    "4단계 (하락 국면)": {
        "line": "#ef4444",
        "fill": "rgba(239, 68, 68, 0.12)",
        "short": "4단계 (S4)",
    },
    "데이터 부족": {
        "line": "#94a3b8",
        "fill": "rgba(148, 163, 184, 0.08)",
        "short": "N/A",
    },
}

# ==============================================================================
# 3. 기업명 기반 주가 및 기준지수 데이터 조회 함수
# ==============================================================================
def _try_yfinance_history(
    ticker: str, start_date: datetime, end_date: datetime
) -> pd.DataFrame:
    """주어진 티커로 yfinance 일별 종가, 거래량 및 50일/150일/200일 이동평균선 데이터를 조회합니다."""
    try:
        one_year_start = end_date - timedelta(days=365)
        effective_start = min(start_date, one_year_start)
        lookback_start = effective_start - timedelta(days=460)

        hist = yf.Ticker(ticker).history(
            start=lookback_start.strftime("%Y-%m-%d"),
            end=(end_date + timedelta(days=1)).strftime("%Y-%m-%d"),
            auto_adjust=True,
        )
        if hist is None or hist.empty or "Close" not in hist.columns:
            return pd.DataFrame()

        cols_to_use = ["Close"]
        if "Volume" in hist.columns:
            cols_to_use.append("Volume")

        df_stock = hist[cols_to_use].dropna(subset=["Close"]).reset_index()
        if "Volume" not in df_stock.columns:
            df_stock["Volume"] = 0.0
        else:
            df_stock["Volume"] = pd.to_numeric(
                df_stock["Volume"], errors="coerce"
            ).fillna(0.0)

        df_stock["Close"] = pd.to_numeric(df_stock["Close"], errors="coerce")
        df_stock = df_stock.dropna(subset=["Close"])

        date_col = df_stock.columns[0]
        df_stock["Date"] = pd.to_datetime(df_stock[date_col]).dt.strftime("%Y-%m-%d")
        df_stock = (
            df_stock.groupby("Date", as_index=False)
            .agg({"Close": "last", "Volume": "last"})
            .sort_values("Date")
            .reset_index(drop=True)
        )
        df_stock["MA50"] = df_stock["Close"].rolling(window=50, min_periods=10).mean()
        df_stock["MA150"] = df_stock["Close"].rolling(window=150, min_periods=30).mean()
        df_stock["MA200"] = df_stock["Close"].rolling(window=200, min_periods=40).mean()

        start_str = effective_start.strftime("%Y-%m-%d")
        end_str = end_date.strftime("%Y-%m-%d")
        df_stock = df_stock[
            (df_stock["Date"] >= start_str) & (df_stock["Date"] <= end_str)
        ].reset_index(drop=True)

        return df_stock[["Date", "Close", "Volume", "MA50", "MA150", "MA200"]]
    except Exception:
        return pd.DataFrame()


def _fetch_benchmark_close(
    ticker: str, start_date: datetime, end_date: datetime
) -> pd.Series:
    """Mansfield RS 계산용 기준지수(^KS11 / ^KQ11) 일별 종가 시리즈를 조회합니다."""
    try:
        one_year_start = end_date - timedelta(days=365)
        effective_start = min(start_date, one_year_start)
        lookback_start = effective_start - timedelta(days=520)

        hist = yf.Ticker(ticker).history(
            start=lookback_start.strftime("%Y-%m-%d"),
            end=(end_date + timedelta(days=1)).strftime("%Y-%m-%d"),
            auto_adjust=True,
        )
        if hist is None or hist.empty or "Close" not in hist.columns:
            return pd.Series(dtype=float)

        df_idx = hist[["Close"]].dropna(subset=["Close"]).reset_index()
        date_col = df_idx.columns[0]
        df_idx["Date"] = pd.to_datetime(df_idx[date_col]).dt.strftime("%Y-%m-%d")
        df_idx["Close"] = pd.to_numeric(df_idx["Close"], errors="coerce")
        df_idx = (
            df_idx.dropna(subset=["Close"])
            .groupby("Date", as_index=False)["Close"]
            .last()
            .sort_values("Date")
        )
        dt_index = pd.to_datetime(df_idx["Date"])
        return pd.Series(df_idx["Close"].to_numpy(dtype=float), index=dt_index)
    except Exception:
        return pd.Series(dtype=float)


def resolve_korean_ticker(
    company_name: str, manual_ticker: str = ""
) -> tuple[list[str], str, str, str]:
    """
    기업명 또는 수동 입력 티커로부터 yfinance 티커 후보 목록, 종목명, 6자리 종목코드, 시장구분을 반환합니다.
    반환값: (candidates, resolved_name, code_6digit, market_label)
    """
    manual = manual_ticker.strip().upper()
    if manual:
        m_code = re.search(r"(\d{6})", manual)
        code_6 = m_code.group(1) if m_code else ""
        mkt = "KOSDAQ" if manual.endswith(".KQ") else "KOSPI"
        if manual.endswith((".KS", ".KQ")):
            return [manual], manual, code_6, mkt
        if re.fullmatch(r"\d{6}", manual):
            return [f"{manual}.KS", f"{manual}.KQ"], manual, manual, mkt
        return [manual], manual, code_6, mkt

    query = company_name.strip()
    if not query:
        return [], "", "", "KOSPI"

    if re.fullmatch(r"\d{6}", query):
        return [f"{query}.KS", f"{query}.KQ"], query, query, "KOSPI"

    upper_q = query.upper()
    if upper_q.endswith((".KS", ".KQ")):
        m_code = re.search(r"(\d{6})", upper_q)
        mkt = "KOSDAQ" if upper_q.endswith(".KQ") else "KOSPI"
        return [upper_q], upper_q, (m_code.group(1) if m_code else ""), mkt

    candidates: list[str] = []
    resolved_name = query
    found_code = ""
    market_label = "KOSPI"
    try:
        ac_url = (
            "https://ac.stock.naver.com/ac"
            f"?q={urllib.parse.quote(query)}&target=stock"
        )
        req = urllib.request.Request(
            ac_url,
            headers={
                "User-Agent": "Mozilla/5.0",
                "Referer": "https://finance.naver.com/",
            },
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
            items = payload.get("items", [])
            for item in items:
                code = str(item.get("code", "")).strip()
                market = str(item.get("market", "")).upper()
                name = str(item.get("name", "")).strip()
                if re.fullmatch(r"\d{6}", code):
                    found_code = code
                    if name and resolved_name == query:
                        resolved_name = name
                    is_kq = "KOSDAQ" in market
                    market_label = "KOSDAQ" if is_kq else "KOSPI"
                    suffix = ".KQ" if is_kq else ".KS"
                    alt_suffix = ".KS" if suffix == ".KQ" else ".KQ"
                    for t in (f"{code}{suffix}", f"{code}{alt_suffix}"):
                        if t not in candidates:
                            candidates.append(t)
                    if candidates:
                        break
    except Exception:
        pass

    if not candidates:
        try:
            yf_url = (
                "https://query2.finance.yahoo.com/v1/finance/search"
                f"?q={urllib.parse.quote(query)}&quotesCount=5&newsCount=0"
            )
            req = urllib.request.Request(
                yf_url, headers={"User-Agent": "Mozilla/5.0"}
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                for q_item in data.get("quotes", []):
                    sym = str(q_item.get("symbol", "")).strip()
                    if sym.endswith((".KS", ".KQ")) and sym not in candidates:
                        candidates.append(sym)
                        market_label = "KOSDAQ" if sym.endswith(".KQ") else "KOSPI"
                        m_code = re.search(r"(\d{6})", sym)
                        if m_code and not found_code:
                            found_code = m_code.group(1)
                        resolved_name = (
                            q_item.get("shortname")
                            or q_item.get("longname")
                            or query
                        )
                        break
        except Exception:
            pass

    return candidates, resolved_name, found_code, market_label


def fetch_stock_history(
    company_name: str,
    start_date: datetime,
    end_date: datetime,
    manual_ticker: str = "",
) -> tuple[pd.DataFrame, str | None, str, str, str]:
    """
    검색 기간 및 최근 1년 차트용 일별 주가(종가, 거래량 및 이동평균선)와 시장정보를 가져옵니다.
    반환값: (df_stock, ticker, resolved_name, code_6digit, market_label)
    """
    candidates, resolved_name, code_6, market_label = resolve_korean_ticker(
        company_name, manual_ticker=manual_ticker
    )
    for ticker in candidates:
        df_stock = _try_yfinance_history(ticker, start_date, end_date)
        if not df_stock.empty:
            resolved_mkt = (
                "KOSDAQ"
                if str(ticker).endswith(".KQ")
                else ("KOSPI" if str(ticker).endswith(".KS") else market_label)
            )
            return df_stock, ticker, resolved_name, code_6, resolved_mkt

    fallback_ticker = candidates[0] if candidates else None
    return pd.DataFrame(), fallback_ticker, resolved_name, code_6, market_label


def build_external_links(
    keyword: str, resolved_name: str, code_6: str
) -> tuple[str, str]:
    """
    기업명만으로 Google 뉴스(최근 1주) 검색 URL을 생성하고,
    종목코드가 있으면 FnGuide URL을 생성합니다.
    """
    company_query = (resolved_name or keyword).strip()
    google_url = (
        "https://www.google.com/search?q="
        f"{urllib.parse.quote(company_query)}"
        "&newwindow=1&tbm=nws&tbs=qdr:w"
    )
    if code_6 and re.fullmatch(r"\d{6}", code_6):
        fnguide_url = FNGUIDE_URL_TEMPLATE.format(code=code_6)
    else:
        fnguide_url = "https://wcomp.fnguide.com/?c_id=AA&menu_type=01"
    return google_url, fnguide_url

# ==============================================================================
# 4. 단계 분류 · 구간 블록 · Mansfield RS · 최근 돌파 감지 로직
# ==============================================================================
def _compute_mansfield_rs(s_series: pd.Series, bench_series: pd.Series) -> pd.Series:
    """종목 주가 대비 기준지수 상대강도(Mansfield RS, %)를 계산합니다."""
    s_clean = pd.to_numeric(s_series, errors="coerce").ffill().bfill()
    if bench_series is None or bench_series.empty:
        return pd.Series(0.0, index=s_series.index, dtype=float)

    b_clean = pd.to_numeric(bench_series, errors="coerce").ffill().bfill()
    bench_aligned = b_clean.reindex(s_series.index).ffill().bfill()

    rs_ratio = s_clean / bench_aligned.replace(0.0, np.nan)
    rs_ratio = rs_ratio.replace([np.inf, -np.inf], np.nan).ffill().bfill()

    rs_ma = rs_ratio.rolling(window=252, min_periods=40).mean()
    mrs = ((rs_ratio / rs_ma.replace(0.0, np.nan)) - 1.0) * 100.0
    mrs = (
        mrs.replace([np.inf, -np.inf], np.nan)
        .interpolate(method="linear", limit_direction="both")
        .fillna(0.0)
    )
    return mrs


def _compute_vol_ratio_4w(vol_s: pd.Series) -> pd.Series:
    """각 봉 거래량의 직전 4주(20거래일 기준, 없으면 직전 4봉) 평균 거래량 대비 배수를 계산합니다."""
    v_clean = pd.to_numeric(vol_s, errors="coerce").fillna(0.0)
    win_20 = v_clean.shift(1).rolling(window=20, min_periods=5).mean()
    win_4 = v_clean.shift(1).rolling(window=4, min_periods=1).mean()
    avg_prior = win_20.combine_first(win_4)
    ratio = np.where(avg_prior > 0, v_clean / avg_prior, 0.0)
    return pd.Series(ratio, index=v_clean.index, dtype=float)


def _classify_stage_sequence(
    price_s: pd.Series, ma_s: pd.Series, slope_lookback: int = 20
) -> list[str]:
    stages: list[str] = []
    closes = price_s.to_numpy(dtype=float)
    mas = ma_s.to_numpy(dtype=float)
    prev_trend: str | None = None

    for i in range(len(price_s)):
        c_val = closes[i]
        m_val = mas[i]
        prev_idx = max(0, i - slope_lookback)
        prev_m = mas[prev_idx]

        if (
            not (np.isfinite(c_val) and np.isfinite(m_val) and np.isfinite(prev_m))
            or m_val <= 0
        ):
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


def _build_stage_blocks(index_dt: pd.DatetimeIndex, stages: list[str]) -> list[dict]:
    blocks: list[dict] = []
    if len(index_dt) == 0 or not stages:
        return blocks

    start_idx = 0
    cur_stage = stages[0]
    for i in range(1, len(stages)):
        if stages[i] != cur_stage:
            blocks.append(
                {
                    "stage": cur_stage,
                    "start_idx": start_idx,
                    "end_idx": i - 1,
                    "start_date": index_dt[start_idx],
                    "end_date": index_dt[i - 1],
                }
            )
            start_idx = i
            cur_stage = stages[i]

    blocks.append(
        {
            "stage": cur_stage,
            "start_idx": start_idx,
            "end_idx": len(stages) - 1,
            "start_date": index_dt[start_idx],
            "end_date": index_dt[len(stages) - 1],
        }
    )
    return blocks


def _find_most_recent_breakout(
    price_s: pd.Series,
    ma_s: pd.Series,
    vol_ratio_s: pd.Series,
    mrs_s: pd.Series,
    vol_mult: float = 2.0,
) -> dict:
    n = len(price_s)
    curr_ratio_last = (
        float(vol_ratio_s.iloc[-1]) if n > 0 and not vol_ratio_s.empty else 0.0
    )
    curr_mrs_last = float(mrs_s.iloc[-1]) if n > 0 and not mrs_s.empty else 0.0

    if n < 2:
        return {
            "has_recent_breakout": False,
            "latest_breakout_dt": None,
            "latest_breakout_date_str": None,
            "latest_breakout_price": None,
            "breakout_vol_ratio": float(curr_ratio_last),
            "breakout_rs": float(curr_mrs_last),
            "breakout_summary_text": "",
            "curr_vol_ratio_4w": float(curr_ratio_last),
            "curr_rs": float(curr_mrs_last),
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

        ratio_val = float(vol_ratio_s.iloc[pos]) if pos < len(vol_ratio_s) else 0.0
        mrs_val = float(mrs_s.iloc[pos]) if pos < len(mrs_s) else 0.0

        if ratio_val >= vol_mult:
            dt_obj = pd.Timestamp(price_s.index[pos])
            date_str = dt_obj.strftime("%Y-%m-%d")
            summary_label = f"최근돌파: {date_str}, {ratio_val:.2f}배, RS {mrs_val:+.2f}%"
            return {
                "has_recent_breakout": True,
                "latest_breakout_dt": dt_obj,
                "latest_breakout_date_str": date_str,
                "latest_breakout_price": curr_close,
                "breakout_vol_ratio": float(ratio_val),
                "breakout_rs": float(mrs_val),
                "breakout_summary_text": summary_label,
                "curr_vol_ratio_4w": float(curr_ratio_last),
                "curr_rs": float(curr_mrs_last),
            }

    return {
        "has_recent_breakout": False,
        "latest_breakout_dt": None,
        "latest_breakout_date_str": None,
        "latest_breakout_price": None,
        "breakout_vol_ratio": float(curr_ratio_last),
        "breakout_rs": float(curr_mrs_last),
        "breakout_summary_text": "",
        "curr_vol_ratio_4w": float(curr_ratio_last),
        "curr_rs": float(curr_mrs_last),
    }

def build_price_and_blog_chart(
    result_df: pd.DataFrame,
    df_stock: pd.DataFrame,
    bench_series: pd.Series,
    bench_label: str,
    keyword: str,
    ticker: str | None,
    start_date: datetime,
    end_date: datetime,
) -> tuple[go.Figure, dict]:
    price_start_dt = pd.Timestamp(end_date) - timedelta(days=365)
    price_end_dt = pd.Timestamp(end_date)
    all_dates_idx = pd.date_range(
        start=price_start_dt.normalize(), end=price_end_dt.normalize(), freq="D"
    )
    base_df = pd.DataFrame({"Date": all_dates_idx.strftime("%Y-%m-%d")})

    blog_counts = (
        result_df.groupby("날짜")
        .size()
        .reset_index(name="블로그건수")
        .rename(columns={"날짜": "Date"})
    )
    blog_merged = pd.merge(base_df, blog_counts, on="Date", how="left")
    blog_merged["블로그건수"] = blog_merged["블로그건수"].fillna(0).astype(int)
    blog_merged["dt"] = pd.to_datetime(blog_merged["Date"])

    has_stock = not df_stock.empty and "Close" in df_stock.columns
    brk_info: dict = {
        "has_recent_breakout": False,
        "latest_breakout_dt": None,
        "latest_breakout_date_str": None,
        "latest_breakout_price": None,
        "breakout_vol_ratio": 0.0,
        "breakout_rs": 0.0,
        "breakout_summary_text": "",
        "curr_vol_ratio_4w": 0.0,
        "curr_rs": 0.0,
        "ref_ma_label": "150일선",
        "bench_label": bench_label,
    }

    top_title = (
        f"주가 차트 ({ticker} · 주가 / 이동평균선 / 주가 단계)"
        if (has_stock and ticker)
        else "주가 차트 (주가 / 이동평균선 / 주가 단계)"
    )

    fig = make_subplots(
        rows=4,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.085,
        row_heights=[0.42, 0.18, 0.18, 0.22],
        subplot_titles=(
            top_title,
            "거래량 (최근 4주 평균 대비 배수)",
            f"Mansfield RS (vs {bench_label}, %)",
            "블로그 검색량",
        ),
    )

    mrs_y_min, mrs_y_max = -15.0, 15.0

    if has_stock:
        stock_cols = [
            c
            for c in ["Date", "Close", "Volume", "MA50", "MA150", "MA200"]
            if c in df_stock.columns
        ]
        stock_win = df_stock[stock_cols].copy()
        stock_win = (
            stock_win[
                (stock_win["Date"] >= price_start_dt.strftime("%Y-%m-%d"))
                & (stock_win["Date"] <= price_end_dt.strftime("%Y-%m-%d"))
            ]
            .sort_values("Date")
            .reset_index(drop=True)
        )

        if not stock_win.empty:
            s_dt_idx = pd.to_datetime(stock_win["Date"])
            s_close = pd.Series(
                stock_win["Close"].to_numpy(dtype=float), index=s_dt_idx
            )
            s_vol = (
                pd.Series(stock_win["Volume"].to_numpy(dtype=float), index=s_dt_idx)
                if "Volume" in stock_win.columns
                else pd.Series(0.0, index=s_dt_idx)
            )
            s_vol_ratio_4w = _compute_vol_ratio_4w(s_vol)

            full_dt_idx = pd.to_datetime(df_stock["Date"])
            full_close_s = pd.Series(
                df_stock["Close"].to_numpy(dtype=float), index=full_dt_idx
            )
            full_mrs_s = _compute_mansfield_rs(full_close_s, bench_series)
            s_mrs = full_mrs_s.reindex(s_dt_idx).ffill().bfill().fillna(0.0)

            if "MA150" in stock_win.columns and stock_win["MA150"].notna().any():
                s_stage_ma = pd.Series(
                    stock_win["MA150"].to_numpy(dtype=float), index=s_dt_idx
                )
            elif "MA50" in stock_win.columns and stock_win["MA50"].notna().any():
                s_stage_ma = pd.Series(
                    stock_win["MA50"].to_numpy(dtype=float), index=s_dt_idx
                )
            else:
                s_stage_ma = s_close.rolling(window=20, min_periods=5).mean()

            stages = _classify_stage_sequence(s_close, s_stage_ma, slope_lookback=20)
            stage_series = pd.Series(stages, index=s_dt_idx, dtype=str)
            stage_blocks = _build_stage_blocks(s_dt_idx, stages)

            for blk in stage_blocks:
                st_lbl = blk["stage"]
                style = STAGE_VISUAL_STYLE.get(
                    st_lbl, STAGE_VISUAL_STYLE["데이터 부족"]
                )
                x0 = blk["start_date"]
                x1 = blk["end_date"]
                span_bars = blk["end_idx"] - blk["start_idx"] + 1
                fig.add_vrect(
                    x0=x0,
                    x1=x1,
                    fillcolor=style["fill"],
                    line_width=0,
                    layer="below",
                    row=1,
                    col=1,
                )
                if span_bars >= 20:
                    mid_dt = x0 + (x1 - x0) / 2
                    fig.add_annotation(
                        x=mid_dt,
                        y=1.0,
                        yref="y domain",
                        text=style["short"],
                        showarrow=False,
                        yshift=5,
                        font=dict(size=9, color=style["line"]),
                    )

            seen_stages: set[str] = set()
            for blk in stage_blocks:
                s_i = blk["start_idx"]
                e_i = min(len(s_close) - 1, blk["end_idx"] + 1)
                seg_slice = s_close.iloc[s_i : e_i + 1]
                if seg_slice.empty:
                    continue
                st_lbl = blk["stage"]
                style = STAGE_VISUAL_STYLE.get(
                    st_lbl, STAGE_VISUAL_STYLE["데이터 부족"]
                )
                show_leg = st_lbl not in seen_stages
                seen_stages.add(st_lbl)
                seg_stages = stage_series.iloc[s_i : e_i + 1].tolist()
                fig.add_trace(
                    go.Scatter(
                        x=seg_slice.index,
                        y=seg_slice.values,
                        mode="lines",
                        name=st_lbl,
                        legendgroup=st_lbl,
                        showlegend=show_leg,
                        line=dict(color=style["line"], width=2.2),
                        customdata=seg_stages,
                        hovertemplate=(
                            "날짜: %{x|%Y-%m-%d}<br>"
                            "주가: %{y:,.0f}원<br>"
                            "단계: %{customdata}<extra></extra>"
                        ),
                    ),
                    row=1,
                    col=1,
                )

            for col_name, line_lbl, line_col, dash_pat in [
                ("MA150", "150일선", "#f97316", "dash"),
                ("MA50", "50일선", "#38bdf8", "dot"),
                ("MA200", "200일선", "#a855f7", "dashdot"),
            ]:
                if col_name in stock_win.columns and stock_win[col_name].notna().any():
                    s_m = pd.Series(
                        stock_win[col_name].to_numpy(dtype=float), index=s_dt_idx
                    )
                    fig.add_trace(
                        go.Scatter(
                            x=s_m.index,
                            y=s_m.values,
                            mode="lines",
                            name=line_lbl,
                            line=dict(color=line_col, width=1.6, dash=dash_pat),
                            hovertemplate=f"날짜: %{{x|%Y-%m-%d}}<br>{line_lbl}: %{{y:,.0f}}원<extra></extra>",
                        ),
                        row=1,
                        col=1,
                    )

            for ma_col, ma_lbl in [
                ("MA150", "150일선"),
                ("MA50", "50일선"),
                ("MA200", "200일선"),
            ]:
                if ma_col in stock_win.columns and stock_win[ma_col].notna().any():
                    s_cand_ma = pd.Series(
                        stock_win[ma_col].to_numpy(dtype=float), index=s_dt_idx
                    )
                    found = _find_most_recent_breakout(
                        s_close, s_cand_ma, s_vol_ratio_4w, s_mrs, vol_mult=2.0
                    )
                    if found["has_recent_breakout"]:
                        brk_info = {
                            **found,
                            "ref_ma_label": ma_lbl,
                            "bench_label": bench_label,
                        }
                        break
                    brk_info["curr_vol_ratio_4w"] = found["curr_vol_ratio_4w"]
                    brk_info["curr_rs"] = found["curr_rs"]
                    brk_info["ref_ma_label"] = ma_lbl

            if (
                brk_info["has_recent_breakout"]
                and brk_info["latest_breakout_dt"] is not None
            ):
                brk_dt_val = pd.Timestamp(
                    brk_info["latest_breakout_dt"]
                ).to_pydatetime()
                brk_px_val = float(brk_info["latest_breakout_price"])
                brk_d_str = str(brk_info["latest_breakout_date_str"])
                brk_mult_val = float(brk_info["breakout_vol_ratio"])
                brk_rs_val = float(brk_info["breakout_rs"])
                brk_badge_text = (
                    f"최근돌파: {brk_d_str}, {brk_mult_val:.2f}배, RS {brk_rs_val:+.2f}%"
                )

                fig.add_trace(
                    go.Scatter(
                        x=[brk_dt_val],
                        y=[brk_px_val],
                        mode="markers",
                        name=brk_badge_text,
                        marker=dict(
                            symbol="triangle-up",
                            size=13,
                            color="#facc15",
                            line=dict(color="#0f172a", width=1.3),
                        ),
                        hovertemplate=(
                            f"{brk_badge_text}<br>"
                            "돌파 주가: %{y:,.0f}원"
                            "<extra></extra>"
                        ),
                    ),
                    row=1,
                    col=1,
                )
                for xref_name, yref_name in [
                    ("x", "y domain"),
                    ("x2", "y2 domain"),
                    ("x3", "y3 domain"),
                    ("x4", "y4 domain"),
                ]:
                    fig.add_shape(
                        type="line",
                        x0=brk_dt_val,
                        x1=brk_dt_val,
                        y0=0,
                        y1=1,
                        xref=xref_name,
                        yref=yref_name,
                        line=dict(color="#facc15", width=1.2, dash="dot"),
                        opacity=0.82,
                        layer="above",
                    )
                fig.add_annotation(
                    x=0.015,
                    y=0.94,
                    xref="x domain",
                    yref="y domain",
                    text=f"<b>{brk_badge_text}</b>",
                    showarrow=False,
                    xanchor="left",
                    yanchor="top",
                    bgcolor="#f59e0b",
                    bordercolor="#fef08a",
                    borderwidth=1,
                    borderpad=3,
                    font=dict(size=10, color="#0f172a"),
                )

            close_arr = s_close.to_numpy(dtype=float)
            prev_close_arr = np.roll(close_arr, 1)
            prev_close_arr[0] = close_arr[0] if len(close_arr) > 0 else 0.0
            vol_colors = [
                "#22c55e" if c >= p else "#ef4444"
                for c, p in zip(close_arr, prev_close_arr)
            ]
            vol_ratio_arr = s_vol_ratio_4w.to_numpy(dtype=float)

            fig.add_trace(
                go.Bar(
                    x=s_vol.index,
                    y=s_vol.to_numpy(dtype=float),
                    name="거래량 (4주평균비)",
                    marker=dict(color=vol_colors, opacity=0.75),
                    customdata=vol_ratio_arr,
                    hovertemplate=(
                        "날짜: %{x|%Y-%m-%d}<br>"
                        "거래량: %{y:,.0f}주<br>"
                        "최근 4주 평균 대비: %{customdata:.2f}배<extra></extra>"
                    ),
                ),
                row=2,
                col=1,
            )

            mrs_arr = s_mrs.to_numpy(dtype=float)
            mrs_finite = mrs_arr[np.isfinite(mrs_arr)]
            if mrs_finite.size > 0:
                abs_b = max(
                    abs(float(np.min(mrs_finite))),
                    abs(float(np.max(mrs_finite))),
                    5.0,
                )
                mrs_y_min = -abs_b * 1.15
                mrs_y_max = abs_b * 1.15
                fig.add_hrect(
                    y0=0.0,
                    y1=mrs_y_max,
                    fillcolor="rgba(16, 185, 129, 0.08)",
                    line_width=0,
                    row=3,
                    col=1,
                )
                fig.add_hrect(
                    y0=mrs_y_min,
                    y1=0.0,
                    fillcolor="rgba(239, 68, 68, 0.08)",
                    line_width=0,
                    row=3,
                    col=1,
                )
                fig.add_hline(
                    y=0.0,
                    line=dict(color="#38bdf8", width=1.1, dash="solid"),
                    row=3,
                    col=1,
                )

            fig.add_trace(
                go.Scatter(
                    x=s_mrs.index,
                    y=mrs_arr,
                    mode="lines",
                    name=f"Mansfield RS ({bench_label})",
                    line=dict(color="#eab308", width=2.0),
                    hovertemplate=(
                        "날짜: %{x|%Y-%m-%d}<br>"
                        f"Mansfield RS ({bench_label}): " + "%{y:+.2f}%<extra></extra>"
                    ),
                ),
                row=3,
                col=1,
            )

    fig.add_trace(
        go.Bar(
            x=blog_merged["dt"],
            y=blog_merged["블로그건수"],
            name="블로그 검색량 (건)",
            marker=dict(color="#22c55e"),
            hovertemplate="날짜: %{x|%Y-%m-%d}<br>블로그 검색량: %{y}건<extra></extra>",
        ),
        row=4,
        col=1,
    )

    for ann in fig.layout.annotations:
        if ann.text and ann.text.startswith(
            ("주가 차트", "거래량", "Mansfield RS", "블로그 검색량")
        ):
            ann.font.size = 11
            ann.font.color = "#e2e8f0"

    fig.update_layout(
        title=dict(
            text=f"<b>📈 {keyword} — 주가 · 거래량(4주비) · Mansfield RS · 블로그 검색량</b>",
            font=dict(size=14.5, color="#f8fafc"),
            x=0.01,
            y=0.988,
        ),
        template="plotly_dark",
        paper_bgcolor="#0b1120",
        plot_bgcolor="#0f172a",
        height=880,
        margin=dict(l=60, r=20, t=125, b=55),
        hovermode="x unified",
        legend=dict(
            orientation="h",
            yanchor="bottom",
            y=1.055,
            xanchor="left",
            x=0.0,
            font=dict(size=9.5),
            bgcolor="rgba(15, 23, 42, 0.75)",
        ),
    )

    for r_idx in (1, 2, 3):
        fig.update_xaxes(
            type="date",
            range=[price_start_dt, price_end_dt],
            showgrid=True,
            gridcolor="rgba(148, 163, 184, 0.12)",
            tickfont=dict(size=9.5),
            row=r_idx,
            col=1,
        )

    fig.update_xaxes(
        type="date",
        range=[price_start_dt, price_end_dt],
        title=dict(text="날짜 (YYYY-MM-DD)", font=dict(size=10.5)),
        tickformat="%Y-%m-%d",
        tickangle=-25,
        showgrid=True,
        gridcolor="rgba(148, 163, 184, 0.12)",
        tickfont=dict(size=9.5),
        row=4,
        col=1,
    )

    fig.update_yaxes(
        title=dict(text="주가 (원)", font=dict(size=10.5)),
        tickformat=",",
        tickfont=dict(size=9.5),
        showgrid=True,
        gridcolor="rgba(148, 163, 184, 0.14)",
        row=1,
        col=1,
    )
    fig.update_yaxes(
        title=dict(text="거래량 (주)", font=dict(size=10.5)),
        tickformat=",",
        tickfont=dict(size=9),
        showgrid=True,
        gridcolor="rgba(148, 163, 184, 0.14)",
        row=2,
        col=1,
    )
    fig.update_yaxes(
        title=dict(text="RS (%)", font=dict(size=10.5, color="#facc15")),
        ticksuffix="%",
        tickformat=".1f",
        autorange=False,
        range=[mrs_y_min, mrs_y_max],
        tickfont=dict(size=9, color="#facc15"),
        showgrid=True,
        gridcolor="rgba(148, 163, 184, 0.14)",
        row=3,
        col=1,
    )

    max_cnt = max(int(blog_merged["블로그건수"].max()), 1)
    fig.update_yaxes(
        title=dict(text="검색량 (건)", font=dict(size=10.5)),
        tickfont=dict(size=9.5),
        range=[0, max_cnt * 1.25],
        dtick=max(1, max_cnt // 4),
        showgrid=True,
        gridcolor="rgba(148, 163, 184, 0.14)",
        row=4,
        col=1,
    )

    return fig, brk_info

def render() -> None:
    now = datetime.now(KST)
    run_date_str = now.strftime("%Y-%m-%d")
    run_timestamp = now.strftime("%Y-%m-%d %H:%M:%S (KST)")

    col_t, col_r = st.columns([8, 2])
    with col_t:
        st.markdown(f"## 📊 {MENU_NAME}")
        st.caption("전업종 비트맵 (임계값 색상 기준 제거) · 클릭 시 상세")
    with col_r:
        if st.button("🔄 새로고침", key="refresh_market_analysis_industry"):
            st.cache_data.clear()
            st.rerun()

    mapping_df, mapping_src = _load_local_mapping()

    c1, c2, c3, c4, c5, c6 = st.columns([2.3, 1.0, 1.5, 1.6, 1.5, 1.3])
    with c1:
        st.caption(f"📁 매핑 데이터 소스: **{mapping_src}** ({len(mapping_df):,}건)")
    with c2:
        months = st.number_input("상세 기간(월)", min_value=1, max_value=36, value=3, step=1, key="industry_months")
    with c3:
        benchmark = st.selectbox("상세 비교 지수", ["코스피 (^KS11)", "코스닥 (^KQ11)"], index=0, key="industry_benchmark")
    with c4:
        bitmap_mode = st.selectbox(
            "당일 비트맵 기준",
            ["네이버 공식 업종 등락률(권장)", "가상 ETF 동일가중"],
            index=0,
            key="industry_bitmap_mode",
        )
    with c5:
        sector_scope = st.selectbox(
            "표시 업종 범위",
            ["76개 기준업종 전체", "전업종(공식+매핑)", "매핑업종만"],
            index=0,
            key="industry_sector_scope",
        )
    with c6:
        weighting = st.selectbox("ETF 가중방식", ["동일가중(Equal)", "거래대금/가격가중(근사)"], index=0, key="industry_weighting")

    end_dt = now.date()
    start_dt = end_dt - timedelta(days=int(months) * 31 + 15)
    start_str = start_dt.strftime("%Y-%m-%d")
    end_str = (end_dt + timedelta(days=1)).strftime("%Y-%m-%d")

    codes_markets = tuple(
        sorted(set(zip(mapping_df["종목코드"].tolist(), mapping_df["시장구분"].tolist())))
    )

    with st.spinner(f"{run_date_str} 기준 코스피·코스닥 및 업종 공식 등락률 조회 중..."):
        official_sectors = _fetch_naver_official_sectors()
        ks_series, ks_last, ks_daily_ret, ks_period_ret = _fetch_index_series("코스피 (^KS11)", start_str, end_str)
        kq_series, kq_last, kq_daily_ret, kq_period_ret = _fetch_index_series("코스닥 (^KQ11)", start_str, end_str)

        if kq_daily_ret > ks_daily_ret:
            ref_idx_name = "코스닥 (^KQ11)"
            ref_idx_daily_ret = kq_daily_ret
            ref_idx_last = kq_last
        else:
            ref_idx_name = "코스피 (^KS11)"
            ref_idx_daily_ret = ks_daily_ret
            ref_idx_last = ks_last

        if "코스닥" in benchmark:
            idx_series, idx_last, idx_daily_ret, idx_period_ret = kq_series, kq_last, kq_daily_ret, kq_period_ret
            bench_label = "코스닥 (KOSDAQ)"
        else:
            idx_series, idx_last, idx_daily_ret, idx_period_ret = ks_series, ks_last, ks_daily_ret, ks_period_ret
            bench_label = "코스피 (KOSPI)"

        close_df = _fetch_stock_closes(codes_markets, start_str, end_str)
        eff_bitmap_mode = "가상 ETF 동일가중" if sector_scope == "매핑업종만" else bitmap_mode
        df_etf_cum, df_summary = _build_synthetic_industry_etfs(
            mapping_df,
            close_df,
            idx_series,
            ref_idx_daily_ret=ref_idx_daily_ret,
            official_sectors=official_sectors,
            bitmap_mode=eff_bitmap_mode,
            weighting=weighting,
        )

    if "bitmap_color_by_benchmark" not in st.session_state:
        st.session_state["bitmap_color_by_benchmark"] = False

    use_bench_color = bool(st.session_state.get("bitmap_color_by_benchmark", False))

    if use_bench_color:
        up_cnt = int((df_summary["기준지수대비(%)"] >= 0.5).sum()) if not df_summary.empty else 0
        flat_cnt = int(((df_summary["기준지수대비(%)"] > -0.5) & (df_summary["기준지수대비(%)"] < 0.5)).sum()) if not df_summary.empty else 0
        down_cnt = int((df_summary["기준지수대비(%)"] <= -0.5).sum()) if not df_summary.empty else 0
        legend_html = (
            "<span>색상 기준 (기준지수 대비):</span>"
            f"<span style=\"color: #ef4444; font-weight: bold;\">강세 (&ge; +0.5%p): {up_cnt}개</span>"
            f"<span style=\"color: #94a3b8; font-weight: bold;\">중립 (-0.5 ~ +0.5%p): {flat_cnt}개</span>"
            f"<span style=\"color: #10b981; font-weight: bold;\">약세 (&le; -0.5%p): {down_cnt}개</span>"
        )
    else:
        up_cnt = int((df_summary["당일등락률(%)"] > 0).sum()) if not df_summary.empty else 0
        flat_cnt = int((df_summary["당일등락률(%)"] == 0).sum()) if not df_summary.empty else 0
        down_cnt = int((df_summary["당일등락률(%)"] < 0).sum()) if not df_summary.empty else 0
        legend_html = (
            "<span>색상 기준 (업종 당일등락률):</span>"
            f"<span style=\"color: #ef4444; font-weight: bold;\">상승 (&gt; 0%): {up_cnt}개</span>"
            f"<span style=\"color: #94a3b8; font-weight: bold;\">보합 (0.00%): {flat_cnt}개</span>"
            f"<span style=\"color: #10b981; font-weight: bold;\">하락 (&lt; 0%): {down_cnt}개</span>"
        )

    st.markdown(
        f"""
        <div style="background-color: #0f172a; padding: 16px 24px 10px 24px; border-radius: 12px 12px 0 0; margin-bottom: 0; border: 1px solid #334155; border-bottom: none;">
            <div style="display: flex; justify-content: space-between; align-items: center;">
                <div style="display: flex; gap: 28px;">
                    <div><span style="color: #94a3b8; font-size: 16px;">📈 기준 지수 ({ref_idx_name})</span><br>
                    <span style="color: #f8fafc; font-size: 22px;"><b>{ref_idx_last:,.2f} ({ref_idx_daily_ret:+.2f}%)</b></span></div>
                    <div style="border-left: 1px solid #334155; padding-left: 24px;"><span style="color: #94a3b8; font-size: 16px;">📊 KOSPI / KOSDAQ</span><br>
                    <span style="color: #e2e8f0; font-size: 15px;"><b>KS {ks_daily_ret:+.2f}% · KQ {kq_daily_ret:+.2f}%</b> (공식매칭 {len(official_sectors)}업종)</span></div>
                </div>
                <div style="text-align: right; color: #94a3b8; font-size: 14px;">
                    기준일: <b style="color: #38bdf8;">{run_date_str}</b><br>
                    시각: <b style="color: #f8fafc;">{run_timestamp}</b>
                </div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    bar_l, bar_r = st.columns([8.3, 1.7])
    with bar_l:
        st.markdown(
            f"""
            <div style="background-color: #0f172a; padding: 10px 24px 14px 24px; border-radius: 0 0 0 12px; margin-bottom: 18px; border: 1px solid #334155; border-top: 1px solid #334155; border-right: none; display: flex; gap: 20px; align-items: center; font-size: 15px; color: #e2e8f0; height: 54px;">
                {legend_html}
            </div>
            """,
            unsafe_allow_html=True,
        )
    with bar_r:
        st.markdown(
            """
            <div style="background-color: #0f172a; padding: 8px 14px 10px 10px; border-radius: 0 0 12px 0; margin-bottom: 18px; border: 1px solid #334155; border-top: 1px solid #334155; border-left: none; display: flex; align-items: center; justify-content: flex-end; height: 54px;">
            </div>
            """,
            unsafe_allow_html=True,
        )
        st.markdown(
            """
            <style>
            div[data-testid="stCheckbox"] {
                margin-top: -62px;
                margin-bottom: 18px;
                padding-right: 14px;
                display: flex;
                justify-content: flex-end;
            }
            </style>
            """,
            unsafe_allow_html=True,
        )
        use_bench_color = st.checkbox(
            "기준대비",
            value=use_bench_color,
            key="bitmap_color_by_benchmark",
            help="체크 시 기준지수대비 색상 기준(강세 ≥ +0.5%p, 약세 ≤ -0.5%p) 적용. 해제 시 업종 당일등락률(+빨강 / -초록 / 0.00%회색) 적용.",
        )

    if df_summary.empty:
        st.warning("표시할 업종 데이터가 없습니다.")
        return

    df_tree = df_summary.copy()
    df_tree["Size"] = np.clip(df_tree["기준지수대비(%)"].abs(), 0.0, 200.0) * 0.15 + 10.0

    def _row_to_hex(row) -> str:
        if use_bench_color:
            rel_ret = float(row["기준지수대비(%)"])
            if rel_ret >= 0.5:
                return "#ef4444"
            if rel_ret <= -0.5:
                return "#10b981"
            return "#64748b"
        day_ret = float(row["당일등락률(%)"])
        if day_ret > 0.0:
            return "#ef4444"
        if day_ret < 0.0:
            return "#10b981"
        return "#64748b"

    labels_list = df_tree["업종명(F열)"].tolist()
    parents_list = [""] * len(labels_list)
    values_list = df_tree["Size"].tolist()
    tile_colors = [_row_to_hex(row) for _, row in df_tree.iterrows()]
    custom_data_list = df_tree[
        ["당일등락률(%)", "기준지수대비(%)", "기간수익률(%)", "당일기준", "종목현황", "주요구성종목"]
    ].values.tolist()

    import plotly.graph_objects as go
    fig = go.Figure(
        go.Treemap(
            ids=labels_list,
            labels=labels_list,
            parents=parents_list,
            values=values_list,
            branchvalues="total",
            customdata=custom_data_list,
            marker=dict(colors=tile_colors, line=dict(width=1.5, color="#0f172a")),
            texttemplate="<b>%{label}</b><br>당일 %{customdata[0]:+.2f}%<br>기준대비 %{customdata[1]:+.2f}%p",
            textfont=dict(size=14, color="#f8fafc", family="Malgun Gothic, Apple SD Gothic Neo, sans-serif"),
            hovertemplate=(
                "<b>업종:</b> %{label} (%{customdata[3]})<br>"
                "<b>당일 등락률:</b> %{customdata[0]:+.2f}%<br>"
                "<b>기준지수 대비:</b> %{customdata[1]:+.2f}%p<br>"
                "<b>종목현황:</b> %{customdata[4]}<br>"
                f"<b>{months}개월 누적:</b> %{{customdata[2]:+.2f}}%<br>"
                "<b>주요종목:</b> %{customdata[5]}<extra></extra>"
            ),
            tiling=dict(packing="squarify"),
        )
    )
    fig.update_layout(
        title=dict(
            text=f"<b>시장분석(업종별) - 전업종 비트맵 ({run_date_str})</b>",
            font=dict(size=22, color="#f8fafc"),
            x=0.02,
        ),
        paper_bgcolor="#0f172a",
        plot_bgcolor="#0f172a",
        height=max(760, min(1200, 480 + len(df_summary) * 6)),
        margin=dict(l=16, r=16, t=56, b=16),
        uirevision="static_bitmap",
        clickmode="event",
    )

    # 클릭 시 차트가 확대되지 않도록 고정 키 + config 설정 (선택 업종은 하단 상세/주가내역과 동기화)
    treemap_config = {
        "displayModeBar": False,
        "doubleClick": False,
        "scrollZoom": False,
    }
    sector_list = df_summary["업종명(F열)"].tolist()
    if "selected_industry_sector" not in st.session_state or st.session_state["selected_industry_sector"] not in sector_list:
        st.session_state["selected_industry_sector"] = sector_list[0]

    # Plotly treemap 클릭 시 내부 drilldown(확대)을 막기 위해 매 렌더마다 동일 루트 뷰를 유지하되
    # 고정 key로 selection 이벤트를 안정적으로 수신
    fig.update_layout(uirevision="keep_full_bitmap")
    try:
        event = st.plotly_chart(
            fig,
            use_container_width=True,
            key="industry_bitmap_treemap",
            config=treemap_config,
            on_select="rerun",
            selection_mode=("points",),
        )
    except TypeError:
        event = None
        st.plotly_chart(fig, use_container_width=True, key="industry_bitmap_treemap", config=treemap_config)

    # 이벤트에서 실제 선택된 포인트 목록 추출
    pts = None
    if isinstance(event, dict):
        pts = event.get("selection", {}).get("points")
    elif event is not None:
        sel = getattr(event, "selection", None)
        pts = getattr(sel, "points", None) if sel is not None else None

    pts_sig = json.dumps(pts, ensure_ascii=False, sort_keys=True, default=str) if pts else ""
    prev_pts_sig = st.session_state.get("_last_bitmap_pts_sig", "")

    clicked_sector = st.session_state["selected_industry_sector"]
    if pts and pts_sig != prev_pts_sig:
        candidate = _extract_clicked_sector(event, clicked_sector)
        if candidate in sector_list:
            clicked_sector = candidate
            st.session_state["selected_industry_sector"] = clicked_sector
            st.session_state["industry_detail_selector"] = clicked_sector
        st.session_state["_last_bitmap_pts_sig"] = pts_sig

    st.markdown("---")
    col_sel_l, col_sel_r = st.columns([5, 5])
    with col_sel_l:
        st.markdown(f"### 🔍 선택 업종 `{clicked_sector}` — {months}개월 상세 자료")
    with col_sel_r:
        if "industry_detail_selector" not in st.session_state or st.session_state["industry_detail_selector"] not in sector_list:
            st.session_state["industry_detail_selector"] = clicked_sector
        picked_sector = st.selectbox(
            "업종 직접 선택(비트맵 클릭과 동기화)",
            options=sector_list,
            key="industry_detail_selector",
        )
        if picked_sector != clicked_sector:
            clicked_sector = picked_sector
            st.session_state["selected_industry_sector"] = clicked_sector

    cutoff_dt = pd.Timestamp(end_dt) - pd.DateOffset(months=int(months))
    detail_col_a, detail_col_b = st.columns([7, 3])
    detail_export_df = pd.DataFrame()
    with detail_col_a:
        if not df_etf_cum.empty and clicked_sector in df_etf_cum.columns:
            sec_cum = df_etf_cum[clicked_sector].dropna()
            sec_cum = sec_cum[sec_cum.index >= cutoff_dt]
            if not sec_cum.empty:
                sec_rebased = ((1.0 + sec_cum / 100.0) / (1.0 + float(sec_cum.iloc[0]) / 100.0) - 1.0) * 100.0
                sec_idx_lvl = (1.0 + sec_rebased / 100.0) * 100.0
                chart_df = pd.DataFrame({
                    "날짜": sec_cum.index,
                    f"{clicked_sector} (기본축, %)": sec_rebased.values,
                    f"{clicked_sector}_지수화": sec_idx_lvl.values,
                })
                idx_rebased = pd.Series(np.nan, index=sec_cum.index, dtype=float)
                idx_lvl = pd.Series(np.nan, index=sec_cum.index, dtype=float)
                if not idx_series.empty:
                    idx_sub = idx_series[idx_series.index >= sec_cum.index[0]].reindex(sec_cum.index).ffill()
                    if not idx_sub.empty and float(idx_sub.iloc[0]) > 0:
                        idx_rebased = ((idx_sub / float(idx_sub.iloc[0])) - 1.0) * 100.0
                        idx_lvl = (idx_sub / float(idx_sub.iloc[0])) * 100.0
                diff_pctp = sec_rebased - idx_rebased

                # 맨스필드 RS (Mansfield Relative Strength): (RS / SMA_52w(RS) - 1) * 100 (데이터 길이 짧을 경우 가용 기간 이동평균 사용)
                rs_ratio = (sec_idx_lvl / idx_lvl.replace(0, np.nan)).replace([np.inf, -np.inf], np.nan)
                win_rs = min(252, max(10, len(rs_ratio) // 2)) if len(rs_ratio) >= 10 else max(1, len(rs_ratio))
                rs_sma = rs_ratio.rolling(window=win_rs, min_periods=max(1, min(20, win_rs))).mean()
                mansfield_rs = ((rs_ratio / rs_sma.replace(0, np.nan)) - 1.0) * 100.0

                chart_df[f"{bench_label} (보조축, %)"] = idx_rebased.values
                chart_df[f"{bench_label}_지수화"] = idx_lvl.values
                chart_df["차이(업종-지수 %p)"] = diff_pctp.values
                chart_df["맨스필드_RS"] = mansfield_rs.values
                detail_export_df = chart_df.copy()

                from plotly.subplots import make_subplots
                import plotly.graph_objects as go

                fig_detail = make_subplots(
                    rows=2,
                    cols=1,
                    shared_xaxes=True,
                    vertical_spacing=0.11,
                    row_heights=[0.68, 0.32],
                    specs=[[{"secondary_y": True}], [{"secondary_y": False}]],
                    subplot_titles=(
                        f"{clicked_sector}(기본축) vs {bench_label}(보조축) & 차이 Range Area",
                        "맨스필드 RS (Mansfield Relative Strength)",
                    ),
                )

                # Range Area Chart: 업종과 지수 사이의 차이(상단/하단 포락선 채우기)
                upper_env = np.maximum(sec_rebased.values, idx_rebased.values)
                lower_env = np.minimum(sec_rebased.values, idx_rebased.values)
                x_vals = sec_cum.index
                fig_detail.add_trace(
                    go.Scatter(
                        x=x_vals,
                        y=upper_env,
                        mode="lines",
                        line=dict(width=0),
                        showlegend=False,
                        hoverinfo="skip",
                    ),
                    row=1, col=1, secondary_y=False,
                )
                fig_detail.add_trace(
                    go.Scatter(
                        x=x_vals,
                        y=lower_env,
                        mode="lines",
                        line=dict(width=0),
                        fill="tonexty",
                        fillcolor="rgba(56, 189, 248, 0.22)",
                        name="차이 Range Area (업종-지수)",
                        customdata=diff_pctp.values,
                        hovertemplate="<b>차이(Range)</b>: %{customdata:+.2f}%p<extra></extra>",
                    ),
                    row=1, col=1, secondary_y=False,
                )

                # 기본축: 업종 누적수익률
                fig_detail.add_trace(
                    go.Scatter(
                        x=x_vals,
                        y=sec_rebased.values,
                        mode="lines",
                        name=f"{clicked_sector} (기본축)",
                        line=dict(color="#38bdf8", width=2.4),
                        hovertemplate="%{y:+.2f}%<extra></extra>",
                    ),
                    row=1, col=1, secondary_y=False,
                )

                # 보조축: 비교 지수 누적수익률
                fig_detail.add_trace(
                    go.Scatter(
                        x=x_vals,
                        y=idx_rebased.values,
                        mode="lines",
                        name=f"{bench_label} (보조축)",
                        line=dict(color="#f87171", width=2.0, dash="dash"),
                        hovertemplate="%{y:+.2f}%<extra></extra>",
                    ),
                    row=1, col=1, secondary_y=True,
                )

                # 하단 서브플롯: 맨스필드 RS (선 그래프)
                fig_detail.add_trace(
                    go.Scatter(
                        x=x_vals,
                        y=mansfield_rs.values,
                        mode="lines",
                        name="맨스필드 RS",
                        line=dict(color="#f59e0b", width=2.2),
                        hovertemplate="<b>맨스필드 RS</b>: %{y:+.2f}<extra></extra>",
                    ),
                    row=2, col=1,
                )
                fig_detail.add_hline(y=0.0, line_width=1, line_dash="dot", line_color="#94a3b8", row=2, col=1)

                fig_detail.update_layout(
                    paper_bgcolor="#0f172a",
                    plot_bgcolor="#0f172a",
                    font=dict(color="#e2e8f0", size=12),
                    height=520,
                    margin=dict(l=12, r=12, t=42, b=12),
                    legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
                    hovermode="x unified",
                )
                fig_detail.update_yaxes(title_text="업종 (%)", row=1, col=1, secondary_y=False, gridcolor="#1e293b")
                fig_detail.update_yaxes(title_text="지수 (%)", row=1, col=1, secondary_y=True, showgrid=False)
                fig_detail.update_yaxes(title_text="Mansfield RS", row=2, col=1, gridcolor="#1e293b")

                st.plotly_chart(fig_detail, use_container_width=True, key=f"detail_range_rs_{clicked_sector}")

                dl_d1, dl_d2 = st.columns(2)
                with dl_d1:
                    detail_csv = detail_export_df.to_csv(index=False).encode("utf-8-sig")
                    st.download_button(
                        label=f"📥 {clicked_sector}_상세_RS_차트.csv 다운로드",
                        data=detail_csv,
                        file_name=f"{clicked_sector}_상세_RS_{run_date_str.replace('-', '')}.csv",
                        mime="text/csv",
                        key=f"dl_detail_rs_csv_{clicked_sector}",
                    )
                with dl_d2:
                    buf_d = BytesIO()
                    with pd.ExcelWriter(buf_d, engine="openpyxl") as writer:
                        detail_export_df.to_excel(writer, sheet_name="상세_RS_데이터", index=False)
                    st.download_button(
                        label=f"📊 {clicked_sector}_상세_RS_차트.xlsx 다운로드",
                        data=buf_d.getvalue(),
                        file_name=f"{clicked_sector}_상세_RS_{run_date_str.replace('-', '')}.xlsx",
                        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        key=f"dl_detail_rs_xlsx_{clicked_sector}",
                    )
            else:
                st.info(f"`{clicked_sector}`의 {months}개월 시계열 데이터가 없습니다.")
        else:
            st.info("가상 ETF 누적수익률 시계열을 불러올 수 없습니다.")

    with detail_col_b:
        grp_stocks = mapping_df[mapping_df["네이버증권_업종별"] == clicked_sector].copy()
        sec_meta = df_summary[df_summary["업종명(F열)"] == clicked_sector].iloc[0]
        st.metric("당일 등락률", f"{sec_meta['당일등락률(%)']:+.2f}%", f"기준지수대비 {sec_meta['기준지수대비(%)']:+.2f}%p")
        st.metric(f"{months}개월 누적수익률", f"{sec_meta['기간수익률(%)']:+.2f}%", f"지수대비 {sec_meta['기간_지수대비(%)']:+.2f}%p")
        st.metric("구성 종목 수", f"{int(sec_meta['구성종목수'])}개 (매칭 {int(sec_meta['시세매칭수'])}개)")

    grp_no = str(official_sectors.get(clicked_sector, {}).get("no") or "").strip()
    df_stocks = _fetch_sector_stocks_naver(clicked_sector, group_no=grp_no)
    if not df_stocks.empty:
        df_stocks = _enrich_stocks_with_yf(df_stocks, mapping_df)
    if df_stocks.empty and not grp_stocks.empty:
        df_stocks = pd.DataFrame({
            "순위": range(1, len(grp_stocks) + 1),
            "종목코드": grp_stocks["종목코드"].values,
            "종목명": grp_stocks["종목명"].values,
            "현재가": np.nan,
            "전일대비": np.nan,
            "등락률(%)": np.nan,
            "거래량": np.nan,
            "거래대금(억원)": np.nan,
            "시가총액(억원)": np.nan,
        })
        df_stocks = _enrich_stocks_with_yf(df_stocks, mapping_df)

    # 전일대비 등락률 내림차순 정렬 및 순위 재부여
    if not df_stocks.empty:
        df_stocks["등락률(%)"] = pd.to_numeric(df_stocks.get("등락률(%)"), errors="coerce")
        df_stocks = df_stocks.sort_values(
            by=["등락률(%)", "종목명"],
            ascending=[False, True],
            na_position="last",
        ).reset_index(drop=True)
        df_stocks["순위"] = range(1, len(df_stocks) + 1)

    # "소속 기업 주가내역" 옆 통계 요약(상승/보합/하락 기업수 및 비율, 최대 상승률 기업, 최대 하락률 기업, 중위값, 평균값)
    stat_html = ""
    if not df_stocks.empty and df_stocks["등락률(%)"].notna().any():
        valid_s = df_stocks.dropna(subset=["등락률(%)"]).copy()
        tot_cnt = len(valid_s)
        up_s_cnt = int((valid_s["등락률(%)"] > 0).sum())
        flat_s_cnt = int((valid_s["등락률(%)"] == 0).sum())
        down_s_cnt = int((valid_s["등락률(%)"] < 0).sum())
        up_s_pct = (up_s_cnt / tot_cnt * 100.0) if tot_cnt > 0 else 0.0
        flat_s_pct = (flat_s_cnt / tot_cnt * 100.0) if tot_cnt > 0 else 0.0
        down_s_pct = (down_s_cnt / tot_cnt * 100.0) if tot_cnt > 0 else 0.0
        max_row = valid_s.loc[valid_s["등락률(%)"].idxmax()]
        min_row = valid_s.loc[valid_s["등락률(%)"].idxmin()]
        max_txt = f"{html.escape(str(max_row['종목명']))} ({float(max_row['등락률(%)']):+.2f}%)"
        min_txt = f"{html.escape(str(min_row['종목명']))} ({float(min_row['등락률(%)']):+.2f}%)"
        med_val = float(valid_s["등락률(%)"].median())
        avg_val = float(valid_s["등락률(%)"].mean())
        stat_html = (
            "<div style=\"display:flex;flex-wrap:wrap;gap:8px;align-items:center;font-size:13px;\">"
            f"<span style=\"background:#271719;color:#fca5a5;border:1px solid #7f1d1d;padding:4px 10px;border-radius:999px;\">상승: <b>{up_s_cnt}개 ({up_s_pct:.1f}%)</b></span>"
            f"<span style=\"background:#1f2937;color:#d1d5db;border:1px solid #4b5563;padding:4px 10px;border-radius:999px;\">보합: <b>{flat_s_cnt}개 ({flat_s_pct:.1f}%)</b></span>"
            f"<span style=\"background:#0f2922;color:#6ee7b7;border:1px solid #065f46;padding:4px 10px;border-radius:999px;\">하락: <b>{down_s_cnt}개 ({down_s_pct:.1f}%)</b></span>"
            f"<span style=\"background:#271719;color:#fca5a5;border:1px solid #7f1d1d;padding:4px 10px;border-radius:999px;\">▲ 최대상승: <b>{max_txt}</b></span>"
            f"<span style=\"background:#132238;color:#93c5fd;border:1px solid #1e3a8a;padding:4px 10px;border-radius:999px;\">▼ 최대하락: <b>{min_txt}</b></span>"
            f"<span style=\"background:#18181b;color:#e4e4e7;border:1px solid #3f3f46;padding:4px 10px;border-radius:999px;\">중위값: <b>{med_val:+.2f}%</b></span>"
            f"<span style=\"background:#18181b;color:#e4e4e7;border:1px solid #3f3f46;padding:4px 10px;border-radius:999px;\">평균값: <b>{avg_val:+.2f}%</b></span>"
            "</div>"
        )

    # "소속 기업 주가내역" 영역을 좌/우 50:50 이등분
    # 좌측: 기존 주가내역(종목명 클릭 시 우측에 03_SEARCH_NAVER.PY 스타일 차트 표시)
    # 우측: 첨부 이미지(주가·이평선·스테이지·돌파·거래량 4주비·Mansfield RS·블로그 검색량)
    stock_panel_l, stock_panel_r = st.columns([1, 1], gap="medium")

    if "selected_stock_by_sector" not in st.session_state:
        st.session_state["selected_stock_by_sector"] = {}
    sel_map: dict[str, dict[str, str]] = st.session_state["selected_stock_by_sector"]

    selected_stock_info = sel_map.get(clicked_sector)
    if not df_stocks.empty:
        valid_codes_names = [
            (str(r.get("종목명", "")).strip(), _normalize_code(r.get("종목코드", "")))
            for _, r in df_stocks.iterrows()
            if str(r.get("종목명", "")).strip()
        ]
        if valid_codes_names and (
            not selected_stock_info
            or selected_stock_info.get("name") not in {n for n, _ in valid_codes_names}
        ):
            selected_stock_info = {
                "name": valid_codes_names[0][0],
                "code": valid_codes_names[0][1],
            }
            sel_map[clicked_sector] = selected_stock_info

    with stock_panel_l:
        st.markdown(f"### 🏢 `{clicked_sector}` 소속 기업 주가내역")
        if stat_html:
            st.markdown(
                f"<div style=\"display:flex;flex-wrap:wrap;gap:6px;margin-bottom:10px;\">{stat_html}</div>",
                unsafe_allow_html=True,
            )

        if not df_stocks.empty:
            # 종목명 클릭 시 우측 차트 연동용 선택 바
            stock_options = [
                f"{int(r.get('순위', i + 1))}. {str(r.get('종목명', '')).strip()} ({_normalize_code(r.get('종목코드', '')) or '-'})"
                for i, (_, r) in enumerate(df_stocks.head(50).iterrows())
            ]
            stock_meta_list = [
                (
                    str(r.get("종목명", "")).strip(),
                    _normalize_code(r.get("종목코드", "")),
                )
                for _, r in df_stocks.head(50).iterrows()
            ]
            cur_name = (selected_stock_info or {}).get("name", "")
            cur_code = (selected_stock_info or {}).get("code", "")
            default_idx = 0
            for idx_m, (nm_m, cd_m) in enumerate(stock_meta_list):
                if nm_m == cur_name and (not cur_code or cd_m == cur_code):
                    default_idx = idx_m
                    break

            picked_stock_label = st.selectbox(
                "차트 표시 종목 선택 (아래 표의 종목명 버튼 클릭과 동기화)",
                options=stock_options,
                index=default_idx,
                key=f"stock_chart_picker_{clicked_sector}",
            )
            picked_idx = stock_options.index(picked_stock_label) if picked_stock_label in stock_options else 0
            picked_nm, picked_cd = stock_meta_list[picked_idx]
            sel_map[clicked_sector] = {"name": picked_nm, "code": picked_cd}
            selected_stock_info = sel_map[clicked_sector]

            rows_html: list[str] = []
            link_btn_style = (
                "display:inline-block;padding:2px 6px;border-radius:6px;font-size:11px;"
                "font-weight:600;text-decoration:none;border:1px solid #3f3f46;"
                "background:#27272a;color:#e4e4e7;white-space:nowrap;"
            )
            for i_row, (_, r) in enumerate(df_stocks.head(50).iterrows()):
                rank = int(r.get("순위", i_row + 1) or (i_row + 1))
                raw_nm = str(r.get("종목명", "")).strip()
                nm = html.escape(raw_nm)
                cd = _normalize_code(r.get("종목코드", ""))
                price_v = r.get("현재가")
                diff_v = r.get("전일대비")
                rate_v = r.get("등락률(%)")
                vol_v = r.get("거래량")
                price_str = f"{float(price_v):,.0f}" if pd.notna(price_v) else "-"
                if pd.notna(rate_v):
                    rf = float(rate_v)
                    df_str = f"{abs(float(diff_v)):,.0f}" if pd.notna(diff_v) else ""
                    if rf > 0:
                        diff_color = "#f87171"
                        diff_str = f"▲ {df_str} (+{rf:.2f}%)"
                    elif rf < 0:
                        diff_color = "#60a5fa"
                        diff_str = f"▼ {df_str} ({rf:.2f}%)"
                    else:
                        diff_color = "#a1a1aa"
                        diff_str = "0 (0.00%)"
                else:
                    diff_color = "#a1a1aa"
                    diff_str = "-"
                vol_str = f"{float(vol_v):,.0f}" if pd.notna(vol_v) else "-"

                enc_nm = quote(raw_nm, safe="")
                if cd:
                    tv_url = f"https://kr.tradingview.com/chart/juv6fv8r/?symbol=KRX%3A{cd}"
                    fn_url = f"https://wcomp.fnguide.com/?c_id=AA&menu_type=01&cmp_cd={cd}"
                    tv_cell = f'<a href="{tv_url}" target="_blank" rel="noopener noreferrer" style="{link_btn_style}color:#60a5fa;">차트</a>'
                    fn_cell = f'<a href="{fn_url}" target="_blank" rel="noopener noreferrer" style="{link_btn_style}color:#fbbf24;">FnG</a>'
                else:
                    tv_cell = "-"
                    fn_cell = "-"
                google_url = f"https://www.google.com/search?q={enc_nm}&newwindow=1&tbm=nws&source=lnt&tbs=qdr%3Aw"
                news_url = f"https://invest.deepsearch.com/search/{enc_nm}/documents/?rdc=news"
                g_cell = f'<a href="{google_url}" target="_blank" rel="noopener noreferrer" style="{link_btn_style}color:#34d399;">구글</a>'
                n_cell = f'<a href="{news_url}" target="_blank" rel="noopener noreferrer" style="{link_btn_style}color:#c084fc;">뉴스</a>'

                is_sel = (raw_nm == picked_nm and cd == picked_cd)
                row_bg = "background:rgba(56,189,248,0.14);border-left:3px solid #38bdf8;padding-left:6px;" if is_sel else ""
                # 클릭 가능한 종목명 링크(쿼리파라미터 기반 즉시 선택 + 버튼 동기화)
                q_params = f"?sector={quote(clicked_sector)}&stock_name={enc_nm}&stock_code={quote(cd)}"
                nm_link = (
                    f'<a href="{q_params}" target="_self" '
                    f'style="color:{"#7dd3fc" if is_sel else "#f4f4f5"};text-decoration:none;font-weight:700;">{nm}</a>'
                )

                rows_html.append(
                    f"<div style=\"display:grid;grid-template-columns:32px 1.45fr 0.85fr 1.25fr 0.85fr 0.56fr 0.58fr 0.56fr 0.56fr;align-items:center;padding:8px 0;border-bottom:1px solid #27272a;font-size:13.5px;color:#f4f4f5;gap:4px;{row_bg}\">"
                    f"<div style=\"color:#a1a1aa;font-weight:600;\">{rank}</div>"
                    f"<div style=\"overflow:hidden;text-overflow:ellipsis;white-space:nowrap;\">{nm_link}</div>"
                    f"<div style=\"text-align:right;font-variant-numeric:tabular-nums;\">{price_str}</div>"
                    f"<div style=\"text-align:right;color:{diff_color};font-weight:600;font-variant-numeric:tabular-nums;\">{diff_str}</div>"
                    f"<div style=\"text-align:right;color:#d4d4d8;font-variant-numeric:tabular-nums;\">{vol_str}</div>"
                    f"<div style=\"text-align:center;\">{tv_cell}</div>"
                    f"<div style=\"text-align:center;\">{fn_cell}</div>"
                    f"<div style=\"text-align:center;\">{g_cell}</div>"
                    f"<div style=\"text-align:center;\">{n_cell}</div>"
                    f"</div>"
                )
            card_html = (
                "<div style=\"background:#18181b;border:1px solid #27272a;border-radius:12px;padding:10px 12px;margin-bottom:10px;max-height:760px;overflow-y:auto;\">"
                "<div style=\"position:sticky;top:0;background:#18181b;z-index:2;display:grid;grid-template-columns:32px 1.45fr 0.85fr 1.25fr 0.85fr 0.56fr 0.58fr 0.56fr 0.56fr;color:#a1a1aa;font-size:12px;padding-bottom:8px;border-bottom:1px solid #27272a;gap:4px;\">"
                "<div>#</div><div>종목명(클릭)</div><div style=\"text-align:right;\">현재가</div>"
                "<div style=\"text-align:right;\">전일대비</div><div style=\"text-align:right;\">거래량</div>"
                "<div style=\"text-align:center;\">TV</div><div style=\"text-align:center;\">FnG</div>"
                "<div style=\"text-align:center;\">구글</div><div style=\"text-align:center;\">뉴스</div>"
                "</div>"
                + "".join(rows_html)
                + "</div>"
            )
            st.markdown(card_html, unsafe_allow_html=True)

            # 쿼리파라미터로 종목명이 클릭된 경우 반영
            qp = st.query_params
            qp_stock_name = str(qp.get("stock_name") or "").strip()
            qp_stock_code = _normalize_code(qp.get("stock_code") or "")
            if qp_stock_name and (qp_stock_name != picked_nm or qp_stock_code != picked_cd):
                for nm_m, cd_m in stock_meta_list:
                    if nm_m == qp_stock_name and (not qp_stock_code or cd_m == qp_stock_code):
                        sel_map[clicked_sector] = {"name": nm_m, "code": cd_m}
                        selected_stock_info = sel_map[clicked_sector]
                        break

            dl_c1, dl_c2 = st.columns(2)
            with dl_c1:
                stock_csv = df_stocks.to_csv(index=False).encode("utf-8-sig")
                st.download_button(
                    label=f"📥 {clicked_sector}_종목_주가내역.csv",
                    data=stock_csv,
                    file_name=f"{clicked_sector}_주가내역_{run_date_str.replace('-', '')}.csv",
                    mime="text/csv",
                    key=f"dl_sector_stocks_csv_{clicked_sector}",
                    use_container_width=True,
                )
            with dl_c2:
                buf_s = BytesIO()
                with pd.ExcelWriter(buf_s, engine="openpyxl") as writer:
                    df_stocks.to_excel(writer, sheet_name="종목_주가내역", index=False)
                st.download_button(
                    label=f"📊 {clicked_sector}_종목_주가내역.xlsx",
                    data=buf_s.getvalue(),
                    file_name=f"{clicked_sector}_주가내역_{run_date_str.replace('-', '')}.xlsx",
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    key=f"dl_sector_stocks_xlsx_{clicked_sector}",
                    use_container_width=True,
                )
        else:
            st.info(f"`{clicked_sector}` 업종의 소속 기업 주가내역을 불러올 수 없습니다.")

    with stock_panel_r:
        target_nm = (selected_stock_info or {}).get("name", "")
        target_cd = (selected_stock_info or {}).get("code", "")
        st.markdown("### 📊 주가 차트 · 거래량 · Mansfield RS · 블로그 검색량")

        if target_nm:
            now_naive = now.replace(tzinfo=None)
            cutoff_naive = (pd.Timestamp(now_naive) - pd.DateOffset(months=int(months))).to_pydatetime()
            with st.spinner(f"'{target_nm}' 차트 데이터 조회 중..."):
                df_st_hist, resolved_tk, resolved_nm, resolved_cd, mkt_lbl = fetch_stock_history(
                    target_nm, cutoff_naive, now_naive, manual_ticker=target_cd
                )
                bench_tk = "^KQ11" if mkt_lbl == "KOSDAQ" else "^KS11"
                bench_lbl = "KOSDAQ" if mkt_lbl == "KOSDAQ" else "KOSPI"
                bench_s = (
                    _fetch_benchmark_close(bench_tk, cutoff_naive, now_naive)
                    if not df_st_hist.empty
                    else pd.Series(dtype=float)
                )
                # 블로그 검색량(네이버 API 키가 설정된 경우 수집, 미설정 시 0건 차트 표시)
                blog_rows: list[dict[str, str]] = []
                n_cid, n_csec = _get_naver_credentials()
                if n_cid and n_csec:
                    raw_items = search_naver_blog(target_nm, n_cid, n_csec, display=100, start=1)
                    for it in raw_items:
                        pd_str = str(it.get("postdate") or "").strip()
                        if re.fullmatch(r"\d{8}", pd_str):
                            blog_rows.append({
                                "날짜": f"{pd_str[:4]}-{pd_str[4:6]}-{pd_str[6:8]}",
                                "제목": _clean_html_text(it.get("title", "")),
                                "블로그링크": str(it.get("link", "")).strip(),
                            })
                blog_df_for_chart = pd.DataFrame(blog_rows, columns=["날짜", "제목", "블로그링크"])

                fig_stock, brk_info = build_price_and_blog_chart(
                    result_df=blog_df_for_chart,
                    df_stock=df_st_hist,
                    bench_series=bench_s,
                    bench_label=bench_lbl,
                    keyword=target_nm,
                    ticker=resolved_tk or (f"{target_cd}.KS" if target_cd else None),
                    start_date=cutoff_naive,
                    end_date=now_naive,
                )

            code_show = resolved_cd or target_cd or "-"
            one_yr_start_str = (now_naive - timedelta(days=365)).strftime("%Y-%m-%d")
            vol_4w_str = f"4주평균비 {brk_info.get('curr_vol_ratio_4w', 0.0):.2f}배"
            rs_now_str = f"RS {brk_info.get('curr_rs', 0.0):+.2f}%"
            brk_summary = (
                f" | {brk_info['breakout_summary_text']}"
                if brk_info.get("has_recent_breakout") and brk_info.get("breakout_summary_text")
                else " | 최근돌파: -"
            )
            st.caption(
                f"{resolved_nm or target_nm} ({resolved_tk or code_show}) · 코드 `{code_show}` · "
                f"{one_yr_start_str}~{run_date_str} | {vol_4w_str} · {rs_now_str}{brk_summary}"
            )
            st.plotly_chart(fig_stock, use_container_width=True, key=f"stock_chart_{clicked_sector}_{target_nm}")

            # 차트 데이터/주가내역 다운로드
            ch_dl1, ch_dl2 = st.columns(2)
            chart_export = df_st_hist.copy() if not df_st_hist.empty else pd.DataFrame(columns=["Date", "Close", "Volume"])
            with ch_dl1:
                st.download_button(
                    label=f"📥 {target_nm}_차트데이터.csv",
                    data=chart_export.to_csv(index=False).encode("utf-8-sig"),
                    file_name=f"{target_nm}_차트데이터_{run_date_str.replace('-', '')}.csv",
                    mime="text/csv",
                    key=f"dl_stock_chart_csv_{clicked_sector}_{target_nm}",
                    use_container_width=True,
                )
            with ch_dl2:
                buf_ch = BytesIO()
                with pd.ExcelWriter(buf_ch, engine="openpyxl") as writer:
                    chart_export.to_excel(writer, sheet_name="주가_차트_데이터", index=False)
                st.download_button(
                    label=f"📊 {target_nm}_차트데이터.xlsx",
                    data=buf_ch.getvalue(),
                    file_name=f"{target_nm}_차트데이터_{run_date_str.replace('-', '')}.xlsx",
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    key=f"dl_stock_chart_xlsx_{clicked_sector}_{target_nm}",
                    use_container_width=True,
                )
        else:
            st.info("좌측 소속 기업 주가내역에서 종목을 선택해 주세요.")

    st.markdown("---")
    excel_bytes = _build_excel_bytes(mapping_df, df_summary, df_etf_cum)
    st.download_button(
        label="📥 시장분석_업종별_ETF_결과.xlsx 다운로드",
        data=excel_bytes,
        file_name=f"시장분석_업종별_ETF_{run_date_str.replace('-', '')}_{months}M.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        type="primary",
    )

if __name__ == "__main__":
    st.set_page_config(page_title=MENU_NAME, layout="wide")
    render()
