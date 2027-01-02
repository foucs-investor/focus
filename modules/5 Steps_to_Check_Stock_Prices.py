# modules/5 Steps_to_Check_Stock_Prices.py
from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import re
from urllib.parse import quote

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import requests
import streamlit as st
import yfinance as yf

# 사이드바 라디오 버튼에 표시될 메뉴명
MENU_NAME = "주가 확인 5단계"

KST = ZoneInfo("Asia/Seoul")
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Referer": "https://finance.naver.com/",
}

FALLBACK_KR_STOCKS: list[dict[str, str]] = [
    {"Code": "290550", "Name": "디케이티", "Market": "KOSDAQ"},
    {"Code": "005930", "Name": "삼성전자", "Market": "KOSPI"},
    {"Code": "000660", "Name": "SK하이닉스", "Market": "KOSPI"},
    {"Code": "373220", "Name": "LG에너지솔루션", "Market": "KOSPI"},
    {"Code": "207940", "Name": "삼성바이오로직스", "Market": "KOSPI"},
    {"Code": "005380", "Name": "현대차", "Market": "KOSPI"},
    {"Code": "000270", "Name": "기아", "Market": "KOSPI"},
    {"Code": "068270", "Name": "셀트리온", "Market": "KOSPI"},
    {"Code": "035420", "Name": "NAVER", "Market": "KOSPI"},
    {"Code": "035720", "Name": "카카오", "Market": "KOSPI"},
    {"Code": "042700", "Name": "한미반도체", "Market": "KOSPI"},
    {"Code": "007660", "Name": "이수페타시스", "Market": "KOSPI"},
    {"Code": "222800", "Name": "심텍", "Market": "KOSDAQ"},
    {"Code": "353200", "Name": "대덕전자", "Market": "KOSPI"},
    {"Code": "267260", "Name": "HD현대일렉트릭", "Market": "KOSPI"},
    {"Code": "012450", "Name": "한화에어로스페이스", "Market": "KOSPI"},
    {"Code": "196170", "Name": "알테오젠", "Market": "KOSDAQ"},
    {"Code": "277810", "Name": "레인보우로보틱스", "Market": "KOSDAQ"},
]


def _build_source_links(code: str, name: str, target_date_str: str) -> dict[str, str]:
    """기업 분석 근거/출처로 바로 이동할 수 있는 공식/포털 링크 모음"""
    q_name = quote(name)
    q_date = quote(f"{name} {target_date_str}")
    q_report = quote(f"{name} 리포트 목표주가")
    q_peer = quote(f"{name} 동종업계 경쟁사")
    return {
        "naver_item": f"https://finance.naver.com/item/main.naver?code={code}",
        "naver_frgn": f"https://finance.naver.com/item/frgn.naver?code={code}",
        "kiwoom_12009_search": "https://www.google.com/search?q=%5B12009%5D+%ED%88%AC%EC%9E%90%EC%9E%90%EB%B3%84+%EA%B1%B0%EB%9E%98%EC%8B%A4%EC%A0%81(%EA%B0%9C%EB%B3%84%EC%A2%85%EB%AA%A9)+%ED%8C%8C%EC%9D%B4%EC%8D%AC",
        "dart_search": f"https://dart.fss.or.kr/dsab007/main.do?option=corp&textCrpNm={q_name}",
        "fnguide": f"https://wcomp.fnguide.com/?c_id=AA&menu_type=01&cmp_cd={code}",
        "hankyung_consensus": f"https://consensus.hankyung.com/analysis/list?skinType=business&search_text={q_name}",
        "naver_news_date": f"https://search.naver.com/search.naver?where=news&query={q_date}&sort=1",
        "naver_news_report": f"https://search.naver.com/search.naver?where=news&query={q_report}&sort=1",
        "google_news": f"https://www.google.com/search?q={q_name}+주가+급등+원인&tbm=nws",
        "naver_blog": f"https://search.naver.com/search.naver?where=blog&query={q_name}",
        "peer_search": f"https://search.naver.com/search.naver?where=news&query={q_peer}&sort=1",
        "tradingview": f"https://kr.tradingview.com/chart/?symbol=KRX%3A{code}",
    }


@st.cache_data(ttl=86400, show_spinner=False)
def _load_krx_listing() -> pd.DataFrame:
    """KRX 전체 상장종목 마스터 로드 (실패 시 폴백 사용)"""
    try:
        import FinanceDataReader as fdr

        df = fdr.StockListing("KRX")
        if isinstance(df, pd.DataFrame) and not df.empty:
            cols = {c.lower(): c for c in df.columns}
            code_col = cols.get("code") or cols.get("symbol")
            name_col = cols.get("name")
            mkt_col = cols.get("market")
            if code_col and name_col:
                out = pd.DataFrame(
                    {
                        "Code": df[code_col].astype(str).str.strip().str.zfill(6),
                        "Name": df[name_col].astype(str).str.strip(),
                        "Market": df[mkt_col].astype(str).str.strip() if mkt_col else "KRX",
                    }
                )
                out = out[out["Code"].str.len() == 6].drop_duplicates(subset=["Code"])
                return out.reset_index(drop=True)
    except Exception:
        pass
    return pd.DataFrame(FALLBACK_KR_STOCKS)


def _normalize_market(raw: str) -> str:
    m = (raw or "").strip().upper()
    if "KOSDAQ" in m or m == "KQ":
        return "KOSDAQ"
    if "KOSPI" in m or m in {"KS", "STK"}:
        return "KOSPI"
    return raw.strip() if raw else "KRX"


def _search_naver_stock_code(query: str) -> tuple[str, str, str] | None:
    q = (query or "").strip()
    if not q:
        return None
    try:
        resp = requests.get(
            "https://ac.stock.naver.com/ac",
            params={"q": q, "target": "stock"},
            headers=HEADERS,
            timeout=4,
        )
        resp.raise_for_status()
        items = resp.json().get("items") or []
        for it in items:
            code = str(it.get("code", "")).strip().upper()
            name = str(it.get("name", "")).strip()
            mkt = str(it.get("typeCode", "") or it.get("market", "")).strip()
            if len(code) == 6 and code.isalnum() and name:
                return code, name, _normalize_market(mkt)
    except Exception:
        pass
    return None


def _resolve_company(query: str, listing_df: pd.DataFrame) -> tuple[str, str, str] | None:
    q = (query or "").strip()
    if not q:
        return None
    if not listing_df.empty:
        exact_name = listing_df[listing_df["Name"] == q]
        if not exact_name.empty:
            r = exact_name.iloc[0]
            return str(r["Code"]), str(r["Name"]), _normalize_market(str(r["Market"]))
        exact_code = listing_df[listing_df["Code"] == q.zfill(6)]
        if not exact_code.empty:
            r = exact_code.iloc[0]
            return str(r["Code"]), str(r["Name"]), _normalize_market(str(r["Market"]))
        q_comp = re.sub(r"\s+", "", q).lower()
        comp_match = listing_df[
            listing_df["Name"].astype(str).apply(lambda x: re.sub(r"\s+", "", x).lower()) == q_comp
        ]
        if not comp_match.empty:
            r = comp_match.iloc[0]
            return str(r["Code"]), str(r["Name"]), _normalize_market(str(r["Market"]))
        partial = listing_df[listing_df["Name"].str.contains(q, case=False, na=False, regex=False)]
        if not partial.empty:
            r = partial.iloc[0]
            return str(r["Code"]), str(r["Name"]), _normalize_market(str(r["Market"]))

    naver_res = _search_naver_stock_code(q)
    if naver_res:
        return naver_res

    cleaned = q.split(".")[0].strip().upper()
    if len(cleaned) == 6 and cleaned.isalnum():
        return cleaned, q, "KRX"
    return None


@st.cache_data(ttl=1800, show_spinner=False)
def _fetch_ohlcv(code: str, market: str, days: int = 420) -> pd.DataFrame:
    """최근 일봉 OHLCV 데이터 조회 (FinanceDataReader 우선, yfinance 폴백)"""
    start_dt = (datetime.now(KST) - timedelta(days=days)).strftime("%Y-%m-%d")
    df = pd.DataFrame()
    try:
        import FinanceDataReader as fdr

        fdr_df = fdr.DataReader(code, start_dt)
        if isinstance(fdr_df, pd.DataFrame) and not fdr_df.empty and "Close" in fdr_df.columns:
            df = fdr_df.copy()
    except Exception:
        pass

    if df.empty:
        suffixes = [".KQ", ".KS"] if market == "KOSDAQ" else [".KS", ".KQ"]
        for sfx in suffixes:
            try:
                yf_df = yf.download(f"{code}{sfx}", period="18mo", auto_adjust=True, progress=False)
                if isinstance(yf_df, pd.DataFrame) and not yf_df.empty:
                    if isinstance(yf_df.columns, pd.MultiIndex):
                        yf_df.columns = yf_df.columns.get_level_values(0)
                    if "Close" in yf_df.columns:
                        df = yf_df.copy()
                        break
            except Exception:
                continue

    if df.empty or "Close" not in df.columns:
        return pd.DataFrame()

    df.index = pd.to_datetime(df.index)
    df = df.loc[~df.index.duplicated(keep="last")].sort_index()
    for col in ("Open", "High", "Low", "Close", "Volume"):
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
        else:
            df[col] = df["Close"] if col != "Volume" else 0.0
    df = df.dropna(subset=["Close"]).copy()
    df["Prev_Close"] = df["Close"].shift(1)
    df["Chg_Abs"] = df["Close"] - df["Prev_Close"]
    df["Chg_Pct"] = (df["Close"] / df["Prev_Close"] - 1.0) * 100.0
    df["Vol_MA20"] = df["Volume"].shift(1).rolling(20, min_periods=5).mean()
    df["Vol_Ratio"] = np.where(df["Vol_MA20"] > 0, df["Volume"] / df["Vol_MA20"], np.nan)

    # ATR(14) 및 일간 변동폭 대비 ATR 배수 계산
    tr1 = df["High"] - df["Low"]
    tr2 = (df["High"] - df["Prev_Close"]).abs()
    tr3 = (df["Low"] - df["Prev_Close"]).abs()
    df["TR"] = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    df["ATR14"] = df["TR"].rolling(14, min_periods=5).mean()
    df["ATR14_Prev"] = df["ATR14"].shift(1)
    df["ATR_Mult"] = np.where(
        (df["ATR14_Prev"].notna()) & (df["ATR14_Prev"] > 0),
        df["Chg_Abs"].abs() / df["ATR14_Prev"],
        np.nan,
    )
    df["Is_Spike"] = df["ATR_Mult"] >= 1.5
    df["Spike_Dir"] = np.where(
        df["Is_Spike"] & (df["Chg_Abs"] >= 0),
        "급등",
        np.where(df["Is_Spike"] & (df["Chg_Abs"] < 0), "급락", ""),
    )
    df["MA20"] = df["Close"].rolling(20, min_periods=5).mean()
    df["MA50"] = df["Close"].rolling(50, min_periods=10).mean()
    df["MA60"] = df["Close"].rolling(60, min_periods=15).mean()
    df["MA120"] = df["Close"].rolling(120, min_periods=30).mean()
    df["MA150"] = df["Close"].rolling(150, min_periods=30).mean()
    df["MA200"] = df["Close"].rolling(200, min_periods=40).mean()
    return df


def _compute_vol_ratio_4w(vol_s: pd.Series) -> pd.Series:
    """각 봉 거래량의 직전 4주(20거래일 기준, 없으면 직전 4봉) 평균 거래량 대비 배수를 계산합니다."""
    v_clean = pd.to_numeric(vol_s, errors="coerce").fillna(0.0)
    win_20 = v_clean.shift(1).rolling(window=20, min_periods=5).mean()
    win_4 = v_clean.shift(1).rolling(window=4, min_periods=1).mean()
    avg_prior = win_20.combine_first(win_4)
    ratio = np.where(avg_prior > 0, v_clean / avg_prior, 0.0)
    return pd.Series(ratio, index=v_clean.index, dtype=float)


def _find_most_recent_breakout(
    price_s: pd.Series,
    ma_s: pd.Series,
    vol_ratio_s: pd.Series,
    mrs_s: pd.Series,
    vol_mult: float = 2.0,
) -> dict:
    """02_search_naver.py 기준: 이평선 상향 돌파(prev<=ma, curr>=ma) + 4주 평균 거래량 대비 vol_mult배 이상"""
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


@st.cache_data(ttl=1800, show_spinner=False)
@st.cache_data(ttl=1800, show_spinner=False)
def _fetch_investor_flow_pykrx(
    code: str,
    start_date_str: str,
    end_date_str: str,
    on_mode: str = "순매수",
) -> tuple[pd.DataFrame, pd.DataFrame, str]:
    """
    pykrx 기반 외국인/기관 매매동향 조회:
    1. [기간합계] 투자자별 거래대금 (get_market_trading_value_by_investor)
    2. [일별추이] 일자별 투자자 거래대금 추이 (get_market_trading_value_by_date, detail=True)
    - pykrx 조회 실패 시 [12009] 브리지 또는 네이버 금융 frgn.naver 폴백
    """
    import os

    clean_code = (code or "").strip().zfill(6)
    start_ymd = re.sub(r"[^0-9]", "", str(start_date_str))[:8]
    end_ymd = re.sub(r"[^0-9]", "", str(end_date_str))[:8]

    df_total = pd.DataFrame()
    df_daily = pd.DataFrame()

    try:
        from pykrx import stock as pykrx_stock

        df_total = pykrx_stock.get_market_trading_value_by_investor(start_ymd, end_ymd, clean_code)
        df_daily = pykrx_stock.get_market_trading_value_by_date(
            start_ymd, end_ymd, clean_code, on=on_mode, detail=True
        )
        if isinstance(df_daily, pd.DataFrame) and not df_daily.empty:
            df_daily = df_daily.copy()
            df_daily.index = pd.to_datetime(df_daily.index)
            df_daily = df_daily.loc[~df_daily.index.duplicated(keep="last")].sort_index()

            # 4대 체크리스트 및 1단계 요약 호환 컬럼 매핑 (기관합계 / 외국인합계)
            inst_cols = [
                c for c in ["기관합계", "금융투자", "보험", "투신", "사모", "은행", "기타금융", "연기금등"]
                if c in df_daily.columns
            ]
            if "기관합계" in df_daily.columns:
                df_daily["Inst_Net"] = pd.to_numeric(df_daily["기관합계"], errors="coerce").fillna(0.0)
            elif inst_cols:
                df_daily["Inst_Net"] = df_daily[inst_cols].apply(pd.to_numeric, errors="coerce").fillna(0.0).sum(axis=1)
            else:
                df_daily["Inst_Net"] = 0.0

            frgn_cols = [c for c in ["외국인합계", "기타외국인"] if c in df_daily.columns]
            if "외국인합계" in df_daily.columns:
                df_daily["Frgn_Net"] = pd.to_numeric(df_daily["외국인합계"], errors="coerce").fillna(0.0)
            elif frgn_cols:
                df_daily["Frgn_Net"] = df_daily[frgn_cols].apply(pd.to_numeric, errors="coerce").fillna(0.0).sum(axis=1)
            else:
                df_daily["Frgn_Net"] = 0.0

            df_daily["Frgn_Ratio"] = "-"
            return df_total, df_daily, f"pykrx 투자자별 거래대금 (on={on_mode}, detail=True)"
    except Exception:
        pass

    # 폴백 1: [12009] 브리지 URL
    bridge_url = (os.getenv("KIWOOM_12009_URL") or "").strip()
    if bridge_url:
        try:
            resp = requests.get(
                bridge_url,
                params={"screen": "12009", "stk_cd": clean_code, "start": start_ymd, "end": end_ymd},
                timeout=5,
            )
            resp.raise_for_status()
            payload = resp.json()
            records = payload.get("data") if isinstance(payload, dict) else payload
            rows = []
            if isinstance(records, list):
                for rec in records:
                    dt_norm = re.sub(r"[^0-9]", "", str(rec.get("dt") or rec.get("date") or ""))
                    if len(dt_norm) == 8:
                        rows.append({
                            "Date": pd.to_datetime(dt_norm, format="%Y%m%d"),
                            "기관합계": float(rec.get("orgn_netprps") or 0),
                            "외국인합계": float(rec.get("frgnr_netprps") or 0),
                            "Inst_Net": float(rec.get("orgn_netprps") or 0),
                            "Frgn_Net": float(rec.get("frgnr_netprps") or 0),
                            "Frgn_Ratio": str(rec.get("frgnr_posesn_rt") or "-"),
                        })
            if rows:
                fb_daily = pd.DataFrame(rows).drop_duplicates(subset=["Date"]).sort_values("Date").set_index("Date")
                return pd.DataFrame(), fb_daily, "Kiwoom [12009] 브리지 폴백"
        except Exception:
            pass

    # 폴백 2: 네이버 금융 frgn.naver
    rows = []
    for p in range(1, 4):
        try:
            url = f"https://finance.naver.com/item/frgn.naver?code={clean_code}&page={p}"
            resp = requests.get(url, headers=HEADERS, timeout=5)
            resp.encoding = "euc-kr"
            tables = pd.read_html(resp.text)
            target_tbl = None
            for t in tables:
                cols_str = " ".join(str(c) for c in t.columns)
                if "날짜" in cols_str and ("기관" in cols_str or "외국인" in cols_str):
                    target_tbl = t
                    break
            if target_tbl is None:
                continue
            for _, r in target_tbl.dropna(how="all").iterrows():
                dt_raw = str(r.iloc[0]).strip()
                if not re.match(r"^\d{4}\.\d{2}\.\d{2}$", dt_raw):
                    continue
                def _to_num(v):
                    s = re.sub(r"[^0-9\-]", "", str(v))
                    return float(s) if s not in ("", "-") else 0.0
                inst_v = _to_num(r.iloc[5]) if len(r) > 5 else 0.0
                frgn_v = _to_num(r.iloc[6]) if len(r) > 6 else 0.0
                rows.append({
                    "Date": pd.to_datetime(dt_raw, format="%Y.%m.%d"),
                    "기관합계": inst_v,
                    "외국인합계": frgn_v,
                    "Inst_Net": inst_v,
                    "Frgn_Net": frgn_v,
                    "Frgn_Ratio": str(r.iloc[8]).strip() if len(r) > 8 else "-",
                })
        except Exception:
            continue
    if rows:
        fb_daily = pd.DataFrame(rows).drop_duplicates(subset=["Date"]).sort_values("Date").set_index("Date")
        return pd.DataFrame(), fb_daily, "폴백: 네이버 금융 투자자별 매매동향(frgn.naver)"

    return pd.DataFrame(), pd.DataFrame(), "투자자별 매매동향(데이터 없음)"


def _build_investor_excel_bytes(
    code: str,
    name: str,
    start_ymd: str,
    end_ymd: str,
    df_total_val: pd.DataFrame,
    df_daily_val: pd.DataFrame,
    df_daily_buy: pd.DataFrame,
) -> bytes:
    """pykrx 기간합계 및 일별추이 엑셀(xlsx) 바이트 생성"""
    from io import BytesIO

    buf = BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        if isinstance(df_total_val, pd.DataFrame) and not df_total_val.empty:
            df_total_val.to_excel(writer, sheet_name="기간합계_거래대금")
        else:
            pd.DataFrame({"안내": [f"{name}({code}) 기간합계 데이터 없음"]}).to_excel(writer, sheet_name="기간합계_거래대금", index=False)

        if isinstance(df_daily_val, pd.DataFrame) and not df_daily_val.empty:
            d_export = df_daily_val.drop(columns=["Inst_Net", "Frgn_Net", "Frgn_Ratio"], errors="ignore").copy()
            d_export.index = pd.to_datetime(d_export.index).strftime("%Y-%m-%d")
            d_export.to_excel(writer, sheet_name="일별추이_순매수")
        else:
            pd.DataFrame({"안내": [f"{name}({code}) 일별추이 데이터 없음"]}).to_excel(writer, sheet_name="일별추이_순매수", index=False)

        if isinstance(df_daily_buy, pd.DataFrame) and not df_daily_buy.empty:
            b_export = df_daily_buy.drop(columns=["Inst_Net", "Frgn_Net", "Frgn_Ratio"], errors="ignore").copy()
            b_export.index = pd.to_datetime(b_export.index).strftime("%Y-%m-%d")
            b_export.to_excel(writer, sheet_name="일별추이_매수")
    buf.seek(0)
    return buf.getvalue()


def _fetch_index_ohlcv(market: str, days: int = 420) -> pd.Series:
    """벤치마크 지수(KOSPI/KOSDAQ) 종가 조회 (FDR -> yfinance -> 네이버 fchart 폴백)"""
    sym_fdr = "KQ11" if market == "KOSDAQ" else "KS11"
    sym_yf = "^KQ11" if market == "KOSDAQ" else "^KS11"
    sym_naver = "KOSDAQ" if market == "KOSDAQ" else "KOSPI"
    start_dt = (datetime.now(KST) - timedelta(days=days)).strftime("%Y-%m-%d")
    try:
        import FinanceDataReader as fdr

        idf = fdr.DataReader(sym_fdr, start_dt)
        if isinstance(idf, pd.DataFrame) and not idf.empty and "Close" in idf.columns:
            idf.index = pd.to_datetime(idf.index)
            s = pd.to_numeric(idf["Close"], errors="coerce").dropna().sort_index()
            if not s.empty:
                return s
    except Exception:
        pass
    try:
        ydf = yf.download(sym_yf, period="18mo", auto_adjust=True, progress=False)
        if isinstance(ydf, pd.DataFrame) and not ydf.empty:
            if isinstance(ydf.columns, pd.MultiIndex):
                ydf.columns = ydf.columns.get_level_values(0)
            ydf.index = pd.to_datetime(ydf.index)
            s = pd.to_numeric(ydf["Close"], errors="coerce").dropna().sort_index()
            if not s.empty:
                return s
    except Exception:
        pass
    try:
        resp = requests.get(
            "https://api.finance.naver.com/siseJson.naver",
            params={
                "symbol": sym_naver,
                "requestType": "1",
                "startTime": start_dt.replace("-", ""),
                "endTime": datetime.now(KST).strftime("%Y%m%d"),
                "timeframe": "day",
            },
            headers=HEADERS,
            timeout=5,
        )
        txt = resp.text.strip().replace("'", '"')
        import json
        rows = json.loads(txt)
        recs = []
        for r in rows[1:]:
            if isinstance(r, list) and len(r) >= 5:
                dt_s = str(r[0]).strip()
                cl_v = r[4]
                if len(dt_s) == 8 and cl_v is not None:
                    recs.append((pd.to_datetime(dt_s, format="%Y%m%d"), float(cl_v)))
        if recs:
            idx_vals, close_vals = zip(*recs)
            return pd.Series(close_vals, index=pd.DatetimeIndex(idx_vals)).sort_index()
    except Exception:
        pass
    return pd.Series(dtype=float)


def _select_target_date(
    df: pd.DataFrame,
    user_date,
    show_surge: bool = True,
    show_drop: bool = False,
) -> tuple[pd.Timestamp, bool]:
    """
    날짜를 입력한 경우: 가장 가까운 거래일 반환
    날짜를 입력하지 않은 경우: 체크박스 선택(급등/급락)에 맞는 가장 최근 ATR(14) * 배수 이상 변곡점 반환
    """
    if user_date is not None:
        target_ts = pd.Timestamp(user_date)
        if target_ts in df.index:
            return target_ts, False
        idx_pos = df.index.searchsorted(target_ts, side="right") - 1
        idx_pos = max(0, min(len(df) - 1, idx_pos))
        return df.index[idx_pos], False

    allowed_dirs = []
    if show_surge:
        allowed_dirs.append("급등")
    if show_drop:
        allowed_dirs.append("급락")

    if allowed_dirs:
        spike_df = df[df["Is_Spike"].fillna(False) & df["Spike_Dir"].isin(allowed_dirs)]
    else:
        spike_df = df.iloc[0:0]

    if not spike_df.empty:
        return spike_df.index[-1], True

    if allowed_dirs:
        cand = df[df["Chg_Abs"] >= 0] if allowed_dirs == ["급등"] else (df[df["Chg_Abs"] < 0] if allowed_dirs == ["급락"] else df)
        valid_atr = cand["ATR_Mult"].dropna()
        if not valid_atr.empty:
            return valid_atr.idxmax(), True

    valid_atr = df["ATR_Mult"].dropna()
    if not valid_atr.empty:
        return valid_atr.idxmax(), True
    return df.index[-1], True


def _build_price_atr_chart(df: pd.DataFrame, target_ts: pd.Timestamp, name: str, code: str, idx_series: pd.Series | None = None, rs_window: int = 252) -> go.Figure:
    """가격 + 이동평균 + ATR*1.5 급등/급락 마커 + 거래량 + 맨스필드 RS 3단 차트"""
    work_df = df.copy()
    rs_series = pd.Series(0.0, index=work_df.index, dtype=float)
    if idx_series is not None and not idx_series.empty:
        aligned_idx = idx_series.reindex(work_df.index).ffill().bfill()
        valid_idx = aligned_idx.replace(0, np.nan)
        rp = (work_df["Close"] / valid_idx) * 100.0
        rp_clean = rp.dropna()
        if len(rp_clean) >= 5:
            win = max(5, min(rs_window, len(rp_clean)))
            min_p = max(5, min(20, win // 4))
            rp_ma = rp.rolling(window=win, min_periods=min_p).mean()
            calc_rs = ((rp / rp_ma.replace(0, np.nan)) - 1.0) * 100.0
            rs_series = calc_rs.fillna(0.0)
    else:
        # 지수 데이터가 비어있을 때 종가 기준 252일(또는 가용 기간) 이동평균 대비 상대강도 폴백
        close_s = work_df["Close"].astype(float)
        win = max(5, min(rs_window, len(close_s)))
        min_p = max(5, min(20, win // 4))
        ma_ref = close_s.rolling(window=win, min_periods=min_p).mean()
        calc_rs = ((close_s / ma_ref.replace(0, np.nan)) - 1.0) * 100.0
        rs_series = calc_rs.fillna(0.0)
    work_df["Mansfield_RS"] = rs_series

    # 최근 1년 (약 252거래일)
    one_year_cutoff = work_df.index.max() - pd.Timedelta(days=365)
    sub = work_df[work_df.index >= one_year_cutoff].copy()
    fig = make_subplots(
        rows=3,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.05,
        row_heights=[0.56, 0.22, 0.22],
    )

    fig.add_trace(
        go.Candlestick(
            x=sub.index,
            open=sub["Open"],
            high=sub["High"],
            low=sub["Low"],
            close=sub["Close"],
            name="일봉",
            increasing_line_color="#ef4444",
            decreasing_line_color="#3b82f6",
        ),
        row=1,
        col=1,
    )
    ma_configs = [
        ("MA20", "#f59e0b", "20일선", True),
        ("MA60", "#10b981", "60일선", "legendonly"),
        ("MA120", "#a855f7", "120일선", "legendonly"),
        ("MA200", "#38bdf8", "200일선", True),
    ]
    for col, color, label, vis_mode in ma_configs:
        if col in sub.columns:
            fig.add_trace(
                go.Scatter(
                    x=sub.index,
                    y=sub[col],
                    mode="lines",
                    name=label,
                    visible=vis_mode,
                    line=dict(color=color, width=1.6 if col == "MA200" else 1.4),
                ),
                row=1,
                col=1,
            )

    spikes = sub[sub["Is_Spike"].fillna(False)]
    if not spikes.empty:
        fig.add_trace(
            go.Scatter(
                x=spikes.index,
                y=spikes["High"] * 1.02,
                mode="markers",
                name="ATR×1.5 급등/급락",
                marker=dict(symbol="diamond", size=8, color="#facc15", line=dict(color="#0f172a", width=1)),
                hovertemplate="날짜: %{x|%Y-%m-%d}<br>등락: %{customdata[0]:+.2f}%<br>ATR배수: %{customdata[1]:.2f}x<extra></extra>",
                customdata=np.column_stack([spikes["Chg_Pct"].fillna(0.0), spikes["ATR_Mult"].fillna(0.0)]),
            ),
            row=1,
            col=1,
        )

    # 최근 돌파 (02_search_naver.py 기준: MA150 -> MA50 -> MA200 상향 돌파 + 4주 평균 거래량 2.0배 이상)
    s_close = sub["Close"].astype(float)
    s_vol_ratio_4w = _compute_vol_ratio_4w(sub["Volume"])
    s_mrs = sub["Mansfield_RS"].fillna(0.0).astype(float)
    brk_info: dict = {"has_recent_breakout": False}

    for ma_col, ma_lbl in [("MA150", "150일선"), ("MA50", "50일선"), ("MA200", "200일선")]:
        if ma_col in sub.columns and sub[ma_col].notna().any():
            found = _find_most_recent_breakout(s_close, sub[ma_col].astype(float), s_vol_ratio_4w, s_mrs, vol_mult=2.0)
            if found["has_recent_breakout"]:
                brk_info = {**found, "ref_ma_label": ma_lbl}
                break

    if brk_info.get("has_recent_breakout") and brk_info.get("latest_breakout_dt") is not None:
        brk_dt_val = pd.Timestamp(brk_info["latest_breakout_dt"])
        brk_px_val = float(brk_info["latest_breakout_price"])
        brk_d_str = str(brk_info["latest_breakout_date_str"])
        brk_mult_val = float(brk_info["breakout_vol_ratio"])
        brk_rs_val = float(brk_info["breakout_rs"])
        brk_ma_lbl = str(brk_info.get("ref_ma_label", "150일선"))
        brk_badge_text = f"최근돌파({brk_ma_lbl}): {brk_d_str}, {brk_mult_val:.2f}배, RS {brk_rs_val:+.2f}%"

        fig.add_trace(
            go.Scatter(
                x=[brk_dt_val],
                y=[brk_px_val],
                mode="markers",
                name=brk_badge_text,
                marker=dict(symbol="triangle-up", size=13, color="#facc15", line=dict(color="#0f172a", width=1.3)),
                hovertemplate=f"{brk_badge_text}<br>돌파 주가: %{{y:,.0f}}원<extra></extra>",
            ),
            row=1,
            col=1,
        )
        for xref_name, yref_name in [("x", "y domain"), ("x2", "y2 domain"), ("x3", "y3 domain")]:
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
            y=0.96,
            xref="x domain",
            yref="y domain",
            text=f"<b>{brk_badge_text}</b>",
            showarrow=False,
            xanchor="left",
            yanchor="top",
            bgcolor="#f59e0b",
            bordercolor="#fef08a",
            borderwidth=1,
            borderpad=5,
            font=dict(size=15, color="#0f172a"),
        )

    if target_ts in sub.index:
        fig.add_shape(
            type="line",
            x0=target_ts,
            x1=target_ts,
            y0=0,
            y1=1,
            xref="x",
            yref="paper",
            line=dict(color="#fbbf24", width=1.6, dash="dash"),
            layer="above",
        )

    vol_colors = ["#ef4444" if c >= o else "#3b82f6" for c, o in zip(sub["Close"], sub["Open"])]
    fig.add_trace(
        go.Bar(x=sub.index, y=sub["Volume"], name="거래량", marker_color=vol_colors, opacity=0.75),
        row=2,
        col=1,
    )
    if "Vol_MA20" in sub.columns:
        fig.add_trace(
            go.Scatter(
                x=sub.index,
                y=sub["Vol_MA20"],
                mode="lines",
                name="20일 평균 거래량",
                line=dict(color="#38bdf8", width=1.3, dash="dot"),
            ),
            row=2,
            col=1,
        )

    # 3단: 맨스필드 RS (Mansfield Relative Strength)
    if sub["Mansfield_RS"].notna().any():
        mrs = sub["Mansfield_RS"]
        pos_mrs = np.where(mrs >= 0, mrs, np.nan)
        neg_mrs = np.where(mrs < 0, mrs, np.nan)
        fig.add_trace(
            go.Scatter(
                x=sub.index,
                y=pos_mrs,
                mode="lines",
                name="맨스필드 RS (+)",
                line=dict(color="#10b981", width=1.6),
                fill="tozeroy",
                fillcolor="rgba(16, 185, 129, 0.20)",
                hovertemplate="날짜: %{x|%Y-%m-%d}<br>Mansfield RS: %{y:+.2f}<extra></extra>",
            ),
            row=3,
            col=1,
        )
        fig.add_trace(
            go.Scatter(
                x=sub.index,
                y=neg_mrs,
                mode="lines",
                name="맨스필드 RS (-)",
                line=dict(color="#ef4444", width=1.6),
                fill="tozeroy",
                fillcolor="rgba(239, 68, 68, 0.20)",
                hovertemplate="날짜: %{x|%Y-%m-%d}<br>Mansfield RS: %{y:+.2f}<extra></extra>",
            ),
            row=3,
            col=1,
        )
        fig.add_hline(y=0, line_width=1.0, line_dash="dash", line_color="#94a3b8", row=3, col=1)
    else:
        fig.add_annotation(
            text="지수 데이터 부족으로 맨스필드 RS를 계산할 수 없습니다.",
            xref="x3 domain", yref="y3 domain", x=0.5, y=0.5,
            showarrow=False, font=dict(color="#94a3b8", size=12),
        )

    fig.update_xaxes(tickformat="%Y-%m-%d", showticklabels=True, row=1, col=1)
    fig.update_xaxes(tickformat="%Y-%m-%d", showticklabels=True, row=2, col=1)
    fig.update_xaxes(tickformat="%Y-%m-%d", showticklabels=True, row=3, col=1)
    fig.update_yaxes(title_text="주가(원)", row=1, col=1)
    fig.update_yaxes(title_text="거래량", row=2, col=1)
    fig.update_yaxes(title_text="맨스필드 RS", row=3, col=1)

    fig.update_layout(
        template="plotly_dark",
        height=690,
        margin=dict(l=60, r=24, t=78, b=42),
        font=dict(size=15),
        title=dict(
            text=f"{name} ({code}) 일봉 & ATR×1.5 변곡점 · 맨스필드 RS 차트 (최근 1년, 기준일: {target_ts.strftime('%Y-%m-%d')})",
            font=dict(size=22),
        ),
        dragmode="pan",
        xaxis_rangeslider_visible=False,
        legend=dict(orientation="h", yanchor="bottom", y=1.01, xanchor="right", x=1.0, font=dict(size=15)),
    )
    return fig


@st.cache_data(ttl=1800, show_spinner=False)
def _fetch_naver_news_headlines(query: str, target_date_str: str, limit: int = 5) -> list[dict[str, str]]:
    """네이버 뉴스 검색 결과(제목, 출처, 날짜, 링크)를 파싱해 근거 자료로 활용"""
    items: list[dict[str, str]] = []
    try:
        resp = requests.get(
            "https://search.naver.com/search.naver",
            params={"where": "news", "query": f"{query} {target_date_str}", "sort": "1"},
            headers=HEADERS,
            timeout=5,
        )
        resp.raise_for_status()
        html = resp.text
        # news_tit 링크 및 제목 추출
        matches = re.findall(r'<a[^>]*class="[^"]*news_tit[^"]*"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', html, flags=re.S)
        for href, raw_title in matches[:limit]:
            title = re.sub(r"<[^>]+>", "", raw_title)
            title = re.sub(r"\s+", " ", title).strip()
            if title:
                items.append({"title": title, "url": href})
    except Exception:
        pass
    return items


@st.cache_data(ttl=1800, show_spinner=False)
def _fetch_naver_fundamentals_summary(code: str) -> dict[str, str]:
    """네이버 금융 종목 메인에서 PER/PBR/추정PER/배당수익률 등 핵심 수치 요약"""
    summary: dict[str, str] = {}
    try:
        url = f"https://finance.naver.com/item/main.naver?code={code}"
        resp = requests.get(url, headers=HEADERS, timeout=5)
        resp.encoding = "euc-kr"
        tables = pd.read_html(resp.text)
        for t in tables:
            txt = " ".join(str(c) for c in t.columns)
            if "PER" in txt or "PBR" in txt or "추정" in txt:
                for _, r in t.iterrows():
                    label = str(r.iloc[0]).strip()
                    if any(k in label for k in ["PER", "PBR", "추정PER", "배당수익률", "동일업종 PER"]):
                        val = " / ".join(str(x).strip() for x in r.iloc[1:] if pd.notna(x) and str(x).strip() != "nan")[:80]
                        if val:
                            summary[label] = val
    except Exception:
        pass
    return summary


def _build_stage_judgments(
    code: str,
    name: str,
    market: str,
    target_ts: pd.Timestamp,
    row: pd.Series,
    df: pd.DataFrame,
    flow_df: pd.DataFrame,
    df_total_val: pd.DataFrame,
    idx_series: pd.Series,
    news_items: list[dict[str, str]],
    fund_summary: dict[str, str],
) -> list[dict[str, str]]:
    """5단계 각각에 대해 수집된 데이터/뉴스 근거를 바탕으로 현재 판단을 정리"""
    target_date_str = target_ts.strftime("%Y-%m-%d")
    chg_pct = float(row["Chg_Pct"]) if pd.notna(row["Chg_Pct"]) else 0.0
    atr_mult = float(row["ATR_Mult"]) if pd.notna(row["ATR_Mult"]) else 0.0
    vol_ratio = float(row["Vol_Ratio"]) if pd.notna(row["Vol_Ratio"]) else 0.0
    latest = df.iloc[-1]

    # 1단계 판단
    f_sum = 0.0
    i_sum = 0.0
    if not flow_df.empty:
        win_flow = flow_df.loc[(flow_df.index >= target_ts - pd.Timedelta(days=14)) & (flow_df.index <= target_ts + pd.Timedelta(days=7))]
        if win_flow.empty:
            win_flow = flow_df.tail(10)
        f_sum = float(win_flow["Frgn_Net"].sum())
        i_sum = float(win_flow["Inst_Net"].sum())
    if f_sum > 0 and i_sum > 0 and vol_ratio >= 1.5:
        s1_verdict = "기관·외국인 쌍끌이 유입 — 추세 유효"
        s1_reason = f"기준일({target_date_str}) 거래량 {vol_ratio:.2f}배, ATR {atr_mult:.2f}배 변동과 함께 외국인({f_sum:+,.0f}원)·기관({i_sum:+,.0f}원) 동시 순매수가 확인되어 단기 노이즈보다 수급 기반 변곡점 가능성이 높습니다."
    elif f_sum > 0 or i_sum > 0:
        s1_verdict = "단독 수급 유입 — 지속성 확인 필요"
        s1_reason = f"외국인({f_sum:+,.0f}원)·기관({i_sum:+,.0f}원) 중 한 축만 유입되었습니다. 후속 3~5거래일 추가 순매수 전환 여부를 보며 비중을 조절해야 합니다."
    else:
        s1_verdict = "메이저 수급 약화/이탈 — 변동성·분산 주의"
        s1_reason = f"기준일 전후 외국인({f_sum:+,.0f}원)·기관({i_sum:+,.0f}원) 순매수가 약하거나 음수입니다. 고점 거래량 급증이라면 차익실현(분산) 가능성을 우선 점검하세요."

    # 2단계 판단
    if news_items:
        titles = " / ".join(n["title"] for n in news_items[:3])
        s2_verdict = "뉴스 키워드 포착 — 공시·리포트 정합성 검증"
        s2_reason = f"수집된 주요 헤드라인({titles}) 기준, 실제 DART 계약/CAPEX 공시 또는 목표주가 상향과 연결되는지 확인해야 합니다. 단순 테마성 기사만 있다면 선반영 소멸 위험이 큽니다."
    else:
        s2_verdict = "자동 수집 헤드라인 제한 — DART/컨센서스 직접 대조"
        s2_reason = f"{target_date_str} 전후 뉴스 본문/제목이 자동 파싱되지 않았으므로 DART 공시와 한경 컨센서스에서 계약 규모·증설·목표주가 변경 여부를 직접 확인 후 진입을 판단하세요."

    # 3단계 판단
    ma60 = float(latest["MA60"]) if pd.notna(latest["MA60"]) else float(latest["Close"])
    ma120 = float(latest["MA120"]) if pd.notna(latest["MA120"]) else float(latest["Close"])
    disp60 = (float(latest["Close"]) / ma60 - 1.0) * 100.0 if ma60 > 0 else 0.0
    disp120 = (float(latest["Close"]) / ma120 - 1.0) * 100.0 if ma120 > 0 else 0.0
    fund_txt = ", ".join(f"{k}: {v}" for k, v in list(fund_summary.items())[:3]) if fund_summary else "PER/PBR 지표 미수집"
    if disp120 >= 35.0 or disp60 >= 25.0:
        s3_verdict = "멀티플·이격 확장 — 실적 확인 전 추격 자제"
        s3_reason = f"60일선 {disp60:+.1f}%, 120일선 {disp120:+.1f}% 이격({fund_txt}). 기대감이 선반영된 구간이므로 다음 분기 EPS 상향이 찍히는지 확인 전에는 분할 접근이 유리합니다."
    elif disp120 <= -15.0:
        s3_verdict = "하단 이격 구간 — 실적 턴어라운드 시 재평가 여지"
        s3_reason = f"120일선 대비 {disp120:+.1f}% 수준({fund_txt}). 악재 소화 후 이익 추정치가 반등한다면 PER 리레이팅 여력이 있습니다."
    else:
        s3_verdict = "중립~초중반 밸류에이션 — EPS 추세 추적"
        s3_reason = f"60일선 {disp60:+.1f}%, 120일선 {disp120:+.1f}%({fund_txt}). 과열 극단은 아니므로 컨센서스 상향 지속 여부를 기준으로 보유/추가 여부를 결정하세요."

    # 4단계 판단
    if not idx_series.empty and target_ts in idx_series.index:
        idx_pos = idx_series.index.get_loc(target_ts)
        if isinstance(idx_pos, int) and idx_pos > 0:
            idx_chg = (float(idx_series.iloc[idx_pos]) / float(idx_series.iloc[idx_pos - 1]) - 1.0) * 100.0
            rel_diff = chg_pct - idx_chg
            if rel_diff >= 3.0:
                s4_verdict = "지수 대비 강한 상대강도 — 개별 모멘텀 우위"
                s4_reason = f"{market} 지수({idx_chg:+.2f}%) 대비 {rel_diff:+.2f}%p 초과수익을 기록했습니다. 동종업계가 함께 뛰는지 확인해 업황 동반 상승인지 개별 해자(독점/신제품)인지 구분하세요."
            elif rel_diff <= -3.0:
                s4_verdict = "지수 대비 열위 — 수급 소외/약세 점검"
                s4_reason = f"{market} 지수({idx_chg:+.2f}%) 대비 {rel_diff:+.2f}%p 부진했습니다. 섹터 내 대장주 대비 소외되고 있으므로 반등 시 리더십 회복 여부를 확인하세요."
            else:
                s4_verdict = "지수 동행 수준 — 업황 베타 점검"
                s4_reason = f"{market} 지수({idx_chg:+.2f}%)와 격차 {rel_diff:+.2f}%p로 시장/업황 흐름에 연동된 움직임입니다."
        else:
            s4_verdict = "상대강도 데이터 제한 — 피어 동반 등락 확인"
            s4_reason = "기준일 직전 지수 비교값이 부족해 동종업계 뉴스 링크로 경쟁사 동반 상승 여부를 확인해야 합니다."
    else:
        s4_verdict = "상대강도 데이터 제한 — 피어 동반 등락 확인"
        s4_reason = "지수 시계열 매칭이 제한되어 동종업계 경쟁사 주가/뉴스와 함께 비교 판단하세요."

    # 5단계 판단
    ret_60 = (float(latest["Close"]) / float(df["Close"].iloc[max(0, len(df) - 61)]) - 1.0) * 100.0
    if ret_60 >= 40.0 and len(news_items) >= 3:
        s5_verdict = "내러티브 확산 후기 — 과열·차익실현 경계"
        s5_reason = f"60거래일 누적 {ret_60:+.1f}%와 다수 뉴스 노출이 겹쳐 대중 인지도 상승 구간을 통과 중입니다. 신규 호재에도 윗꼬리가 길어지면 단기 정점 신호로 해석하세요."
    elif ret_60 >= 15.0:
        s5_verdict = "내러티브 전환 진행 — 후속 촉매 검증"
        s5_reason = f"60거래일 누적 {ret_60:+.1f}%로 스토리 전환이 진행 중입니다. 기존 업종명 대신 신성장 키워드가 반복 등장하는지 확인하며 손절/트레일링 기준을 두세요."
    else:
        s5_verdict = "초기 탐색 구간 — 선행 지표 확인"
        s5_reason = f"60거래일 누적 {ret_60:+.1f}%로 대중 과열 징후는 제한적입니다. 수주·수출·BSR 등 선행 지표가 실제 숫자로 이어지는지 지켜보는 단계입니다."

    return [
        {"단계": "1단계 (수급·변곡점)", "현재 판단": s1_verdict, "근거 기반 해석": s1_reason},
        {"단계": "2단계 (공시·리포트)", "현재 판단": s2_verdict, "근거 기반 해석": s2_reason},
        {"단계": "3단계 (EPS·PER)", "현재 판단": s3_verdict, "근거 기반 해석": s3_reason},
        {"단계": "4단계 (동종업계·상대강도)", "현재 판단": s4_verdict, "근거 기반 해석": s4_reason},
        {"단계": "5단계 (내러티브·온도차)", "현재 판단": s5_verdict, "근거 기반 해석": s5_reason},
    ]


def _evaluate_priced_in_checklist(
    df: pd.DataFrame,
    target_ts: pd.Timestamp,
    flow_df: pd.DataFrame,
) -> tuple[str, str, list[dict[str, str]]]:
    """'진행 중' vs '선반영(Priced-in)' 판별 4대 체크리스트 평가"""
    pos = df.index.get_loc(target_ts)
    if isinstance(pos, slice):
        pos = pos.stop - 1
    row = df.iloc[pos]
    latest = df.iloc[-1]

    after_df = df.iloc[pos + 1 :]
    chg_since = (float(latest["Close"]) / float(row["Close"]) - 1.0) * 100.0 if float(row["Close"]) > 0 else 0.0
    is_up_event = float(row["Chg_Pct"]) >= 0

    # 1. 뉴스 반응 (재료 소멸 테스트)
    day_range = float(row["High"] - row["Low"])
    upper_wick_ratio = float(row["High"] - max(row["Open"], row["Close"])) / day_range if day_range > 0 else 0.0
    if len(after_df) == 0:
        if upper_wick_ratio < 0.35 and is_up_event:
            c1_status = "진행 중 우세"
            c1_detail = f"당일 윗꼬리 비율이 {upper_wick_ratio * 100:.1f}%로 낮아 매수세가 종가까지 유지되었습니다."
        elif is_up_event:
            c1_status = "일부 선반영 (주의)"
            c1_detail = f"당일 윗꼬리 비율이 {upper_wick_ratio * 100:.1f}%로 높아 차익실현 매물(Sell on News) 여부를 관찰해야 합니다."
        else:
            c1_status = "하락 진행/관망"
            c1_detail = f"기준일이 하락일({row['Chg_Pct']:+.2f}%)로, 추가 악재 소화와 바닥 확인이 필요합니다."
    else:
        if is_up_event and chg_since >= -3.0:
            c1_status = "진행 중 우세"
            c1_detail = f"변곡점 이후 현재까지 {chg_since:+.2f}%로 급등분을 지키며 안착했습니다."
        elif is_up_event and chg_since < -3.0:
            c1_status = "선반영/재료 소멸 주의"
            c1_detail = f"변곡점 이후 {chg_since:+.2f}% 되돌림이 발생해 단기 재료 소멸 가능성이 있습니다."
        elif (not is_up_event) and chg_since >= 2.0:
            c1_status = "악재 선반영 후 반등"
            c1_detail = f"급락일 이후 {chg_since:+.2f}% 반등하며 악재가 상당 부분 선반영되었음을 시사합니다."
        else:
            c1_status = "하락 진행 중 주의"
            c1_detail = f"급락일 이후 {chg_since:+.2f}% 추가 약세로 하락 모멘텀이 잔존합니다."

    # 2. 내재 성장률 역산 (Reverse Valuation / 이격도 프록시)
    ma120 = float(latest["MA120"]) if pd.notna(latest["MA120"]) else float(latest["Close"])
    ma60 = float(latest["MA60"]) if pd.notna(latest["MA60"]) else float(latest["Close"])
    disp_120 = (float(latest["Close"]) / ma120 - 1.0) * 100.0 if ma120 > 0 else 0.0
    disp_60 = (float(latest["Close"]) / ma60 - 1.0) * 100.0 if ma60 > 0 else 0.0
    if disp_120 >= 35.0 or disp_60 >= 25.0:
        c2_status = "일부 선반영 (과열 주의)"
        c2_detail = (
            f"60일선 대비 {disp_60:+.1f}%, 120일선 대비 {disp_120:+.1f}% 이격. "
            "미래 기대감이 상당 부분 주가에 반영되었을 가능성이 높으니 FnGuide/DART에서 예상 PER·매출 비중을 꼭 대조하세요."
        )
    elif disp_120 <= -15.0:
        c2_status = "진행 중(저평가/바닥권)"
        c2_detail = f"120일선 대비 {disp_120:+.1f}%로 장기 평균 하단입니다. 실적 턴어라운드만 확인되면 재평가 여력이 큽니다."
    else:
        c2_status = "진행 중(중립~초중반)"
        c2_detail = (
            f"60일선 대비 {disp_60:+.1f}%, 120일선 대비 {disp_120:+.1f}%로 과도한 버블 구간은 아닙니다. "
            "신사업/수주가 컨센서스에 미반영인지 확인이 필요합니다."
        )

    # 3. 거래량과 수급의 질 (손바뀜 vs 분산)
    vol_ratio = float(row["Vol_Ratio"]) if pd.notna(row["Vol_Ratio"]) else 1.0
    frgn_sum = 0
    inst_sum = 0
    if not flow_df.empty:
        win = flow_df.loc[flow_df.index >= (target_ts - pd.Timedelta(days=10))]
        if not win.empty:
            frgn_sum = int(win["Frgn_Net"].sum())
            inst_sum = int(win["Inst_Net"].sum())
    if frgn_sum > 0 and inst_sum > 0:
        c3_status = "진행 중 우세 (쌍끌이)"
        c3_detail = (
            f"변곡점 전후 외국인({frgn_sum:+,.0f}원)·기관({inst_sum:+,.0f}원) 동시 순매수, 거래량 {vol_ratio:.2f}배. "
            "단순 테마가 아닌 펀더멘털 매집 신호가 강합니다."
        )
    elif frgn_sum > 0 or inst_sum > 0:
        c3_status = "진행 중/중립"
        c3_detail = (
            f"외국인({frgn_sum:+,.0f}원) 또는 기관({inst_sum:+,.0f}원) 중 한 주체 유입, 거래량 {vol_ratio:.2f}배. "
            "고점 대량 거래 후 정체(분산) 여부를 추가 확인하세요."
        )
    else:
        c3_status = "선반영/분산 주의"
        c3_detail = (
            f"기준일 거래량 {vol_ratio:.2f}배, 최근 외국인({frgn_sum:+,.0f}원)·기관({inst_sum:+,.0f}원) 수급이 약하거나 이탈 중입니다."
        )

    # 4. 증권가·대중 온도차 (내러티브 확산)
    ret_60 = (float(latest["Close"]) / float(df["Close"].iloc[max(0, len(df) - 61)]) - 1.0) * 100.0
    if ret_60 >= 40.0:
        c4_status = "초입 통과 (정점 주의)"
        c4_detail = (
            f"최근 60거래일 수익률 {ret_60:+.1f}%. 대형 증권사 리포트·커뮤니티에 스토리가 널리 퍼졌을 가능성이 높아 "
            "아래 뉴스·블로그 링크로 키워드 과열도를 확인하세요."
        )
    else:
        c4_status = "진행 중(초입~중반)"
        c4_detail = (
            f"최근 60거래일 수익률 {ret_60:+.1f}%. 아직 시장 대중의 관심이 극단에 도달하지 않았을 가능성이 있으며, "
            "스몰캡 리포트의 톤 변화와 신규 키워드 등장 여부를 체크하세요."
        )

    checklist = [
        {"판별 기준": "1. 뉴스 반응 (재료 소멸 테스트)", "진단": c1_status, "근거 및 체크 포인트": c1_detail},
        {"판별 기준": "2. 내재 성장률 역산 (멀티플/이격도)", "진단": c2_status, "근거 및 체크 포인트": c2_detail},
        {"판별 기준": "3. 거래량과 수급의 질 (손바뀜 vs 분산)", "진단": c3_status, "근거 및 체크 포인트": c3_detail},
        {"판별 기준": "4. 증권가·대중 온도차 (내러티브 확산)", "진단": c4_status, "근거 및 체크 포인트": c4_detail},
    ]

    prog_cnt = sum(1 for c in checklist if "진행 중" in c["진단"] or "반등" in c["진단"])
    priced_cnt = sum(1 for c in checklist if "선반영" in c["진단"] or "정점 주의" in c["진단"] or "하락 진행" in c["진단"])

    if prog_cnt >= 3:
        verdict = "진행 중 우세 (초입~중반)"
        summary = "수급·가격 유지력·추세 지표상 핵심 동인이 아직 진행 중일 가능성이 높습니다. 다음 분기 실적과 공시로 숫자가 찍히는지 추적하세요."
    elif priced_cnt >= 3:
        verdict = "선반영(Priced-in) / 고점·하락 주의"
        summary = "단기 기대감 반영 또는 수급 분산 신호가 다수 포착되었습니다. 호재 발표 시 윗꼬리(Sell on News) 여부를 반드시 확인하세요."
    else:
        verdict = "분기점 (일부 선반영 + 추가 검증 필요)"
        summary = "단기 리레이팅은 일부 반영되었으나, 실적(EPS) 증가로 2단계 상승을 이어갈지 갈림길에 있는 구간입니다."

    return verdict, summary, checklist


def render() -> None:
    st.markdown(
        """
        <style>
        html, body, [class*="css"], .stMarkdown, .stText, p, li, label, .stRadio label, .stCheckbox label {
            font-size: 21px !important;
        }
        [data-testid="stMetricValue"] {
            font-size: 36px !important;
        }
        [data-testid="stMetricLabel"] {
            font-size: 20px !important;
        }
        .stCaption, [data-testid="stCaptionContainer"] {
            font-size: 18px !important;
        }
        [data-testid="stDataFrame"] * {
            font-size: 18px !important;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )
    st.markdown("## 🔎 주가 확인 5단계 (기관투자자 급등/급락 원인 분석)")
    st.caption(
        "5단계 검증 프레임워크(변곡점/수급 → 공시/리포트 → EPS/PER → 동종업계 → 내러티브) 및 "
        "4대 체크리스트 기반 '진행 중 vs 선반영(Priced-in)' 자동 진단"
    )

    with st.container():
        c1, c2, c3, c4 = st.columns([4, 3, 2, 2])
        with c1:
            company_query = st.text_input(
                "기업명 또는 종목코드",
                value="디케이티",
                placeholder="예: 디케이티, 290550, 삼성전자",
                key="five_steps_company_input",
            )
        with c2:
            use_custom_date = st.checkbox("기준 날짜 직접 선택", value=False, key="five_steps_use_date")
            selected_date = None
            show_surge = True
            show_drop = False
            if use_custom_date:
                selected_date = st.date_input(
                    "분석 기준일",
                    value=datetime.now(KST).date(),
                    key="five_steps_date_input",
                )
            else:
                spike_mode = st.radio(
                    "변곡점 방향",
                    options=["급등", "급락", "모두"],
                    index=0,
                    horizontal=True,
                    key="five_steps_spike_mode",
                )
                show_surge = spike_mode in ("급등", "모두")
                show_drop = spike_mode in ("급락", "모두")
                st.caption("미입력 시 선택한 방향의 **ATR(14) × 배수 이상** 최근일 탐색")
        with c3:
            atr_mult_threshold = st.number_input(
                "급등/급락 ATR 배수",
                min_value=1.0,
                max_value=5.0,
                value=1.5,
                step=0.1,
                key="five_steps_atr_mult",
            )
        with c4:
            st.markdown("<div style='height: 26px;'></div>", unsafe_allow_html=True)
            st.button("🚀 5단계 분석 실행", type="primary", use_container_width=True, key="five_steps_run_btn")

    if not company_query.strip():
        st.info("기업명 또는 6자리 종목코드를 입력한 뒤 분석을 실행하세요.")
        return

    listing_df = _load_krx_listing()
    resolved = _resolve_company(company_query, listing_df)
    if resolved is None:
        st.error(f"`{company_query}`에 해당하는 상장기업을 찾지 못했습니다. 종목코드 6자리 또는 정확한 기업명을 입력해 주세요.")
        return

    code, name, market = resolved
    with st.spinner(f"{name}({code}) 시세·ATR·수급 데이터를 불러와 5단계 분석을 수행하는 중입니다..."):
        df = _fetch_ohlcv(code, market)
        if df.empty or len(df) < 20:
            st.error(f"{name}({code})의 시세 데이터를 충분히 불러오지 못했습니다.")
            return

        df["Is_Spike"] = df["ATR_Mult"] >= float(atr_mult_threshold)
        df["Spike_Dir"] = np.where(
            df["Is_Spike"] & (df["Chg_Abs"] >= 0),
            "급등",
            np.where(df["Is_Spike"] & (df["Chg_Abs"] < 0), "급락", ""),
        )

        target_ts, is_auto = _select_target_date(df, selected_date, show_surge=show_surge, show_drop=show_drop)
        pykrx_start_ymd = (target_ts - pd.Timedelta(days=25)).strftime("%Y%m%d")
        pykrx_end_ymd = min(datetime.now(KST).date(), (target_ts + pd.Timedelta(days=15)).date()).strftime("%Y%m%d")
        if pykrx_end_ymd < pykrx_start_ymd:
            pykrx_end_ymd = datetime.now(KST).strftime("%Y%m%d")
        df_total_val, flow_df, flow_source_label = _fetch_investor_flow_pykrx(
            code, pykrx_start_ymd, pykrx_end_ymd, on_mode="순매수"
        )
        df_daily_buy = pd.DataFrame()
        try:
            from pykrx import stock as pykrx_stock
            df_daily_buy = pykrx_stock.get_market_trading_value_by_date(
                pykrx_start_ymd, pykrx_end_ymd, code, on="매수", detail=True
            )
        except Exception:
            df_daily_buy = pd.DataFrame()
        idx_series = _fetch_index_ohlcv(market)
        news_items = _fetch_naver_news_headlines(name, target_ts.strftime('%Y-%m-%d'), limit=5)
        fund_summary = _fetch_naver_fundamentals_summary(code)

    target_date_str = target_ts.strftime("%Y-%m-%d")
    links = _build_source_links(code, name, target_date_str)
    row = df.loc[target_ts]
    if isinstance(row, pd.DataFrame):
        row = row.iloc[-1]

    chg_pct = float(row["Chg_Pct"]) if pd.notna(row["Chg_Pct"]) else 0.0
    atr_prev = float(row["ATR14_Prev"]) if pd.notna(row["ATR14_Prev"]) else 0.0
    atr_mult = float(row["ATR_Mult"]) if pd.notna(row["ATR_Mult"]) else 0.0
    vol_ratio = float(row["Vol_Ratio"]) if pd.notna(row["Vol_Ratio"]) else 0.0
    spike_label = "급등" if chg_pct >= 0 else "급락"

    st.markdown("---")
    m1, m2, m3, m4, m5 = st.columns(5)
    m1.metric("대상 기업", f"{name} ({code})", market)
    m2.metric("분석 기준일", target_date_str, f"자동(ATR×{atr_mult_threshold:.1f})" if is_auto else "사용자 지정")
    m3.metric(f"기준일 종가 ({spike_label})", f"{float(row['Close']):,.0f}원", f"{chg_pct:+.2f}%")
    m4.metric("직전 ATR(14) / 배수", f"{atr_prev:,.0f}원", f"{atr_mult:.2f} × ATR")
    m5.metric("20일 평균 대비 거래량", f"{vol_ratio:.2f}배", f"{int(row['Volume']):,}주")

    fig = _build_price_atr_chart(df, target_ts, name, code, idx_series=idx_series)
    st.plotly_chart(fig, use_container_width=True, config={"scrollZoom": True, "displayModeBar": True})

    allowed_dirs = (["급등"] if show_surge else []) + (["급락"] if show_drop else [])
    if allowed_dirs:
        recent_spikes = df[df["Is_Spike"].fillna(False) & df["Spike_Dir"].isin(allowed_dirs)].tail(8).sort_index(ascending=False)
    else:
        recent_spikes = df[df["Is_Spike"].fillna(False)].tail(8).sort_index(ascending=False)
    if not recent_spikes.empty:
        with st.expander(f"⚡ 최근 ATR×{atr_mult_threshold:.1f} 이상 급등/급락일 목록 (최대 8일)", expanded=False):
            sp_tbl = pd.DataFrame(
                {
                    "날짜": recent_spikes.index.strftime("%Y-%m-%d"),
                    "구분": recent_spikes["Spike_Dir"].values,
                    "종가(원)": recent_spikes["Close"].map(lambda x: f"{x:,.0f}").values,
                    "등락률(%)": recent_spikes["Chg_Pct"].map(lambda x: f"{x:+.2f}%").values,
                    "ATR 배수": recent_spikes["ATR_Mult"].map(lambda x: f"{x:.2f}x").values,
                    "거래량(20일비)": recent_spikes["Vol_Ratio"].map(lambda x: f"{x:.2f}배" if pd.notna(x) else "-").values,
                }
            )
            st.dataframe(sp_tbl, use_container_width=True, hide_index=True)

    st.markdown("---")
    st.markdown("### 📊 5단계 주가 급등/급락 원인 분석 결과")
    stage_judgments = _build_stage_judgments(
        code=code,
        name=name,
        market=market,
        target_ts=target_ts,
        row=row,
        df=df,
        flow_df=flow_df,
        df_total_val=df_total_val,
        idx_series=idx_series,
        news_items=news_items,
        fund_summary=fund_summary,
    )
    st.markdown("#### 🧠 단계별 현재 판단 요약 (수집 뉴스·수급·밸류에이션 근거)")
    st.dataframe(pd.DataFrame(stage_judgments), use_container_width=True, hide_index=True)

    if news_items:
        with st.expander("📰 자동 수집된 기준일 전후 뉴스 헤드라인 (근거 자료)", expanded=False):
            for n in news_items:
                st.markdown(f"- [{n['title']}]({n['url']})")

    if fund_summary:
        with st.expander("📌 자동 수집된 밸류에이션/재무 지표 (근거 자료)", expanded=False):
            st.dataframe(
                pd.DataFrame([{"항목": k, "값": v} for k, v in fund_summary.items()]),
                use_container_width=True,
                hide_index=True,
            )

    with st.expander("1단계: 수급과 타이밍의 '변곡점' 찾기 (When & Who)", expanded=True):
        st.markdown(
            f"- **변곡점 특정**: **{target_date_str}** ({spike_label} **{chg_pct:+.2f}%**, "
            f"직전 ATR(14) 대비 **{atr_mult:.2f}배**, 20일 평균 대비 거래량 **{vol_ratio:.2f}배**)"
        )
        if not flow_df.empty:
            win_flow = flow_df.loc[(flow_df.index >= target_ts - pd.Timedelta(days=14)) & (flow_df.index <= target_ts + pd.Timedelta(days=7))]
            if win_flow.empty:
                win_flow = flow_df.tail(10)
            f_sum = int(win_flow["Frgn_Net"].sum())
            i_sum = int(win_flow["Inst_Net"].sum())
            who_msg = (
                "외국인·기관 **동시 순매수(쌍끌이)** → 펀더멘털 변화 가능성 높음"
                if (f_sum > 0 and i_sum > 0)
                else ("외국인 또는 기관 **단독 순매수**" if (f_sum > 0 or i_sum > 0) else "메이저 수급 미흡/이탈 주의 (개인 테마성 여부 점검 필요)")
            )
            st.markdown(f"- **주체 확인 (기준일 전후)**: 외국인 **{f_sum:+,.0f}원**, 기관 **{i_sum:+,.0f}원** → {who_msg}")
            show_flow = win_flow.drop(columns=["Inst_Net", "Frgn_Net", "Frgn_Ratio"], errors="ignore").copy().sort_index(ascending=False)
            show_flow.index = pd.to_datetime(show_flow.index).strftime("%Y-%m-%d")
            st.dataframe(show_flow, use_container_width=True)

            if isinstance(df_total_val, pd.DataFrame) and not df_total_val.empty:
                st.markdown(f"**[기간합계] 투자자별 거래대금 ({pykrx_start_ymd} ~ {pykrx_end_ymd})**")
                st.dataframe(df_total_val, use_container_width=True)

            excel_bytes = _build_investor_excel_bytes(
                code=code,
                name=name,
                start_ymd=pykrx_start_ymd,
                end_ymd=pykrx_end_ymd,
                df_total_val=df_total_val,
                df_daily_val=flow_df,
                df_daily_buy=df_daily_buy,
            )
            st.download_button(
                label=f"📥 투자자별거래실적_{code}.xlsx 다운로드",
                data=excel_bytes,
                file_name=f"투자자별거래실적_{code}_{pykrx_start_ymd}_{pykrx_end_ymd}.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                key=f"download_investor_excel_{code}_{target_date_str}",
            )
        else:
            st.info(f"[{flow_source_label}] 자동 조회에 실패했습니다. 아래 출처 링크에서 직접 확인하세요.")
        st.markdown(
            f"**근거/출처** ({flow_source_label}): [키움 [12009] 파이썬 참고]({links['kiwoom_12009_search']}) | [네이버 금융 투자자별 매매동향]({links['naver_frgn']}) | "
            f"[네이버 종목 메인]({links['naver_item']}) | [TradingView 차트]({links['tradingview']})"
        )

    with st.expander("2단계: 공식 팩트 체크 - 공시와 리포트 (Fact Check)", expanded=True):
        st.markdown(
            f"- **DART(전자공시) 점검 포인트**: 기준일({target_date_str}) 전후 1~2주 내 "
            "매출 대비 10% 이상 단일판매·공급계약, 수주잔고 급증/가동률 80~90% 이상 증설(CAPEX), 5% 이상 지분 변동 공시 여부\n"
            "- **증권사 리포트 톤 변화**: 목표주가 연속 상향 또는 신규 커버리지(Initiation) 리포트 발간 여부 확인"
        )
        st.markdown(
            f"**근거/출처**: [DART 전자공시 검색 ({name})]({links['dart_search']}) | "
            f"[한경 컨센서스 리포트]({links['hankyung_consensus']}) | "
            f"[증권사 리포트 뉴스 검색]({links['naver_news_report']})"
        )

    with st.expander("3단계: 숫자의 변화 분해 - 이익(EPS) vs 멀티플(PER) (Math)", expanded=True):
        ma20_v = float(row["MA20"]) if pd.notna(row["MA20"]) else float(row["Close"])
        ma60_v = float(row["MA60"]) if pd.notna(row["MA60"]) else float(row["Close"])
        ma120_v = float(row["MA120"]) if pd.notna(row["MA120"]) else float(row["Close"])
        st.markdown(
            "- **핵심 공식**: `주가(Price) = 주당순이익(EPS) × 주가수익비율(PER)`\n"
            f"- **가격 위치(추세/리레이팅 참고)**: 기준일 종가 대비 20일선 `{(float(row['Close'])/ma20_v-1)*100:+.2f}%` | "
            f"60일선 `{(float(row['Close'])/ma60_v-1)*100:+.2f}%` | 120일선 `{(float(row['Close'])/ma120_v-1)*100:+.2f}%`\n"
            "- **판별 포인트**: 매출·영업이익 컨센서스가 최근 3~6개월 우상향했는지(실적 주도 EPS 상승), "
            "이익은 그대로인데 주가만 뛰었는지(산업 재정의 PER 리레이팅) 아래 FnGuide에서 확인하세요."
        )
        st.markdown(
            f"**근거/출처**: [FnGuide 기업분석 (실적/컨센서스/PER)]({links['fnguide']}) | "
            f"[네이버 종목 금융정보]({links['naver_item']})"
        )

    with st.expander("4단계: 동종업계 및 밸류체인 비교 (Peer & Sector Check)", expanded=True):
        if not idx_series.empty and target_ts in idx_series.index:
            idx_pos = idx_series.index.get_loc(target_ts)
            if isinstance(idx_pos, int) and idx_pos > 0:
                idx_chg = (float(idx_series.iloc[idx_pos]) / float(idx_series.iloc[idx_pos - 1]) - 1.0) * 100.0
                rel_diff = chg_pct - idx_chg
                st.markdown(
                    f"- **시장 지수({market}) 대비 초과수익률**: 기준일 {market} `{idx_chg:+.2f}%` vs "
                    f"{name} `{chg_pct:+.2f}%` (상대강도 차이 **`{rel_diff:+.2f}%p`**)\n"
                    "- 지수/경쟁사가 함께 올랐다면 매크로·업황 사이클, **나 홀로 상승**이라면 독점 해자·신제품·M&A 등 개별 재료 가능성을 점검합니다."
                )
            else:
                st.markdown("- 지수 대비 상대 비교 데이터가 부족하여 아래 검색 링크로 동종업계 동반 상승 여부를 확인하세요.")
        else:
            st.markdown("- 지수 대비 상대 비교 데이터가 부족하여 아래 검색 링크로 동종업계 동반 상승 여부를 확인하세요.")
        st.markdown(
            f"**근거/출처**: [동종업계·경쟁사 뉴스 검색]({links['peer_search']}) | "
            f"[기준일({target_date_str}) 전후 뉴스]({links['naver_news_date']})"
        )

    with st.expander("5단계: 시장의 내러티브 확인 - 뉴스와 커뮤니티의 온도차 (Narrative)", expanded=True):
        st.markdown(
            "- **키워드 변화 추적**: 기존 산업군 키워드에서 새로운 고멀티플 키워드(예: AI, 로봇, ESS, 전장 등)로 "
            "뉴스/블로그/커뮤니티의 연관 검색어가 이동하고 있는지 확인합니다.\n"
            "- **선행/대체 데이터**: 수출입 데이터, 아마존 판매 순위(BSR), 업계 동향 등 숫자가 찍히기 전 선행 신호를 점검합니다."
        )
        st.markdown(
            f"**근거/출처**: [네이버 뉴스 ({target_date_str})]({links['naver_news_date']}) | "
            f"[Google 뉴스 검색]({links['google_news']}) | "
            f"[네이버 블로그 키워드 검색]({links['naver_blog']})"
        )

    st.markdown("---")
    verdict, verdict_summary, checklist = _evaluate_priced_in_checklist(df, target_ts, flow_df)
    st.markdown(f"### 🏁 최종 진단: **{verdict}**")
    st.info(verdict_summary)

    st.markdown("#### '진행 중' vs '선반영(Priced-in)' 판별 4대 체크리스트")
    st.dataframe(pd.DataFrame(checklist), use_container_width=True, hide_index=True)

    st.markdown(
        "**참고 및 출처 바로가기**: "
        f"[DART]({links['dart_search']}) · "
        f"[FnGuide]({links['fnguide']}) · "
        f"[한경 컨센서스]({links['hankyung_consensus']}) · "
        f"[네이버 매매동향]({links['naver_frgn']}) · "
        f"[Google 뉴스]({links['google_news']})"
    )
