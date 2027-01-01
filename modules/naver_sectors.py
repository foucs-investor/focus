# market_analysis_industry.py
from __future__ import annotations

from datetime import datetime, timedelta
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
    """업로드된 엑셀/CSV에서 A:종목코드 ~ F:네이버증권_업종별 파싱"""
    if uploaded_file is not None:
        name = uploaded_file.name.lower()
        if name.endswith(".csv"):
            df = pd.read_csv(uploaded_file, dtype=str)
        else:
            xls = pd.ExcelFile(uploaded_file)
            df = pd.read_excel(xls, sheet_name=xls.sheet_names[0], dtype=str)
        src_label = f"업로드 파일: {uploaded_file.name}"
    else:
        for cand in ("네이버_업종별_소속종목_정리-v3.xlsx", "네이버_업종별_소속종목_정리.xlsx"):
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
    """
    네이버 증권 공식 업종별 당일 등락률 및 상승/보합/하락 종목수 조회.
    """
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
            out: dict[str, dict[str, Any]] = {}
            for it in items:
                if not isinstance(it, dict):
                    continue
                name = str(it.get("name") or it.get("industryName") or "").strip()
                rate = _to_float(it.get("fluctuationsRatio") or it.get("changeRate"))
                if name and rate is not None:
                    up = int(_to_float(it.get("risingCount") or it.get("upCount")) or 0)
                    flat = int(_to_float(it.get("steadyCount") or it.get("flatCount")) or 0)
                    down = int(_to_float(it.get("fallingCount") or it.get("downCount")) or 0)
                    out[name] = {
                        "no": str(it.get("no") or it.get("code") or "").strip(),
                        "daily_ret": round(rate, 2),
                        "up": up,
                        "flat": flat,
                        "down": down,
                        "count": up + flat + down,
                    }
            if out:
                return out
        except Exception:
            continue

    try:
        url = "https://finance.naver.com/sise/sise_group.naver?type=upjong"
        resp = requests.get(url, headers=HEADERS, timeout=8)
        resp.raise_for_status()
        resp.encoding = "euc-kr"
        tables = pd.read_html(resp.text)
        out = {}
        for t in tables:
            if "업종명" not in t.columns:
                continue
            for _, r in t.dropna(subset=["업종명"]).iterrows():
                name = str(r["업종명"]).strip()
                rate = _to_float(r.get("전일대비"))
                if name and name != "업종명" and rate is not None:
                    up = int(_to_float(r.get("상승")) or 0)
                    flat = int(_to_float(r.get("보합")) or 0)
                    down = int(_to_float(r.get("하락")) or 0)
                    out[name] = {
                        "no": "",
                        "daily_ret": round(rate, 2),
                        "up": up,
                        "flat": flat,
                        "down": down,
                        "count": up + flat + down,
                    }
        if out:
            return out
    except Exception:
        pass

    # BeautifulSoup fallback for finance.naver.com/sise/sise_group.naver?type=upjong
    try:
        from bs4 import BeautifulSoup
        url = "https://finance.naver.com/sise/sise_group.naver?type=upjong"
        resp = requests.get(url, headers=HEADERS, timeout=8)
        resp.raise_for_status()
        resp.encoding = "euc-kr"
        soup = BeautifulSoup(resp.text, "html.parser")
        out = {}
        for tr in soup.select("table.type_1 tr"):
            tds = [td.get_text(" ", strip=True) for td in tr.find_all("td")]
            if len(tds) >= 5:
                name = tds[0].strip()
                rate = _to_float(tds[1])
                if name and rate is not None:
                    up = int(_to_float(tds[4]) or 0) if len(tds) > 4 else 0
                    flat = int(_to_float(tds[5]) or 0) if len(tds) > 5 else 0
                    down = int(_to_float(tds[6]) or 0) if len(tds) > 6 else 0
                    out[name] = {
                        "no": "",
                        "daily_ret": round(rate, 2),
                        "up": up,
                        "flat": flat,
                        "down": down,
                        "count": up + flat + down,
                    }
        if out:
            return out
    except Exception:
        pass

    return {}


@st.cache_data(ttl=900, show_spinner=False)
def _fetch_index_series(benchmark: str, start_str: str, end_str: str) -> tuple[pd.Series, float, float, float]:
    """선택 벤치마크(^KS11 또는 ^KQ11) 시계열, 최신가, 당일 등락률(%), 기간 누적수익률(%) 반환"""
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
    """종목코드·시장구분 튜플 목록에 대해 기간 종가 매트릭스 조회"""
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
        # ffill()은 결측치 복구에만 제한하고, 실제 거래일 정렬은 유지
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
    """
    당일 비트맵 기준(네이버 공식 업종 등락률 vs 가상 ETF 동일가중) 및
    기간 누적수익률/기준지수(KOSPI·KOSDAQ 중 높은 쪽) 대비 상대강도 요약 테이블 생성.
    """
    ret_matrix = close_df.pct_change().replace([np.inf, -np.inf], np.nan) if not close_df.empty else pd.DataFrame()
    if not ret_matrix.empty:
        ret_matrix = ret_matrix.where(ret_matrix.abs() <= (outlier_cap_pct / 100.0))

    idx_ret = idx_series.pct_change().replace([np.inf, -np.inf], np.nan) if not idx_series.empty else pd.Series(dtype=float)

    etf_cum_series: dict[str, pd.Series] = {}
    summary_rows: list[dict[str, Any]] = []

    mapped_groups = {k: v for k, v in mapping_df.groupby("네이버증권_업종별")}
    all_sector_names = list(dict.fromkeys(list(mapped_groups.keys()) + list(official_sectors.keys())))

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

        # 사용자 지정 직접 비교 규칙:
        # 빨간색: 기준지수 * 1.2 <= 해당 업종
        # 초록색: 기준지수 * 0.8 >= 해당 업종
        # 나머지: 회색
        # 기준지수(ref_idx_daily_ret) 직접 배율 비교 (예: 기준지수 1.0% -> 빨강 >= 1.2%, 초록 <= 0.8%, 나머지 회색)
        red_thresh = ref_idx_daily_ret * 1.2
        green_thresh = ref_idx_daily_ret * 0.8
        if ref_idx_daily_ret > 0:
            if daily_ret >= red_thresh:
                color_zone = "강세(기준×1.2 이상)"
            elif daily_ret <= green_thresh:
                color_zone = "약세(기준×0.8 이하)"
            else:
                color_zone = "중립(그 외)"
        elif ref_idx_daily_ret < 0:
            # 음수 지수에서도 red_thresh(=ref*1.2, 더 큰 음수) <= daily_ret / green_thresh(=ref*0.8) >= daily_ret
            if daily_ret >= green_thresh:
                color_zone = "강세(기준×1.2 이상)"
            elif daily_ret <= red_thresh:
                color_zone = "약세(기준×0.8 이하)"
            else:
                color_zone = "중립(그 외)"
        else:
            color_zone = "강세(기준×1.2 이상)" if daily_ret > 0 else ("약세(기준×0.8 이하)" if daily_ret < 0 else "중립(그 외)")

        if abs(ref_idx_daily_ret) > 1e-9:
            rel_pct = ((daily_ret / ref_idx_daily_ret) - 1.0) * 100.0 if ref_idx_daily_ret > 0 else (1.0 - (daily_ret / ref_idx_daily_ret)) * 100.0
        else:
            rel_pct = daily_ret * 100.0 if daily_ret != 0 else 0.0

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
    buf.seek(0)
    return buf.getvalue()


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
                lbl = pt.get("label") if isinstance(pt, dict) else getattr(pt, "label", None)
                if lbl and not str(lbl).startswith("기준지수"):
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
        st.caption("기준지수(KOSPI·KOSDAQ 중 높은 등락률) 대비 ±20% 임계 색상 비트맵 · 클릭 시 3개월 상세")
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
            ["전업종(공식+매핑)", "매핑업종만"],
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
        eff_bitmap_mode = "가상 ETF 동일가중" if sector_scope == "매핑업종만" else "네이버 공식 업종 등락률(권장)"
        df_etf_cum, df_summary = _build_synthetic_industry_etfs(
            mapping_df,
            close_df,
            idx_series,
            ref_idx_daily_ret=ref_idx_daily_ret,
            official_sectors=official_sectors,
            bitmap_mode=eff_bitmap_mode,
            weighting=weighting,
        )

    red_cnt = int(df_summary["색상구간"].astype(str).str.startswith("강세").sum()) if not df_summary.empty else 0
    green_cnt = int(df_summary["색상구간"].astype(str).str.startswith("약세").sum()) if not df_summary.empty else 0
    gray_cnt = max(len(df_summary) - red_cnt - green_cnt, 0)

    st.markdown(
        f"""
        <div style="background-color: #0f172a; padding: 16px 24px; border-radius: 12px; margin-bottom: 18px; border: 1px solid #334155;">
            <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px;">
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
            <div style="border-top: 1px solid #334155; padding-top: 10px; display: flex; gap: 20px; font-size: 15px; color: #e2e8f0;">
                <span>색상 기준 (기준지수 대비):</span>
                <span style="color: #ef4444; font-weight: bold;">빨강 (≥ {ref_idx_daily_ret*1.2:+.2f}%): {red_cnt}개</span>
                <span style="color: #94a3b8; font-weight: bold;">회색 (그 외): {gray_cnt}개</span>
                <span style="color: #10b981; font-weight: bold;">초록 (≤ {ref_idx_daily_ret*0.8:+.2f}%): {green_cnt}개</span>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    if df_summary.empty:
        st.warning("표시할 업종 데이터가 없습니다.")
        return

    df_tree = df_summary.copy()
    df_tree["Root"] = f"기준지수({ref_idx_name}) 대비 당일({run_date_str}) ±20% 맵"
    # 전업종이 찌그러지지 않고 모두 보이도록 최소 면적 바닥값 부여
    df_tree["Size"] = np.clip(df_tree["기준지수대비(%)"].abs(), 0.0, 200.0) * 0.15 + 10.0

    fig = px.treemap(
        df_tree,
        path=["Root", "업종명(F열)"],
        values="Size",
        custom_data=["당일등락률(%)", "기준지수대비(%)", "기간수익률(%)", "당일기준", "종목현황", "주요구성종목"],
    )
    red_thresh_ui = ref_idx_daily_ret * 1.2
    green_thresh_ui = ref_idx_daily_ret * 0.8

    def _row_to_hex(row) -> str:
        d_ret = float(row["당일등락률(%)"])
        if ref_idx_daily_ret > 0:
            if d_ret >= red_thresh_ui:
                return "#ef4444"
            if d_ret <= green_thresh_ui:
                return "#10b981"
            return "#64748b"
        if ref_idx_daily_ret < 0:
            if d_ret >= green_thresh_ui:
                return "#ef4444"
            if d_ret <= red_thresh_ui:
                return "#10b981"
            return "#64748b"
        return "#ef4444" if d_ret > 0 else ("#10b981" if d_ret < 0 else "#64748b")

    sector_color_map = {
        row["업종명(F열)"]: _row_to_hex(row)
        for _, row in df_tree.iterrows()
    }
    # Plotly treemap includes Root at the end of trace.labels; assign explicit per-tile hex colors
    trace_labels = list(fig.data[0].labels) if fig.data and getattr(fig.data[0], "labels", None) is not None else []
    tile_colors = [sector_color_map.get(lbl, "#1e293b") for lbl in trace_labels]

    fig.update_traces(
        marker=dict(colors=tile_colors, line=dict(width=1.5, color="#0f172a")),
        texttemplate="<b>%{label}</b><br>당일 %{customdata[0]:+.2f}%<br>기준대비 %{customdata[1]:+.2f}%",
        textfont=dict(size=14, color="#f8fafc", family="Malgun Gothic, Apple SD Gothic Neo, sans-serif"),
        hovertemplate=(
            "<b>업종:</b> %{label} (%{customdata[3]})<br>"
            "<b>당일 등락률:</b> %{customdata[0]:+.2f}%<br>"
            "<b>기준지수 대비:</b> %{customdata[1]:+.2f}%<br>"
            "<b>종목현황:</b> %{customdata[4]}<br>"
            f"<b>{months}개월 누적:</b> %{{customdata[2]:+.2f}}%<br>"
            "<b>주요종목:</b> %{customdata[5]}<extra></extra>"
        ),
    )
    fig.update_layout(
        title=dict(
            text=f"<b>시장분석(업종별) - {ref_idx_name} 대비 ±20% 비트맵 ({run_date_str})</b>",
            font=dict(size=22, color="#f8fafc"),
            x=0.02,
        ),
        paper_bgcolor="#0f172a",
        plot_bgcolor="#0f172a",
        height=max(760, min(1200, 480 + len(df_summary) * 6)),
        margin=dict(l=16, r=16, t=56, b=16),
    )

    try:
        event = st.plotly_chart(
            fig,
            use_container_width=True,
            key="industry_bitmap_treemap",
            on_select="rerun",
            selection_mode=("points",),
        )
    except TypeError:
        event = None
        st.plotly_chart(fig, use_container_width=True, key="industry_bitmap_treemap")

    sector_list = df_summary["업종명(F열)"].tolist()
    default_sector = st.session_state.get("selected_industry_sector", sector_list[0])
    if default_sector not in sector_list:
        default_sector = sector_list[0]
    clicked_sector = _extract_clicked_sector(event, default_sector)
    if clicked_sector in sector_list:
        st.session_state["selected_industry_sector"] = clicked_sector
    else:
        clicked_sector = default_sector

    st.markdown("---")
    col_sel_l, col_sel_r = st.columns([5, 5])
    with col_sel_l:
        st.markdown(f"### 🔍 선택 업종 `{clicked_sector}` — {months}개월 상세 자료")
    with col_sel_r:
        picked_sector = st.selectbox(
            "업종 직접 선택(비트맵 클릭과 동기화)",
            options=sector_list,
            index=sector_list.index(clicked_sector),
            key="industry_detail_selector",
        )
        if picked_sector != clicked_sector:
            clicked_sector = picked_sector
            st.session_state["selected_industry_sector"] = clicked_sector

    cutoff_dt = pd.Timestamp(end_dt) - pd.DateOffset(months=int(months))
    detail_col_a, detail_col_b = st.columns([7, 3])
    with detail_col_a:
        if not df_etf_cum.empty and clicked_sector in df_etf_cum.columns:
            sec_cum = df_etf_cum[clicked_sector].dropna()
            sec_cum = sec_cum[sec_cum.index >= cutoff_dt]
            if not sec_cum.empty:
                sec_rebased = ((1.0 + sec_cum / 100.0) / (1.0 + float(sec_cum.iloc[0]) / 100.0) - 1.0) * 100.0
                chart_df = pd.DataFrame({f"{clicked_sector} (가상 ETF)": sec_rebased})
                if not idx_series.empty:
                    idx_sub = idx_series[idx_series.index >= sec_cum.index[0]].reindex(sec_cum.index).ffill()
                    if not idx_sub.empty and float(idx_sub.iloc[0]) > 0:
                        chart_df[bench_label] = ((idx_sub / float(idx_sub.iloc[0])) - 1.0) * 100.0
                        chart_df["상대강도(ETF-지수 %p)"] = chart_df[f"{clicked_sector} (가상 ETF)"] - chart_df[bench_label]
                st.line_chart(chart_df, height=340)
            else:
                st.info(f"`{clicked_sector}`의 {months}개월 시계열 데이터가 없습니다.")
        else:
            st.info("가상 ETF 누적수익률 시계열을 불러올 수 없습니다.")

    with detail_col_b:
        grp_stocks = mapping_df[mapping_df["네이버증권_업종별"] == clicked_sector].copy()
        sec_meta = df_summary[df_summary["업종명(F열)"] == clicked_sector].iloc[0]
        st.metric("당일 등락률", f"{sec_meta['당일등락률(%)']:+.2f}%", f"기준지수대비 {sec_meta['기준지수대비(%)']:+.2f}%")
        st.metric(f"{months}개월 누적수익률", f"{sec_meta['기간수익률(%)']:+.2f}%", f"지수대비 {sec_meta['기간_지수대비(%)']:+.2f}%p")
        st.metric("구성 종목 수", f"{int(sec_meta['구성종목수'])}개 (매칭 {int(sec_meta['시세매칭수'])}개)")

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
