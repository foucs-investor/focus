from datetime import datetime, timedelta
import io
import json
import os
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import requests
import streamlit as st

try:
    import yfinance as yf
    HAS_YFINANCE = True
except Exception:
    HAS_YFINANCE = False

try:
    from pykrx import stock as krx_stock
    HAS_PYKRX = True
except Exception:
    HAS_PYKRX = False

# ==============================================================================
# 1. 메뉴명 및 기본 설정
# ==============================================================================
MENU_NAME = "시장분석(장기)"
KST = ZoneInfo("Asia/Seoul")
BASE_AD_VALUE = 1000
ALL_STOCKS_JSON_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets", "all_stocks.json")

KIWOOM_ENDPOINTS = {
    "real": "https://api.kiwoom.com",
    "demo": "https://mockapi.kiwoom.com",
}


def _get_secret(key: str, default: str = "") -> str:
    try:
        if hasattr(st, "secrets") and key in st.secrets:
            val = str(st.secrets[key]).strip()
            if val:
                return val
    except Exception:
        pass
    return str(os.environ.get(key, default)).strip()


def _resolve_kiwoom_credentials(mode: str = "real") -> tuple[str, str, str]:
    """
    Kiwoom-Securities/Kiwoom-REST-API 규칙에 맞춰 환경별(real/demo) base_url, app_key, app_secret을 반환합니다.
    """
    mode_norm = "demo" if str(mode).lower() in ("demo", "mock", "모의") else "real"
    base_url = _get_secret("KIWOOM_BASE_URL", KIWOOM_ENDPOINTS[mode_norm])

    if mode_norm == "demo":
        app_key = (
            _get_secret("APP_KEY_MOCK")
            or _get_secret("KIWOOM_APP_KEY_MOCK")
            or _get_secret("KIWOOM_APP_KEY")
        )
        app_secret = (
            _get_secret("APP_SECRET_MOCK")
            or _get_secret("KIWOOM_APP_SECRET_MOCK")
            or _get_secret("KIWOOM_APP_SECRET")
        )
    else:
        app_key = _get_secret("APP_KEY") or _get_secret("KIWOOM_APP_KEY")
        app_secret = _get_secret("APP_SECRET") or _get_secret("KIWOOM_APP_SECRET")

    return base_url.rstrip("/"), app_key, app_secret


# ==============================================================================
# 2. 지수 조회 함수 (보조 폴백: yfinance / pykrx)
# ==============================================================================
@st.cache_data(ttl=3600 * 6, show_spinner=False)
def _fetch_index_series_yf(start_str: str, end_str: str, market: str) -> pd.Series:
    """yfinance로 KOSPI(^KS11) / KOSDAQ(^KQ11) 지수 일별 종가를 조회합니다."""
    if not HAS_YFINANCE:
        return pd.Series(dtype=float)
    try:
        sym = "^KQ11" if market == "KOSDAQ" else "^KS11"
        s_dt = datetime.strptime(start_str, "%Y%m%d")
        e_dt = datetime.strptime(end_str, "%Y%m%d") + timedelta(days=1)
        hist = yf.download(
            sym,
            start=s_dt.strftime("%Y-%m-%d"),
            end=e_dt.strftime("%Y-%m-%d"),
            progress=False,
            auto_adjust=False,
        )
        if hist is not None and not hist.empty and "Close" in hist.columns:
            if isinstance(hist.columns, pd.MultiIndex):
                hist.columns = hist.columns.get_level_values(0)
            s = pd.to_numeric(hist["Close"], errors="coerce").dropna()
            s.index = pd.to_datetime(s.index).tz_localize(None)
            return s.sort_index()
    except Exception:
        pass
    return pd.Series(dtype=float)


@st.cache_data(ttl=3600 * 6, show_spinner=False)
def _fetch_index_series_krx(start_str: str, end_str: str, market: str) -> pd.Series:
    """pykrx로 KOSPI(1001) / KOSDAQ(2001) 지수 일별 종가를 조회합니다."""
    if not HAS_PYKRX:
        return pd.Series(dtype=float)
    try:
        idx_code = "2001" if market == "KOSDAQ" else "1001"
        df_idx = krx_stock.get_index_ohlcv(start_str, end_str, idx_code)
        if df_idx is not None and not df_idx.empty and "종가" in df_idx.columns:
            s = pd.to_numeric(df_idx["종가"], errors="coerce").dropna()
            s.index = pd.to_datetime(s.index)
            return s.sort_index()
    except Exception:
        pass
    return pd.Series(dtype=float)


# ==============================================================================
# 3. Kiwoom-REST-API 인증/조회 + pykrx 자동 폴백
# ==============================================================================
@st.cache_data(ttl=3600 * 12, show_spinner=False)
def _issue_kiwoom_token(base_url: str, app_key: str, app_secret: str) -> tuple[str, str]:
    """키움 REST API 공식 토큰 발급 (/oauth2/token, au10001 호환)."""
    if not (app_key and app_secret):
        return "", "APP_KEY / APP_SECRET 미설정"

    url = f"{base_url}/oauth2/token"
    headers = {"Content-Type": "application/json;charset=UTF-8"}
    payload = {
        "grant_type": "client_credentials",
        "appkey": app_key,
        "secretkey": app_secret,
    }
    try:
        resp = requests.post(url, json=payload, headers=headers, timeout=15)
        if resp.status_code != 200:
            return "", f"토큰 발급 실패 (HTTP {resp.status_code}): {resp.text[:140]}"
        data = resp.json()
        token = data.get("token") or data.get("access_token") or ""
        if not token:
            return "", f"토큰 필드 누락: {list(data.keys()) if isinstance(data, dict) else type(data).__name__}"
        return str(token).strip(), "OK"
    except Exception as e:
        return "", f"토큰 발급 예외: {e}"


def _extract_rows_from_kiwoom_payload(payload) -> list[dict]:
    """Kiwoom-REST-API 응답에서 행 목록을 추출합니다."""
    if isinstance(payload, list):
        return [r for r in payload if isinstance(r, dict)]
    if not isinstance(payload, dict):
        return []

    for key in (
        "inds_cur_prc_tm",
        "inds_cur_prc_daly",
        "inds_all_cur_prc",
        "output",
        "output1",
        "output2",
        "data",
        "items",
        "rows",
        "list",
    ):
        val = payload.get(key)
        if isinstance(val, list) and val and isinstance(val[0], dict):
            return val
        if isinstance(val, dict):
            rows = _extract_rows_from_kiwoom_payload(val)
            if rows:
                return rows
    return []


def _normalize_breadth_df(
    raw_df: pd.DataFrame,
    market: str,
    start_dt: datetime,
    end_dt: datetime,
    base_value: int,
) -> pd.DataFrame:
    """키움 REST API / pykrx / 업로드 원본 DataFrame을 표준 컬럼으로 정규화하고 누적 AD 추이를 계산합니다."""
    if raw_df is None or raw_df.empty:
        return pd.DataFrame()

    df = raw_df.copy()
    col_map: dict[str, str] = {}
    for c in df.columns:
        cn = str(c).strip().replace(" ", "").lower()
        if any(k in cn for k in ["일자", "날짜", "dt", "date", "bas_dt", "stnd_date", "cur_dt"]):
            col_map["Date"] = c
        elif any(k in cn for k in ["상승", "adv", "up", "rise", "prdy_vrss_sign_up", "rising"]):
            if "상한" not in cn:
                col_map["ADV"] = c
        elif any(k in cn for k in ["하락", "dec", "down", "fall", "falling"]):
            if "하한" not in cn:
                col_map["DEC"] = c
        elif any(k in cn for k in ["보합", "unch", "flat", "steady"]):
            col_map["UNCH"] = c
        elif any(k in cn for k in ["지수", "현재가", "종가", "index", "close", "cur_prc"]):
            col_map["INDEX"] = c

    if "Date" not in col_map or "ADV" not in col_map or "DEC" not in col_map:
        return pd.DataFrame()

    out = pd.DataFrame()
    out["Date"] = pd.to_datetime(
        df[col_map["Date"]].astype(str).str.replace(".", "-", regex=False).str.replace("/", "-", regex=False),
        errors="coerce",
    )
    out["ADV"] = pd.to_numeric(
        df[col_map["ADV"]].astype(str).str.replace(",", "", regex=False).str.replace("+", "", regex=False),
        errors="coerce",
    )
    out["DEC"] = pd.to_numeric(
        df[col_map["DEC"]].astype(str).str.replace(",", "", regex=False).str.replace("-", "", regex=False),
        errors="coerce",
    )
    if "UNCH" in col_map:
        out["UNCH"] = pd.to_numeric(
            df[col_map["UNCH"]].astype(str).str.replace(",", "", regex=False),
            errors="coerce",
        ).fillna(0)
    else:
        out["UNCH"] = 0

    if "INDEX" in col_map:
        out["INDEX"] = pd.to_numeric(
            df[col_map["INDEX"]].astype(str).str.replace(",", "", regex=False).str.replace("+", "", regex=False).str.replace("-", "", regex=False),
            errors="coerce",
        )
    else:
        out["INDEX"] = np.nan

    out = out.dropna(subset=["Date", "ADV", "DEC"])
    out = out[(out["Date"] >= pd.Timestamp(start_dt)) & (out["Date"] <= pd.Timestamp(end_dt))]
    if out.empty:
        return pd.DataFrame()

    out = out.drop_duplicates("Date").set_index("Date").sort_index()
    out["TOTAL"] = out["ADV"] + out["DEC"] + out["UNCH"]

    if out["INDEX"].isna().all():
        bench_s = _fetch_index_series_krx(start_dt.strftime("%Y%m%d"), end_dt.strftime("%Y%m%d"), market)
        if bench_s.empty:
            bench_s = _fetch_index_series_yf(start_dt.strftime("%Y%m%d"), end_dt.strftime("%Y%m%d"), market)
        if not bench_s.empty:
            out["INDEX"] = bench_s.reindex(out.index).ffill()

    out["NET_AD"] = out["ADV"] - out["DEC"]
    out["AD_CUM_INDEX"] = base_value + out["NET_AD"].cumsum()
    out["ADV_PCT"] = np.where(out["TOTAL"] > 0, (out["ADV"] / out["TOTAL"]) * 100.0, 0.0)
    out["DEC_PCT"] = np.where(out["TOTAL"] > 0, (out["DEC"] / out["TOTAL"]) * 100.0, 0.0)
    out["ADR_20"] = (
        out["ADV"].rolling(20, min_periods=5).sum()
        / out["DEC"].rolling(20, min_periods=5).sum().replace(0, np.nan)
    ) * 100.0
    return out


def _fetch_kiwoom_rest_sect(
    base_url: str,
    token: str,
    api_id: str,
    market: str,
    base_dt_str: str,
) -> tuple[pd.DataFrame, str]:
    """Kiwoom-REST-API 공식 업종 엔드포인트(/api/dostk/sect) 호출."""
    mrkt_tp = "001" if market == "KOSPI" else "101"
    url = f"{base_url}/api/dostk/sect"
    headers = {
        "Content-Type": "application/json;charset=UTF-8",
        "authorization": f"Bearer {token}",
        "api-id": api_id,
    }
    body = {
        "mrkt_tp": mrkt_tp,
        "inds_cd": mrkt_tp,
        "base_dt": base_dt_str,
    }
    try:
        resp = requests.post(url, json=body, headers=headers, timeout=15)
        if resp.status_code != 200:
            return pd.DataFrame(), f"{api_id} HTTP {resp.status_code}: {resp.text[:140]}"
        data = resp.json()
        if isinstance(data, dict) and str(data.get("return_code", "0")) not in ("0", "", "None"):
            return pd.DataFrame(), f"{api_id} return_code={data.get('return_code')} ({data.get('return_msg', '')})"
        rows = _extract_rows_from_kiwoom_payload(data)
        if not rows:
            keys = list(data.keys()) if isinstance(data, dict) else type(data).__name__
            return pd.DataFrame(), f"{api_id} 응답 행 없음 (keys={keys})"
        return pd.DataFrame(rows), f"Kiwoom REST ({api_id}) 조회 성공"
    except Exception as e:
        return pd.DataFrame(), f"{api_id} 호출 예외: {e}"


@st.cache_data(ttl=3600 * 6, show_spinner=False)
def _fetch_pykrx_breadth_fallback(start_str: str, end_str: str, market: str, base_value: int) -> pd.DataFrame:
    """키움 키 미설정 시 pykrx 전종목 등락률 기준으로 일별 상승/하락/보합 종목수를 집계합니다."""
    if not HAS_PYKRX:
        return pd.DataFrame()
    idx_s = _fetch_index_series_krx(start_str, end_str, market)
    if idx_s.empty:
        return pd.DataFrame()

    rows: list[dict] = []
    for dt in idx_s.index:
        d_str = dt.strftime("%Y%m%d")
        try:
            df_day = krx_stock.get_market_ohlcv_by_ticker(d_str, market=market)
            if df_day is None or df_day.empty or "등락률" not in df_day.columns:
                continue
            chg = pd.to_numeric(df_day["등락률"], errors="coerce").dropna()
            if chg.empty:
                continue
            adv = int((chg > 0).sum())
            dec = int((chg < 0).sum())
            unch = int((chg == 0).sum())
            rows.append({
                "Date": dt,
                "ADV": adv,
                "DEC": dec,
                "UNCH": unch,
                "INDEX": float(idx_s.loc[dt]),
            })
        except Exception:
            continue

    if not rows:
        return pd.DataFrame()

    raw = pd.DataFrame(rows)
    s_dt = datetime.strptime(start_str, "%Y%m%d")
    e_dt = datetime.strptime(end_str, "%Y%m%d")
    return _normalize_breadth_df(raw, market, s_dt, e_dt, base_value)



def _resolve_all_stocks_json_path() -> str:
    """./assets/all_stocks.json 경로를 탐색합니다."""
    candidates = [
        ALL_STOCKS_JSON_PATH,
        os.path.join(os.getcwd(), "assets", "all_stocks.json"),
        "assets/all_stocks.json",
    ]
    for p in candidates:
        if p and os.path.exists(p):
            return p
    return candidates[0]


@st.cache_data(ttl=3600 * 6, show_spinner=False)
def _load_all_stocks_json(json_path: str) -> list[dict]:
    """assets/all_stocks.json 파일을 읽어 종목/일별 레코드 리스트로 반환합니다."""
    if not json_path or not os.path.exists(json_path):
        return []
    try:
        with open(json_path, "r", encoding="utf-8-sig") as f:
            payload = json.load(f)
    except Exception:
        return []

    if isinstance(payload, list):
        return [r for r in payload if isinstance(r, dict)]
    if isinstance(payload, dict):
        for key in ("stocks", "items", "data", "rows", "records", "list"):
            val = payload.get(key)
            if isinstance(val, list):
                return [r for r in val if isinstance(r, dict)]
        # 날짜별 딕셔너리 형태 {"2026-10-01": [...]} 지원
        flattened: list[dict] = []
        for k, v in payload.items():
            if isinstance(v, list):
                for item in v:
                    if isinstance(item, dict):
                        row = dict(item)
                        row.setdefault("date", k)
                        flattened.append(row)
        return flattened
    return []


def _infer_market_from_row(row: dict) -> str:
    raw = str(
        row.get("market")
        or row.get("mrkt")
        or row.get("시장")
        or row.get("시장구분")
        or row.get("exchange")
        or ""
    ).upper()
    if "KQ" in raw or "KOSDAQ" in raw or "코스닥" in raw or raw == "101":
        return "KOSDAQ"
    if "KS" in raw or "KOSPI" in raw or "코스피" in raw or raw == "001" or "STK" in raw:
        return "KOSPI"
    return ""


def _fetch_json_breadth_fallback(
    start_dt: datetime,
    end_dt: datetime,
    market: str,
    base_value: int,
    json_path: str,
) -> pd.DataFrame:
    """
    ./assets/all_stocks.json에서 시장별(KOSPI/KOSDAQ) 상승/하락/보합 종목수를 집계해
    누적 AD 추이 DataFrame을 생성합니다.
    """
    records = _load_all_stocks_json(json_path)
    if not records:
        return pd.DataFrame()

    df = pd.DataFrame(records)
    if df.empty:
        return pd.DataFrame()

    # 케이스 A: 이미 일별 집계(Date + ADV + DEC) 형태인 경우
    norm_direct = _normalize_breadth_df(df, market, start_dt, end_dt, base_value)
    if not norm_direct.empty:
        return norm_direct

    # 케이스 B: 종목별/일별 레코드 형태인 경우
    col_map: dict[str, str] = {}
    for c in df.columns:
        cn = str(c).strip().replace(" ", "").lower()
        if any(k in cn for k in ["date", "dt", "날짜", "일자", "bas_dt", "stnd_date"]):
            col_map.setdefault("date", c)
        elif any(k in cn for k in ["market", "mrkt", "시장", "시장구분", "exchange"]):
            col_map.setdefault("market", c)
        elif any(k in cn for k in ["chg_rate", "change_rate", "등락률", "fluctuation", "prdy_ctrt", "pct_change"]):
            col_map.setdefault("chg", c)
        elif any(k in cn for k in ["change", "diff", "전일대비", "대비", "prdy_vrss"]):
            col_map.setdefault("diff", c)
        elif any(k in cn for k in ["close", "종가", "cur_prc", "현재가"]):
            col_map.setdefault("close", c)

    if "date" not in col_map:
        return pd.DataFrame()

    work = df.copy()
    if "market" in col_map:
        inferred = work.apply(lambda r: _infer_market_from_row({col_map["market"]: r[col_map["market"]]}), axis=1)
        work = work[inferred == market.upper()].copy()
    if work.empty:
        return pd.DataFrame()

    work["_dt"] = pd.to_datetime(
        work[col_map["date"]].astype(str).str.replace(".", "-", regex=False).str.replace("/", "-", regex=False),
        errors="coerce",
    )
    work = work.dropna(subset=["_dt"])
    work = work[(work["_dt"] >= pd.Timestamp(start_dt)) & (work["_dt"] <= pd.Timestamp(end_dt))]
    if work.empty:
        return pd.DataFrame()

    if "chg" in col_map:
        metric = pd.to_numeric(work[col_map["chg"]].astype(str).str.replace(",", "", regex=False).str.replace("%", "", regex=False), errors="coerce")
    elif "diff" in col_map:
        metric = pd.to_numeric(work[col_map["diff"]].astype(str).str.replace(",", "", regex=False), errors="coerce")
    else:
        return pd.DataFrame()

    work["_metric"] = metric
    work = work.dropna(subset=["_metric"])
    if work.empty:
        return pd.DataFrame()

    grouped = work.groupby("_dt")["_metric"].agg(
        ADV=lambda s: int((s > 0).sum()),
        DEC=lambda s: int((s < 0).sum()),
        UNCH=lambda s: int((s == 0).sum()),
    ).reset_index().rename(columns={"_dt": "Date"})

    return _normalize_breadth_df(grouped, market, start_dt, end_dt, base_value)


def fetch_market_breadth_kiwoom_sdk(
    start_dt: datetime,
    end_dt: datetime,
    market: str,
    base_value: int,
    mode: str = "real",
    allow_pykrx_fallback: bool = True,
) -> tuple[pd.DataFrame, str]:
    """
    1순위: Kiwoom-REST-API 인증/호출
    2순위(선택/기본 ON): pykrx 전종목 등락률 집계 폴백
    """
    base_url, app_key, app_secret = _resolve_kiwoom_credentials(mode)
    kw_err = ""

    if app_key and app_secret:
        token, t_msg = _issue_kiwoom_token(base_url, app_key, app_secret)
        if token:
            end_str = end_dt.strftime("%Y%m%d")
            errors: list[str] = []
            for api_id in ("ka20003", "ka20001", "ka20002"):
                raw_df, msg = _fetch_kiwoom_rest_sect(base_url, token, api_id, market, end_str)
                if not raw_df.empty:
                    norm = _normalize_breadth_df(raw_df, market, start_dt, end_dt, base_value)
                    if not norm.empty:
                        return norm, msg
                    errors.append(f"{api_id}: 컬럼 매핑 실패 (cols={list(raw_df.columns)[:8]})")
                else:
                    errors.append(msg)
            kw_err = " | ".join(errors)
        else:
            kw_err = t_msg
    else:
        env_hint = "APP_KEY_MOCK / APP_SECRET_MOCK" if mode == "demo" else "APP_KEY / APP_SECRET"
        kw_err = f"{env_hint} 미설정"

    json_path = _resolve_all_stocks_json_path()
    df_json = _fetch_json_breadth_fallback(start_dt, end_dt, market, base_value, json_path)
    if not df_json.empty:
        return df_json, f"키움 미연결({kw_err}) → all_stocks.json 활용 조회 완료"

    if allow_pykrx_fallback:
        df_fb = _fetch_pykrx_breadth_fallback(
            start_dt.strftime("%Y%m%d"),
            end_dt.strftime("%Y%m%d"),
            market,
            base_value,
        )
        if not df_fb.empty:
            return df_fb, f"키움/JSON 미연결({kw_err}) → pykrx 자동 폴백 조회 완료"

    return pd.DataFrame(), kw_err


# ==============================================================================
# 4. 엑셀 변환 함수
# ==============================================================================
def to_excel_bytes(df_kospi: pd.DataFrame, df_kosdaq: pd.DataFrame, base_value: int) -> io.BytesIO:
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        for sheet_name, df_src in [("KOSPI", df_kospi), ("KOSDAQ", df_kosdaq)]:
            if df_src is None or df_src.empty:
                continue
            exp = df_src[["INDEX", "ADV", "DEC", "UNCH", "TOTAL", "NET_AD", "AD_CUM_INDEX", "ADR_20"]].copy()
            exp.columns = [
                f"{sheet_name}_지수",
                "상승종목수",
                "하락종목수",
                "보합종목수",
                "전체종목수",
                "일별순상승(상승-하락)",
                f"누적AD추이(기준={base_value})",
                "ADR_20일(%)",
            ]
            exp.index = exp.index.strftime("%Y-%m-%d")
            exp.index.name = "날짜"
            exp.to_excel(writer, sheet_name=sheet_name)
    output.seek(0)
    return output


# ==============================================================================
# 5. 차트 생성 함수 (기본축: 지수 / 보조축: 기준값 1000 누적 순상승 추이)
# ==============================================================================
def build_index_vs_ad_chart(
    df: pd.DataFrame,
    market_name: str,
    base_value: int = BASE_AD_VALUE,
    index_color: str = "#38bdf8",
    ad_color: str = "#f59e0b",
) -> go.Figure:
    fig = make_subplots(
        rows=2,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.10,
        row_heights=[0.70, 0.30],
        subplot_titles=(
            f"{market_name} 지수(기본축) vs 누적 순상승 추이(보조축, 기준={base_value:,})",
            f"{market_name} 일별 순상승 (상승종목수 - 하락종목수)",
        ),
        specs=[[{"secondary_y": True}], [{"secondary_y": False}]],
    )

    if df["INDEX"].notna().any():
        fig.add_trace(
            go.Scatter(
                x=df.index,
                y=df["INDEX"],
                name=f"{market_name} 지수 (기본축)",
                line=dict(color=index_color, width=2.2),
                hovertemplate=f"날짜: %{{x|%Y-%m-%d}}<br>{market_name} 지수: %{{y:,.2f}}<extra></extra>",
            ),
            row=1,
            col=1,
            secondary_y=False,
        )

    fig.add_trace(
        go.Scatter(
            x=df.index,
            y=df["AD_CUM_INDEX"],
            name=f"누적 순상승 추이 (기준 {base_value:,}, 보조축)",
            line=dict(color=ad_color, width=2.2),
            hovertemplate=f"날짜: %{{x|%Y-%m-%d}}<br>누적 순상승(기준 {base_value:,}): %{{y:,.0f}}<extra></extra>",
        ),
        row=1,
        col=1,
        secondary_y=True,
    )

    fig.add_hline(
        y=base_value,
        line_dash="dot",
        line_color="rgba(245, 158, 11, 0.65)",
        annotation_text=f"기준값 {base_value:,}",
        annotation_position="top right",
        row=1,
        col=1,
        secondary_y=True,
    )

    bar_colors = ["#ef4444" if v >= 0 else "#3b82f6" for v in df["NET_AD"]]
    fig.add_trace(
        go.Bar(
            x=df.index,
            y=df["NET_AD"],
            name="일별 순상승(상승-하락)",
            marker_color=bar_colors,
            hovertemplate="날짜: %{x|%Y-%m-%d}<br>순상승: %{y:+,.0f}종목<extra></extra>",
        ),
        row=2,
        col=1,
    )
    fig.add_hline(y=0, line_color="#94a3b8", line_width=1, row=2, col=1)

    fig.update_layout(
        height=600,
        template="plotly_dark",
        hovermode="x unified",
        legend=dict(orientation="h", yanchor="bottom", y=1.04, xanchor="right", x=1),
        margin=dict(l=55, r=55, t=65, b=35),
    )
    fig.update_yaxes(title_text=f"{market_name} 지수 (기본축)", row=1, col=1, secondary_y=False)
    fig.update_yaxes(
        title_text=f"누적 순상승 (기준 {base_value:,}, 보조축)",
        row=1,
        col=1,
        secondary_y=True,
        showgrid=False,
    )
    fig.update_yaxes(title_text="일별 순상승 (종목수)", row=2, col=1)
    return fig


def _render_market_section(df: pd.DataFrame, market_name: str, base_value: int, index_color: str, ad_color: str):
    if df is None or df.empty:
        st.warning(f"{market_name} 조회 데이터가 없습니다.")
        return

    latest = df.iloc[-1]
    latest_date = df.index[-1].strftime("%Y-%m-%d")

    st.subheader(f"📌 {market_name} 요약 ({latest_date})")
    m1, m2, m3, m4, m5 = st.columns(5)
    m1.metric(f"{market_name} 지수", f"{latest['INDEX']:,.2f}" if pd.notna(latest["INDEX"]) else "N/A")
    m2.metric(
        "누적 순상승 추이",
        f"{int(latest['AD_CUM_INDEX']):,}",
        f"기준 {base_value:,} 대비 {int(latest['AD_CUM_INDEX'] - base_value):+,}",
    )
    m3.metric("당일 상승 종목수", f"{int(latest['ADV']):,}개", f"{latest['ADV_PCT']:.1f}%")
    m4.metric("당일 하락 종목수", f"{int(latest['DEC']):,}개", f"{latest['DEC_PCT']:.1f}%", delta_color="inverse")
    m5.metric("당일 순상승(상승-하락)", f"{int(latest['NET_AD']):+,}개", f"보합 {int(latest['UNCH']):,}개", delta_color="off")

    fig = build_index_vs_ad_chart(df, market_name, base_value=base_value, index_color=index_color, ad_color=ad_color)
    st.plotly_chart(fig, use_container_width=True)

    with st.expander(f"📋 {market_name} 일별 데이터 테이블 보기"):
        disp = df[["INDEX", "ADV", "DEC", "UNCH", "TOTAL", "NET_AD", "AD_CUM_INDEX", "ADR_20"]].sort_index(ascending=False).copy()
        disp.columns = [
            f"{market_name} 지수",
            "상승종목수",
            "하락종목수",
            "보합종목수",
            "전체종목수",
            "일별순상승(상승-하락)",
            f"누적AD추이(기준 {base_value:,})",
            "ADR 20일(%)",
        ]
        st.dataframe(
            disp.style.format(
                {
                    f"{market_name} 지수": "{:,.2f}",
                    "상승종목수": "{:,.0f}",
                    "하락종목수": "{:,.0f}",
                    "보합종목수": "{:,.0f}",
                    "전체종목수": "{:,.0f}",
                    "일별순상승(상승-하락)": "{:+,.0f}",
                    f"누적AD추이(기준 {base_value:,})": "{:,.0f}",
                    "ADR 20일(%)": "{:.1f}",
                },
                na_rep="-",
            ),
            use_container_width=True,
        )


# ==============================================================================
# 6. Streamlit 화면 렌더링
# ==============================================================================
def render():
    st.title(f"📈 {MENU_NAME} : Kiwoom REST API KOSPI · KOSDAQ 지수 vs 누적 순상승(AD)")
    st.caption(
        "공식 **Kiwoom-Securities/Kiwoom-REST-API** 인증/호출 규격(`real`/`demo`, `/oauth2/token`, `/api/dostk/sect`)을 우선 사용하며, "
        "키 미설정 시 **`./assets/all_stocks.json`** 및 **pykrx 자동 폴백**을 지원합니다. 기본 기간은 **최근 3개월**, 기준값은 **1,000**입니다."
    )

    now_kst = datetime.now(KST).replace(tzinfo=None)
    default_start = (pd.Timestamp(now_kst) - pd.DateOffset(months=3)).date()
    default_end = now_kst.date()

    default_mode = "demo" if _get_secret("KIWOOM_MODE", "real").lower() in ("demo", "mock", "모의") else "real"

    with st.expander("⚙️ 조회 기간 · 기준값 · Kiwoom REST API 설정", expanded=True):
        c1, c2, c3, c4, c5 = st.columns([1.2, 1.2, 1.0, 1.0, 1.0])
        with c1:
            start_date = st.date_input("시작일", value=default_start, max_value=default_end, key="kw_sdk_start")
        with c2:
            end_date = st.date_input("종료일", value=default_end, min_value=start_date, max_value=default_end, key="kw_sdk_end")
        with c3:
            base_value = int(
                st.number_input("기준값 (기본 1000)", min_value=0, max_value=100000, value=BASE_AD_VALUE, step=100, key="kw_sdk_base")
            )
        with c4:
            mode = st.selectbox(
                "환경",
                options=["real", "demo"],
                index=0 if default_mode == "real" else 1,
                key="kw_sdk_mode",
            )
        with c5:
            st.write("")
            st.write("")
            run_btn = st.button("🔄 조회 실행", type="primary", use_container_width=True)

        allow_fallback = st.checkbox(
            "키움 키 미설정/실패 시 pykrx 자동 폴백 사용",
            value=True,
            key="kw_sdk_pykrx_fallback",
        )

        json_path_disp = _resolve_all_stocks_json_path()
        json_exists = os.path.exists(json_path_disp)
        st.caption(
            f"데이터 소스 파일: `{json_path_disp}` "
            f"({'연결됨' if json_exists else '파일 없음 — pykrx/키움 폴백 사용'})"
        )

    if start_date >= end_date:
        st.warning("시작일은 종료일보다 이전이어야 합니다.")
        return

    df_kospi = pd.DataFrame()
    df_kosdaq = pd.DataFrame()
    status_msgs: list[str] = []

    s_dt = datetime.combine(start_date, datetime.min.time())
    e_dt = datetime.combine(end_date, datetime.min.time())

    if run_btn or ("kw_sdk_init" not in st.session_state):
        st.session_state["kw_sdk_init"] = True
        df_kospi, m_kp = fetch_market_breadth_kiwoom_sdk(
            s_dt, e_dt, "KOSPI", base_value, mode=mode, allow_pykrx_fallback=allow_fallback
        )
        status_msgs.append(f"KOSPI: {m_kp}")
        df_kosdaq, m_kd = fetch_market_breadth_kiwoom_sdk(
            s_dt, e_dt, "KOSDAQ", base_value, mode=mode, allow_pykrx_fallback=allow_fallback
        )
        status_msgs.append(f"KOSDAQ: {m_kd}")

        st.session_state["kw_sdk_kp_df"] = df_kospi
        st.session_state["kw_sdk_kd_df"] = df_kosdaq
        st.session_state["kw_sdk_msgs"] = status_msgs
    else:
        df_kospi = st.session_state.get("kw_sdk_kp_df", pd.DataFrame())
        df_kosdaq = st.session_state.get("kw_sdk_kd_df", pd.DataFrame())
        status_msgs = st.session_state.get("kw_sdk_msgs", [])

    for msg in status_msgs:
        st.caption(f"• {msg}")

    if (df_kospi is None or df_kospi.empty) and (df_kosdaq is None or df_kosdaq.empty):
        st.warning("조회된 데이터가 없습니다. Secrets/환경변수 또는 ./assets/all_stocks.json 파일을 확인해 주세요.")
        return

    st.download_button(
        label="📥 KOSPI · KOSDAQ 통합 엑셀 다운로드 (.xlsx)",
        data=to_excel_bytes(df_kospi, df_kosdaq, base_value=base_value),
        file_name=f"market_kiwoom_ad_{start_date}_{end_date}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )

    tab_kospi, tab_kosdaq = st.tabs([
        "📊 KOSPI (기본축: 지수 / 보조축: 누적 순상승)",
        "📊 KOSDAQ (기본축: 지수 / 보조축: 누적 순상승)",
    ])
    with tab_kospi:
        _render_market_section(df_kospi, "KOSPI", base_value=base_value, index_color="#38bdf8", ad_color="#f59e0b")
    with tab_kosdaq:
        _render_market_section(df_kosdaq, "KOSDAQ", base_value=base_value, index_color="#22c55e", ad_color="#f97316")


if __name__ == "__main__":
    st.set_page_config(page_title=MENU_NAME, layout="wide")
    render()
