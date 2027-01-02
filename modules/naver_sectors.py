# market_analysis_industry.py
from __future__ import annotations

from datetime import datetime, timedelta
import html
from io import BytesIO
import json
from pathlib import Path
import re
from typing import Any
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

def _load_uploaded_mapping(uploaded_file) -> tuple[pd.DataFrame, str]:
    if uploaded_file is not None:
        name = uploaded_file.name.lower()
        if name.endswith(".csv"):
            df = pd.read_csv(uploaded_file, dtype=str)
        else:
            xls = pd.ExcelFile(uploaded_file)
            df = pd.read_excel(xls, sheet_name=xls.sheet_names[0], dtype=str)
        src_label = f"업로드 파일: {uploaded_file.name}"
    else:
        for cand in ("전종목_네이버증권_업종별.xlsx", "네이버_업종별_소속종목_정리-v3.xlsx", "네이버_업종별_소속종목_정리.xlsx"):
            p = Path(cand)
            if p.exists():
                try:
                    xls = pd.ExcelFile(p)
                    for sh in xls.sheet_names:
                        tmp = pd.read_excel(xls, sheet_name=sh, dtype=str)
                        if "네이버증권_업종별" in tmp.columns or tmp.shape[1] >= 6:
                            df = tmp
                            src_label = f"기본 샘플({cand})"
                            break
                    else:
                        continue
                    break
                except Exception:
                    continue
        else:
            return pd.DataFrame(DEFAULT_MAPPING_ROWS), "내장 샘플 매핑(파일 미업로드)"

    if df.empty:
        return pd.DataFrame(DEFAULT_MAPPING_ROWS), "내장 샘플 매핑(빈 파일)"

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

    c1, c2, c3, c4, c5, c6 = st.columns([2.3, 1.0, 1.5, 1.6, 1.5, 1.3])
    with c1:
        uploaded_file = st.file_uploader(
            "업종 매핑 엑셀 업로드 (A:종목코드 ~ F:네이버증권_업종별)",
            type=["xlsx", "xls", "csv"],
            key="industry_mapping_uploader",
        )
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

    mapping_df, mapping_src = _load_uploaded_mapping(uploaded_file)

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

    def _color_metric_val(row) -> float:
        return float(row["기준지수대비(%)"]) if use_bench_color else float(row["당일등락률(%)"])

    def _row_to_hex(row) -> str:
        val = _color_metric_val(row)
        if use_bench_color:
            if val >= 0.5:
                return "#ef4444"
            if val <= -0.5:
                return "#10b981"
            return "#64748b"
        if val > 0.0:
            return "#ef4444"
        if val < 0.0:
            return "#10b981"
        return "#64748b"

    def _zone_order(val: float) -> int:
        if use_bench_color:
            if val >= 0.5:
                return 0  # 왼쪽: 빨간색(강세)
            if val > -0.5:
                return 1  # 중간: 회색(중립)
            return 2      # 오른쪽: 초록색(약세)
        if val > 0.0:
            return 0  # 왼쪽: 빨간색(상승)
        if val < 0.0:
            return 2  # 오른쪽: 초록색(하락)
        return 1      # 중간: 회색(보합 0.00%)

    df_tree = df_summary.copy()
    df_tree["Size"] = np.clip(df_tree["기준지수대비(%)"].abs(), 0.0, 200.0) * 0.15 + 10.0
    df_tree["_color_val"] = df_tree.apply(_color_metric_val, axis=1)
    df_tree["_zone"] = df_tree["_color_val"].map(lambda x: _zone_order(float(x)))
    df_tree = df_tree.sort_values(
        by=["_zone", "_color_val", "업종명(F열)"],
        ascending=[True, False, True],
    ).reset_index(drop=True)

    import plotly.graph_objects as go
    from plotly.subplots import make_subplots

    if use_bench_color:
        zone_specs = [
            (0, "강세 (≥ +0.5%p)", "#ef4444", 0.36),
            (1, "중립 (-0.5 ~ +0.5%p)", "#64748b", 0.28),
            (2, "약세 (≤ -0.5%p)", "#10b981", 0.36),
        ]
    else:
        zone_specs = [
            (0, "상승 (> 0%)", "#ef4444", 0.36),
            (1, "보합 (0.00%)", "#64748b", 0.28),
            (2, "하락 (< 0%)", "#10b981", 0.36),
        ]
    active_zones = [(z, title, col, w) for z, title, col, w in zone_specs if (df_tree["_zone"] == z).any()]
    total_w = sum(w for _, _, _, w in active_zones) or 1.0
    col_widths = [w / total_w for _, _, _, w in active_zones]

    fig = make_subplots(
        rows=1,
        cols=len(active_zones),
        column_widths=col_widths,
        horizontal_spacing=0.015,
        specs=[[{"type": "treemap"} for _ in active_zones]],
        subplot_titles=[f"<b>{title}</b>" for _, title, _, _ in active_zones],
    )

    for col_idx, (z_id, _z_title, _z_col, _z_w) in enumerate(active_zones, start=1):
        sub_df = df_tree[df_tree["_zone"] == z_id].copy()
        labels_list = sub_df["업종명(F열)"].tolist()
        parents_list = [""] * len(labels_list)
        values_list = sub_df["Size"].tolist()
        tile_colors = [_row_to_hex(row) for _, row in sub_df.iterrows()]
        custom_data_list = sub_df[
            ["당일등락률(%)", "기준지수대비(%)", "기간수익률(%)", "당일기준", "종목현황", "주요구성종목"]
        ].values.tolist()

        fig.add_trace(
            go.Treemap(
                ids=labels_list,
                labels=labels_list,
                parents=parents_list,
                values=values_list,
                branchvalues="total",
                customdata=custom_data_list,
                marker=dict(colors=tile_colors, line=dict(width=1.5, color="#0f172a")),
                texttemplate="<b>%{label}</b><br>당일 %{customdata[0]:+.2f}%<br>기준대비 %{customdata[1]:+.2f}%p",
                textfont=dict(size=13, color="#f8fafc", family="Malgun Gothic, Apple SD Gothic Neo, sans-serif"),
                hovertemplate=(
                    "<b>업종:</b> %{label} (%{customdata[3]})<br>"
                    "<b>당일 등락률:</b> %{customdata[0]:+.2f}%<br>"
                    "<b>기준지수 대비:</b> %{customdata[1]:+.2f}%p<br>"
                    "<b>종목현황:</b> %{customdata[4]}<br>"
                    f"<b>{months}개월 누적:</b> %{{customdata[2]:+.2f}}%<br>"
                    "<b>주요종목:</b> %{customdata[5]}<extra></extra>"
                ),
                tiling=dict(packing="squarify"),
            ),
            row=1,
            col=col_idx,
        )

    fig.update_layout(
        title=dict(
            text=f"<b>시장분석(업종별) - 전업종 비트맵 좌·중·우 배치 ({run_date_str})</b>",
            font=dict(size=22, color="#f8fafc"),
            x=0.02,
        ),
        paper_bgcolor="#0f172a",
        plot_bgcolor="#0f172a",
        height=max(760, min(1200, 480 + len(df_summary) * 6)),
        margin=dict(l=16, r=16, t=72, b=16),
        uirevision="keep_full_bitmap",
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

    state_key = f"selected_stock_{clicked_sector}"
    if not df_stocks.empty:
        default_row = df_stocks.iloc[0]
        default_name = str(default_row.get("종목명", "")).strip()
        default_code = str(default_row.get("종목코드", "")).strip()
        default_mkt = str(default_row.get("시장구분", "KOSPI")).strip()
        if state_key not in st.session_state:
            st.session_state[state_key] = {
                "종목명": default_name,
                "종목코드": default_code,
                "시장구분": default_mkt,
            }

    split_left, split_right = st.columns([1.0, 1.0], gap="medium")

    with split_left:
        hdr_l, hdr_r = st.columns([5.2, 4.8])
        with hdr_l:
            st.markdown(f"### 🏢 `{clicked_sector}` 소속 기업 주가내역")
        with hdr_r:
            if stat_html:
                st.markdown(
                    f"<div style=\"display:flex;justify-content:flex-end;align-items:center;height:100%;padding-top:14px;\">{stat_html}</div>",
                    unsafe_allow_html=True,
                )

        if not df_stocks.empty:
            selected_info = st.session_state.get(state_key, {})
            selected_name = str(selected_info.get("종목명", "")).strip()

            h_cols = st.columns([0.55, 2.0, 1.05, 1.45, 1.0, 1.1, 1.1])
            headers = ["#", "종목명", "현재가", "전일대비", "거래량", "거래대금", "시가총액"]
            for hc, htxt in zip(h_cols, headers):
                hc.markdown(f"<div style='color:#a1a1aa;font-size:12px;font-weight:600;border-bottom:1px solid #27272a;padding-bottom:6px;'>{htxt}</div>", unsafe_allow_html=True)

            for idx, r in df_stocks.head(50).iterrows():
                rank = int(r.get("순위", 0) or 0)
                raw_nm = str(r.get("종목명", "")).strip()
                raw_code = str(r.get("종목코드", "")).strip()
                raw_mkt = str(r.get("시장구분", "KOSPI")).strip()
                price_v = r.get("현재가")
                diff_v = r.get("전일대비")
                rate_v = r.get("등락률(%)")
                vol_v = r.get("거래량")
                amt_v = r.get("거래대금(억원)")
                mcap_v = r.get("시가총액(억원)")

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
                amt_str = _format_krw_eok(amt_v)
                mcap_str = _format_krw_eok(mcap_v)

                rc = st.columns([0.55, 2.0, 1.05, 1.45, 1.0, 1.1, 1.1])
                rc[0].markdown(f"<div style='color:#a1a1aa;font-size:13px;padding-top:6px;'>{rank}</div>", unsafe_allow_html=True)
                btn_label = f"▶ {raw_nm}" if raw_nm == selected_name else raw_nm
                if rc[1].button(
                    btn_label,
                    key=f"pick_stock_{clicked_sector}_{idx}_{raw_code}_{raw_nm}",
                    use_container_width=True,
                ):
                    st.session_state[state_key] = {
                        "종목명": raw_nm,
                        "종목코드": raw_code,
                        "시장구분": raw_mkt,
                    }
                    st.rerun()
                rc[2].markdown(f"<div style='text-align:right;font-size:13px;padding-top:6px;font-variant-numeric:tabular-nums;'>{price_str}</div>", unsafe_allow_html=True)
                rc[3].markdown(f"<div style='text-align:right;color:{diff_color};font-size:12.5px;font-weight:600;padding-top:6px;font-variant-numeric:tabular-nums;'>{diff_str}</div>", unsafe_allow_html=True)
                rc[4].markdown(f"<div style='text-align:right;color:#d4d4d8;font-size:12.5px;padding-top:6px;font-variant-numeric:tabular-nums;'>{vol_str}</div>", unsafe_allow_html=True)
                rc[5].markdown(f"<div style='text-align:right;color:#d4d4d8;font-size:12.5px;padding-top:6px;font-variant-numeric:tabular-nums;'>{amt_str}</div>", unsafe_allow_html=True)
                rc[6].markdown(f"<div style='text-align:right;color:#e4e4e7;font-size:12.5px;padding-top:6px;font-variant-numeric:tabular-nums;'>{mcap_str}</div>", unsafe_allow_html=True)

            dl_c1, dl_c2 = st.columns(2)
            with dl_c1:
                stock_csv = df_stocks.to_csv(index=False).encode("utf-8-sig")
                st.download_button(
                    label=f"📥 {clicked_sector}_종목_주가내역.csv 다운로드",
                    data=stock_csv,
                    file_name=f"{clicked_sector}_주가내역_{run_date_str.replace('-', '')}.csv",
                    mime="text/csv",
                    key=f"dl_sector_stocks_csv_{clicked_sector}",
                )
            with dl_c2:
                buf_s = BytesIO()
                with pd.ExcelWriter(buf_s, engine="openpyxl") as writer:
                    df_stocks.to_excel(writer, sheet_name="종목_주가내역", index=False)
                st.download_button(
                    label=f"📊 {clicked_sector}_종목_주가내역.xlsx 다운로드",
                    data=buf_s.getvalue(),
                    file_name=f"{clicked_sector}_주가내역_{run_date_str.replace('-', '')}.xlsx",
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    key=f"dl_sector_stocks_xlsx_{clicked_sector}",
                )
        else:
            st.info(f"`{clicked_sector}` 업종의 소속 기업 주가내역을 불러올 수 없습니다.")

    with split_right:
        if not df_stocks.empty:
            sel = st.session_state.get(state_key, {})
            _render_stock_right_chart_panel(
                clicked_sector=clicked_sector,
                stock_name=str(sel.get("종목명") or df_stocks.iloc[0].get("종목명", "")),
                stock_code=str(sel.get("종목코드") or df_stocks.iloc[0].get("종목코드", "")),
                market_label=str(sel.get("시장구분") or df_stocks.iloc[0].get("시장구분", "KOSPI")),
            )
        else:
            st.info("종목을 선택하면 주가 차트 · 거래량 · Mansfield RS · 블로그 검색량이 표시됩니다.")

    st.markdown("---")
    st.markdown("### 📋 전체 업종 요약표")
    st.dataframe(df_summary, use_container_width=True, hide_index=True)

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


# ==============================================================================
# 03_search_naver.py 연동: 종목 클릭 시 우측 2등분 차트(주가·거래량·Mansfield RS·블로그 검색량)
# ==============================================================================
@st.cache_resource
def _load_search_naver_module():
    import importlib.util
    candidates = [
        Path(__file__).resolve().parent / "03_search_naver.py",
        Path(__file__).resolve().parent / "pages" / "03_search_naver.py",
        Path(__file__).resolve().parent.parent / "03_search_naver.py",
        Path("03_search_naver.py"),
    ]
    for p in candidates:
        if p.exists():
            spec = importlib.util.spec_from_file_location("search_naver_mod", str(p))
            if spec and spec.loader:
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                return mod
    return None


@st.cache_data(ttl=900, show_spinner=False)
def _cached_naver_blog_df(company_name: str, months_filter: int = 6) -> pd.DataFrame:
    mod = _load_search_naver_module()
    if mod is None:
        return pd.DataFrame(columns=["날짜", "제목", "블로그링크"])
    client_id, client_secret = mod._get_naver_credentials()
    if not client_id or not client_secret:
        return pd.DataFrame(columns=["날짜", "제목", "블로그링크"])
    now_kst = datetime.now(mod.KST).replace(tzinfo=None)
    cutoff_ts = pd.Timestamp(now_kst) - pd.DateOffset(months=months_filter)
    items = mod.search_naver_blog(company_name, client_id, client_secret, display=100, start=1)
    if not items:
        return pd.DataFrame(columns=["날짜", "제목", "블로그링크"])
    df = pd.DataFrame(items)
    if "link" in df.columns:
        df = df.drop_duplicates(subset=["link"], keep="first")
    df["postDate"] = pd.to_datetime(df.get("postdate", ""), format="%Y%m%d", errors="coerce")
    df = df.dropna(subset=["postDate"])
    df = df[(df["postDate"] >= cutoff_ts) & (df["postDate"] <= pd.Timestamp(now_kst.strftime("%Y-%m-%d")))]
    if df.empty:
        return pd.DataFrame(columns=["날짜", "제목", "블로그링크"])
    df["clean_title"] = df["title"].apply(mod._clean_html_text)
    df = df[df["clean_title"].apply(lambda t: mod._title_contains_keyword(t, company_name))]
    if df.empty:
        return pd.DataFrame(columns=["날짜", "제목", "블로그링크"])
    out = pd.DataFrame({
        "날짜": df["postDate"].dt.strftime("%Y-%m-%d"),
        "제목": df["clean_title"],
        "블로그링크": df["link"],
    })
    return out.sort_values("날짜", ascending=False).reset_index(drop=True)


def _render_stock_right_chart_panel(
    clicked_sector: str,
    stock_name: str,
    stock_code: str,
    market_label: str,
) -> None:
    mod = _load_search_naver_module()
    now_kst = datetime.now(ZoneInfo("Asia/Seoul")).replace(tzinfo=None)
    cutoff_dt = (pd.Timestamp(now_kst) - pd.DateOffset(months=6)).to_pydatetime()
    end_str = now_kst.strftime("%Y-%m-%d")
    one_yr_start_str = (now_kst - timedelta(days=365)).strftime("%Y-%m-%d")

    st.markdown("### 📊 주가 차트 · 거래량 · Mansfield RS · 블로그 검색량")

    if mod is None:
        st.warning("`03_search_naver.py` 모듈을 찾을 수 없어 차트를 생성할 수 없습니다.")
        return

    mkt_u = str(market_label).upper()
    manual_ticker = (
        f"{stock_code}.KQ" if ("KQ" in mkt_u or "DAQ" in mkt_u) and stock_code
        else (f"{stock_code}.KS" if stock_code else "")
    )
    df_stock, ticker, resolved_name, code_6, resolved_mkt = mod.fetch_stock_history(
        stock_name, cutoff_dt, now_kst, manual_ticker=manual_ticker
    )
    if df_stock.empty and stock_code:
        df_stock, ticker, resolved_name, code_6, resolved_mkt = mod.fetch_stock_history(
            stock_name, cutoff_dt, now_kst, manual_ticker=stock_code
        )

    bench_ticker = "^KQ11" if "DAQ" in str(resolved_mkt).upper() else "^KS11"
    bench_label = "KOSDAQ" if "DAQ" in str(resolved_mkt).upper() else "KOSPI"
    bench_series = (
        mod._fetch_benchmark_close(bench_ticker, cutoff_dt, now_kst)
        if not df_stock.empty
        else pd.Series(dtype=float)
    )

    blog_df = _cached_naver_blog_df(stock_name, months_filter=6)

    fig, brk_info = mod.build_price_and_blog_chart(
        result_df=blog_df,
        df_stock=df_stock,
        bench_series=bench_series,
        bench_label=bench_label,
        keyword=stock_name,
        ticker=ticker or stock_code,
        start_date=cutoff_dt,
        end_date=now_kst,
    )

    code_badge = f" · 코드 `{code_6 or stock_code}`" if (code_6 or stock_code) else ""
    vol_4w_str = f"4주평균비 {brk_info.get('curr_vol_ratio_4w', 0.0):.2f}배"
    rs_now_str = f"RS {brk_info.get('curr_rs', 0.0):+.2f}%"
    brk_summary = (
        f" | {brk_info['breakout_summary_text']}"
        if brk_info.get("has_recent_breakout") and brk_info.get("breakout_summary_text")
        else " | 최근돌파: -"
    )
    st.caption(
        f"{resolved_name or stock_name} ({ticker or stock_code}){code_badge} · "
        f"{one_yr_start_str}~{end_str} | {vol_4w_str} · {rs_now_str}{brk_summary}"
    )

    if df_stock.empty:
        st.warning(f"'{stock_name}' 주가 시세를 가져오지 못해 블로그 검색량만 표시합니다.")

    st.plotly_chart(fig, use_container_width=True, key=f"split_chart_{clicked_sector}_{stock_code}_{stock_name}")
