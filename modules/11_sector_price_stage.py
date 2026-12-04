# modules/11_sector_price_stage.py
from datetime import datetime
from io import BytesIO
from pathlib import Path
import subprocess
import sys
from zoneinfo import ZoneInfo

import matplotlib.dates as mdates
import matplotlib.font_manager as fm
from matplotlib.backends.backend_pdf import PdfPages
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import streamlit as st
import yfinance as yf
from utils import clean_theme_name, download_etf_data, etf_tickers

# 사이드바 라디오 버튼에 표시될 메뉴명
MENU_NAME = "섹터별 주식단계"
KST = ZoneInfo("Asia/Seoul")

# 주식 단계 오름차순 정렬 우선순위
STAGE_SORT_ORDER: dict[str, int] = {
    "1단계 (바닥/기초)": 1,
    "2단계 (상승 국면)": 2,
    "3단계 (천장/횡보)": 3,
    "4단계 (하락 국면)": 4,
    "데이터 부족": 99,
}

# 단계별 시각 스타일 (라인 색상, 배경 음영 색상, 상단 약칭)
STAGE_VISUAL_STYLE: dict[str, dict[str, str]] = {
    "1단계 (바닥/기초)": {
        "line": "#10b981",
        "fill": "rgba(16, 185, 129, 0.10)",
        "pdf_fill": "#10b981",
        "short": "1단계 (S1)",
    },
    "2단계 (상승 국면)": {
        "line": "#22c55e",
        "fill": "rgba(34, 197, 94, 0.14)",
        "pdf_fill": "#22c55e",
        "short": "2단계 (S2)",
    },
    "3단계 (천장/횡보)": {
        "line": "#f59e0b",
        "fill": "rgba(245, 158, 11, 0.12)",
        "pdf_fill": "#f59e0b",
        "short": "3단계 (S3)",
    },
    "4단계 (하락 국면)": {
        "line": "#ef4444",
        "fill": "rgba(239, 68, 68, 0.12)",
        "pdf_fill": "#ef4444",
        "short": "4단계 (S4)",
    },
    "데이터 부족": {
        "line": "#94a3b8",
        "fill": "rgba(148, 163, 184, 0.08)",
        "pdf_fill": "#94a3b8",
        "short": "N/A",
    },
}

# ETF명 Hover 시 주요 구성 종목 말풍선 표시용 매핑
ETF_TOP_HOLDINGS: dict[str, list[str]] = {
    "KODEX 반도체": ["SK하이닉스", "삼성전자", "한미반도체", "주성엔지니어링", "심텍"],
    "KODEX AI반도체TOP2플러스": ["SK하이닉스", "삼성전자", "SK스퀘어", "삼성전기", "한미반도체"],
    "KODEX AI반도체핵심장비": ["한미반도체", "원익IPS", "주성엔지니어링", "이오테크닉스", "HPSP"],
    "SOL AI반도체소부장": ["이수페타시스", "한미반도체", "주성엔지니어링", "대덕전자", "심텍"],
    "TIGER 200 IT": ["SK스퀘어", "SK하이닉스", "삼성전자", "삼성전기", "삼성SDI"],
    "SOL 반도체전공정": ["주성엔지니어링", "HPSP", "원익IPS", "한솔케미칼", "피에스케이"],
    "SOL 반도체후공정": ["이수페타시스", "한미반도체", "이오테크닉스", "리노공업", "대덕전자"],
    "KODEX AI전력핵심설비": ["LS ELECTRIC", "효성중공업", "HD현대일렉트릭", "LS", "대한전선"],
    "ACE 원자력테마딥서치": ["현대건설", "두산에너빌리티", "비에이치아이", "우리기술", "대우건설"],
    "HANARO FN친환경에너지": ["삼성SDI", "LG에너지솔루션", "POSCO홀딩스", "포스코인터내셔널", "OCI홀딩스"],
    "PLUS 태양광&ESS": ["한화솔루션", "OCI홀딩스", "삼성SDI", "LG에너지솔루션", "HD현대에너지솔루션"],
    "KODEX 은행": ["하나금융지주", "우리금융지주", "KB금융", "신한지주", "카카오뱅크"],
    "KODEX 보험": ["DB손해보험", "삼성화재", "삼성생명", "현대해상", "코리안리"],
    "KODEX 증권": ["삼성증권", "한국금융지주", "NH투자증권", "키움증권", "미래에셋증권"],
    "TIGER 지주회사": ["한진칼", "LG", "SK", "POSCO홀딩스", "삼성물산"],
    "TIGER 코스피고배당": ["한일시멘트", "아이마켓코리아", "제일기획", "에스원", "DB손해보험"],
    "TIGER 우선주": ["삼성전자우", "현대차2우B", "삼성화재우", "LG전자우", "미래에셋증권2우B"],
    "KODEX 코리아밸류업": ["SK하이닉스", "삼성전자", "SK스퀘어", "KB금융", "현대차"],
    "KODEX 바이오": ["프로티나", "루닛", "동국제약", "리브스메드", "셀트리온"],
    "TIGER 바이오 TOP 10": ["셀트리온", "삼성바이오로직스", "알테오젠", "유한양행", "SK바이오팜"],
    "HANARO 바이오코리아액티브": ["한올바이오파마", "셀트리온", "한미약품", "에이비엘바이오", "유한양행"],
    "TIGER 의료기기": ["파마리서치", "루닛", "엘앤씨바이오", "씨젠", "리브스메드"],
    "KIWOOM 의료AI": ["셀트리온", "SK바이오팜", "루닛", "프로티나", "차바이오텍"],
    "KODEX 로봇액티브": ["로보티즈", "레인보우로보틱스", "삼성전자", "현대모비스", "LG전자"],
    "TIGER 소프트웨어": ["NAVER", "카카오", "삼성SDS", "크래프톤", "LG씨엔에스"],
    "TIGER SOFTWARE": ["NAVER", "카카오", "삼성SDS", "크래프톤", "LG씨엔에스"],
    "TIGER 인터넷TOP10": ["카카오", "서진시스템", "NAVER", "대한광통신", "안랩"],
    "RISE 플랫폼테마": ["NHN", "NICE정보통신", "카카오", "SOOP", "NAVER"],
    "TIGER 미디어컨텐츠": ["스튜디오드래곤", "CJ ENM", "에스엠", "JYP Ent.", "디어유"],
    "RISE 네트워크인프라": ["삼성전자", "SK하이닉스", "삼성전기", "LG이노텍", "이수페타시스"],
    "RISE 5G테크": ["에이스테크", "오이솔루션", "서진시스템", "이노와이어리스", "RFHIC"],
    "TIGER 200 헬스케어": ["셀트리온", "삼성바이오로직스", "유한양행", "SK바이오팜", "한미약품"],
    "TIGER 조선TOP10": ["HD한국조선해양", "HD현대중공업", "한화오션", "삼성중공업", "HD현대마린솔루션"],
    "PLUS K방산": ["한화에어로스페이스", "한국항공우주", "한화오션", "LIG넥스원", "현대로템"],
    "KODEX 자동차": ["기아", "현대모비스", "한국타이어앤테크놀로지", "현대차", "HL만도"],
    "TIGER 200 중공업": ["두산에너빌리티", "HD한국조선해양", "삼성중공업", "HD현대일렉트릭", "HD현대중공업"],
    "HANARO CAPEX설비투자iSelect": ["두산밥캣", "HD건설기계", "LS ELECTRIC", "효성중공업", "두산에너빌리티"],
    "KODEX 건설": ["삼성E&A", "현대건설", "대우건설", "GS건설", "DL이앤씨"],
    "KODEX 철강": ["POSCO홀딩스", "현대제철", "고려아연", "풍산", "에이치브이엠"],
    "KODEX 에너지화학": ["LG화학", "SK이노베이션", "HD현대", "S-Oil", "한화솔루션"],
    "TIGER 2차전지테마": ["LG에너지솔루션", "POSCO홀딩스", "삼성SDI", "SK이노베이션", "LG화학"],
    "TIGER 2차전지소재Fn": ["포스코퓨처엠", "에코프로", "POSCO홀딩스", "에코프로비엠", "LG화학"],
    "TIGER 화장품": ["아모레퍼시픽", "코스맥스", "LG생활건강", "파마리서치", "한국콜마"],
    "HANARO K-뷰티": ["아모레퍼시픽", "에이피알", "코스맥스", "LG생활건강", "한국콜마"],
    "TIGER 중국소비테마": ["코스맥스", "파라다이스", "삼양식품", "덴티움", "아모레퍼시픽"],
    "TIGER 여행레저": ["파라다이스", "아시아나항공", "강원랜드", "대한항공", "호텔신라", "롯데관광개발"],
    "ACE KPOP포커스": ["하이브", "에스엠", "JYP Ent.", "와이지엔터테인먼트", "CJ ENM"],
    "KODEX K-콘텐츠": ["카카오", "NAVER", "크래프톤", "하이브", "엔씨소프트"],
    "KODEX 미디어&엔터테인먼트": ["하이브", "CJ ENM", "에스엠", "JYP Ent.", "스튜디오드래곤"],
    "KODEX 게임산업": ["크래프톤", "엔씨소프트", "펄어비스", "넷마블", "시프트업"],
    "TIGER 게임TOP10": ["크래프톤", "엔씨소프트", "펄어비스", "넷마블", "NHN"],
    "TIGER 경기방어": ["셀트리온", "KT&G", "KT", "삼성바이오로직스", "SK텔레콤"],
    "TIGER 200 생활소비재": ["KT&G", "한국전력", "에이피알", "삼양식품", "아모레퍼시픽"],
    "KODEX 경기소비재": ["한진칼", "코웨이", "LG전자", "신세계", "강원랜드"],
    "HANARO Fn K-푸드": ["삼양식품", "CJ제일제당", "농심", "오리온", "오뚜기"],
    "MIDAS 중소형액티브": ["삼성전기", "두산", "테스", "효성중공업", "엘앤씨바이오"],
    "ACE K휴머노이드로봇산업TOP2+": ["로보티즈", "현대차", "레인보우로보틱스", "에스피지", "현대모비스"],
    "KoAct 광통신&위성네트워크액티브": ["RF머트리얼즈", "우리로", "대한광통신", "RFHIC", "케이엠더블유"],
    "TIGER 글로벌AI사이버보안": ["Cloudflare", "Okta", "Zscaler", "Palo Alto Networks", "Fortinet"],
    "마이티 신약포커스바이오액티브": ["올릭스", "오스코텍", "한올바이오파마", "알지노믹스", "한미약품"],
}


def _get_top_holdings_text(etf_name: str) -> str:
    """ETF명에 대응하는 주요 구성 종목 문자열 반환"""
    if not etf_name:
        return "구성 종목 정보 없음"
    if etf_name in ETF_TOP_HOLDINGS:
        return ", ".join(ETF_TOP_HOLDINGS[etf_name])
    for key, holdings in ETF_TOP_HOLDINGS.items():
        if key in etf_name or etf_name in key:
            return ", ".join(holdings)
    return "구성 종목 정보 준비 중"


def group_theme_category(ticker: str, full_name: str, theme_name: str) -> str:
    """티커, 전체 종목명, 세부 테마명을 기반으로 상위 대분류 테마로 묶어주는 함수"""
    lower_name = (full_name or "").lower()
    lower_theme = (theme_name or "").lower()

    if ticker in ["^KS11", "^KQ11"]:
        return "시장 지표 (KOSPI/KOSDAQ)"

    if any(
        keyword in lower_name or keyword in lower_theme
        for keyword in ["화장품", "k뷰티", "k-뷰티", "뷰티", "푸드"]
    ):
        return "화장품/음식료"

    elif ticker == "475050.KS" or any(
        keyword in lower_name or keyword in lower_theme
        for keyword in [
            "k-pop",
            "kpop",
            "포커스",
            "엔터",
            "미디어",
            "게임",
            "컨텐츠",
            "웹툰",
            "플랫폼",
            "인터넷",
            "포털",
        ]
    ):
        return "엔터/컨텐츠/인터넷"

    elif any(
        keyword in lower_name or keyword in lower_theme
        for keyword in ["반도체", "소부장", "후공정", "장비", "메모리"]
    ):
        return "반도체"

    elif any(
        keyword in lower_name or keyword in lower_theme
        for keyword in ["증권", "은행", "금융", "보험", "지주사"]
    ):
        return "금융"

    elif any(
        keyword in lower_name or keyword in lower_theme
        for keyword in ["바이오", "헬스케어", "제약", "의료기기", "의료"]
    ):
        return "바이오/헬스케어"

    elif any(
        keyword in lower_name or keyword in lower_theme
        for keyword in ["인공지능", "소프트웨어", "클라우드", "software", "보안", "it"]
    ):
        return "IT·소프트웨어"

    elif any(
        keyword in lower_name or keyword in lower_theme
        for keyword in ["조선", "방산", "우주", "항공"]
    ):
        return "조선/방산"

    elif any(
        keyword in lower_name or keyword in lower_theme for keyword in ["친환경"]
    ):
        return "친환경에너지"

    elif any(
        keyword in lower_name or keyword in lower_theme
        for keyword in ["생활소비", "경기소비"]
    ):
        return "소비재"

    elif any(
        keyword in lower_name or keyword in lower_theme
        for keyword in ["건설", "설비", "원자력"]
    ):
        return "AIDC"

    elif any(
        keyword in lower_name or keyword in lower_theme
        for keyword in ["로봇", "자동차", "2차전지", "배터리", "전기차", "lfp", "양극재"]
    ):
        return "로봇/자동차/2차전지"

    return theme_name


def _clean_etf_name(raw_name: str | None, ticker: str) -> str:
    """티커 대신 화면에 표시할 깔끔한 ETF명 반환"""
    if raw_name and isinstance(raw_name, str):
        name = raw_name.strip()
        if name and name.upper() != str(ticker).upper():
            return name
    return str(ticker)


def _normalize_tickers_and_names(tickers_obj, name_mapping_obj) -> tuple[list[str], dict[str, str]]:
    """etf_tickers와 name_mapping을 정규화해 (티커 리스트, {티커/코드: ETF명}) 반환"""
    normalized_tickers: list[str] = []
    normalized_names: dict[str, str] = {}

    if isinstance(name_mapping_obj, dict):
        for k, v in name_mapping_obj.items():
            if k is not None and v:
                k_str = str(k).strip()
                v_str = str(v).strip()
                normalized_names[k_str] = v_str
                normalized_names[k_str.replace(".KS", "").replace(".KQ", "")] = v_str

    if isinstance(tickers_obj, dict):
        for k, v in tickers_obj.items():
            t_str = str(k).strip()
            if t_str:
                normalized_tickers.append(t_str)
                if v:
                    v_str = str(v).strip()
                    if t_str not in normalized_names:
                        normalized_names[t_str] = v_str
                    short_k = t_str.replace(".KS", "").replace(".KQ", "")
                    if short_k not in normalized_names:
                        normalized_names[short_k] = v_str
    elif isinstance(tickers_obj, (list, tuple, set)):
        for item in tickers_obj:
            t_str = str(item).strip()
            if t_str:
                normalized_tickers.append(t_str)

    unique_tickers = list(dict.fromkeys(normalized_tickers))
    return unique_tickers, normalized_names


def _extract_close_and_volume_dfs(raw_obj) -> tuple[pd.DataFrame, pd.DataFrame]:
    """종가 DataFrame과 거래량 DataFrame을 2차원 (날짜 x 종목) 형태로 정규화"""
    if not isinstance(raw_obj, pd.DataFrame) or raw_obj.empty:
        return pd.DataFrame(), pd.DataFrame()

    df_src = raw_obj.copy()
    if isinstance(df_src.columns, pd.MultiIndex):
        level_0 = set(df_src.columns.get_level_values(0))
        level_1 = set(df_src.columns.get_level_values(1))

        if "Close" in level_0 or "Adj Close" in level_0:
            close_df = df_src["Close"].copy() if "Close" in level_0 else df_src["Adj Close"].copy()
            vol_df = df_src["Volume"].copy() if "Volume" in level_0 else pd.DataFrame(index=close_df.index)
        elif "Close" in level_1 or "Adj Close" in level_1:
            key_c = "Close" if "Close" in level_1 else "Adj Close"
            close_df = df_src.xs(key_c, axis=1, level=1).copy()
            vol_df = df_src.xs("Volume", axis=1, level=1).copy() if "Volume" in level_1 else pd.DataFrame(index=close_df.index)
        else:
            df_src.columns = df_src.columns.get_level_values(-1)
            close_df = df_src
            vol_df = pd.DataFrame(index=close_df.index)
    else:
        close_df = df_src
        vol_df = pd.DataFrame(index=close_df.index)

    close_df.index = pd.to_datetime(close_df.index)
    close_df = close_df.loc[~close_df.index.duplicated(keep="last")].sort_index()

    if not vol_df.empty:
        vol_df.index = pd.to_datetime(vol_df.index)
        vol_df = vol_df.loc[~vol_df.index.duplicated(keep="last")].sort_index()

    return close_df, vol_df


@st.cache_data(ttl=1800, show_spinner=False)
def _load_3y_etf_prices_and_volumes(
    tickers: list[str],
) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, str], pd.Series]:
    """
    최근 약 3.2년치 ETF 일봉 종가, 거래량 및 코스피(^KS11) 일봉 종가 다운로드
    """
    df_close = pd.DataFrame()
    df_vol = pd.DataFrame()
    name_map: dict[str, str] = {}
    kospi_series = pd.Series(dtype=float)

    query_tickers = list(dict.fromkeys(list(tickers) + ["^KS11"]))

    for period_opt in ("3y", "2y"):
        try:
            res = download_etf_data(query_tickers, period=period_opt)
            if isinstance(res, tuple) and len(res) >= 2:
                df_close, df_vol = _extract_close_and_volume_dfs(res[0])
                if isinstance(res[1], dict):
                    name_map = {str(k): str(v) for k, v in res[1].items() if k and v}
            elif isinstance(res, pd.DataFrame):
                df_close, df_vol = _extract_close_and_volume_dfs(res)
            if not df_close.empty and len(df_close.dropna(how="all")) >= 200:
                break
        except Exception:
            continue

    need_yf = (
        df_close.empty
        or len(df_close.dropna(how="all")) < 200
        or "^KS11" not in df_close.columns
        or df_vol.empty
    )
    if need_yf:
        try:
            dl = yf.download(query_tickers, period="3y", auto_adjust=True, progress=False)
            fb_close, fb_vol = _extract_close_and_volume_dfs(dl)
            if not fb_close.empty:
                if df_close.empty:
                    df_close = fb_close
                else:
                    for col in fb_close.columns:
                        if col not in df_close.columns or df_close[col].dropna().empty:
                            df_close[col] = fb_close[col]
            if not fb_vol.empty:
                if df_vol.empty:
                    df_vol = fb_vol
                else:
                    for col in fb_vol.columns:
                        if col not in df_vol.columns or df_vol[col].dropna().empty:
                            df_vol[col] = fb_vol[col]
        except Exception:
            pass

    if not df_close.empty:
        for k_col in ["^KS11", "코스피"]:
            if k_col in df_close.columns:
                s_k = pd.to_numeric(df_close[k_col], errors="coerce").dropna()
                if not s_k.empty:
                    kospi_series = s_k
                    break
        df_close = df_close.drop(columns=["^KS11", "^KQ11", "코스피", "코스닥"], errors="ignore")

    if not df_vol.empty:
        df_vol = df_vol.drop(columns=["^KS11", "^KQ11", "코스피", "코스닥"], errors="ignore")

    return df_close, df_vol, name_map, kospi_series


def _compute_mansfield_rs(s_weekly: pd.Series, kospi_daily: pd.Series) -> tuple[pd.Series, pd.Series]:
    """
    Mansfield Relative Strength (MRS) 계산 (주봉 W-FRI 기준):
    1) RS_Ratio = ETF 주봉 종가 / 코스피 주봉 종가
    2) MRS(%) = ((RS_Ratio / SMA(RS_Ratio, 52)) - 1.0) * 100.0
    3) rs_1w_ratio = (해당 ETF 1주간 등락률) / (코스피 1주간 등락률)
    """
    s_clean = pd.to_numeric(s_weekly, errors="coerce").ffill().bfill()
    if kospi_daily is None or kospi_daily.empty:
        zeros = pd.Series(0.0, index=s_weekly.index, dtype=float)
        ones = pd.Series(1.0, index=s_weekly.index, dtype=float)
        return zeros, ones

    k_clean = pd.to_numeric(kospi_daily, errors="coerce").ffill().bfill()
    kospi_weekly = k_clean.resample("W-FRI").last().ffill().bfill()
    kospi_weekly = kospi_weekly.reindex(s_weekly.index).ffill().bfill()

    rs_ratio = s_clean / kospi_weekly.replace(0.0, np.nan)
    rs_ratio = rs_ratio.replace([np.inf, -np.inf], np.nan).ffill().bfill()

    rs_ma52 = rs_ratio.rolling(window=52, min_periods=12).mean()
    mrs = ((rs_ratio / rs_ma52.replace(0.0, np.nan)) - 1.0) * 100.0
    mrs = (
        mrs.replace([np.inf, -np.inf], np.nan)
        .interpolate(method="linear", limit_direction="both")
        .fillna(0.0)
    )

    t_1w = s_clean.pct_change(1)
    k_1w = kospi_weekly.pct_change(1)
    denom = np.where(k_1w.abs() >= 1e-5, k_1w, np.where(k_1w >= 0, 1e-5, -1e-5))
    rs_1w_ratio = pd.Series(t_1w.to_numpy(dtype=float) / denom, index=s_weekly.index, dtype=float)
    rs_1w_ratio = (
        rs_1w_ratio.replace([np.inf, -np.inf], np.nan)
        .interpolate(method="linear", limit_direction="both")
        .fillna(1.0)
    )

    return mrs, rs_1w_ratio


def _classify_stage_sequence(weekly_close: pd.Series, ma30: pd.Series) -> list[str]:
    """
    스탠 와인스타인 4단계 순환 논리에 따른 시계열 단계 판별:
    - 명확한 상승 추세(주가 >= 30주선 & 30주선 기울기 상승) -> 2단계 (상승 국면)
    - 명확한 하락 추세(주가 < 30주선 & 30주선 기울기 하락) -> 4단계 (하락 국면)
    - 30주선이 평평해지거나 주가가 30주선 부근에서 횡보하는 구간:
      * 직전 추세가 2단계(상승)였으면 -> 3단계 (천장/횡보)
      * 직전 추세가 4단계(하락)였으면 -> 1단계 (바닥/기초)
    """
    stages: list[str] = []
    closes = weekly_close.to_numpy(dtype=float)
    mas = ma30.to_numpy(dtype=float)
    prev_trend: str | None = None

    for i in range(len(weekly_close)):
        c_val = closes[i]
        m_val = mas[i]
        prev_idx = max(0, i - 4)
        prev_m = mas[prev_idx]

        if not (np.isfinite(c_val) and np.isfinite(m_val) and np.isfinite(prev_m)) or m_val <= 0:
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


def _build_stage_blocks(weekly_close: pd.Series, stages: list[str]) -> list[dict]:
    """연속된 동일 단계 구간(블록) 목록 생성"""
    blocks: list[dict] = []
    if len(weekly_close) == 0 or not stages:
        return blocks

    start_idx = 0
    cur_stage = stages[0]
    for i in range(1, len(stages)):
        if stages[i] != cur_stage:
            blocks.append({
                "stage": cur_stage,
                "start_idx": start_idx,
                "end_idx": i - 1,
                "start_date": weekly_close.index[start_idx],
                "end_date": weekly_close.index[i - 1],
            })
            start_idx = i
            cur_stage = stages[i]

    blocks.append({
        "stage": cur_stage,
        "start_idx": start_idx,
        "end_idx": len(stages) - 1,
        "start_date": weekly_close.index[start_idx],
        "end_date": weekly_close.index[len(stages) - 1],
    })
    return blocks


def _compute_stage_series_and_blocks(
    weekly_close: pd.Series, ma30: pd.Series
) -> tuple[pd.Series, list[dict]]:
    """주봉 전체 시계열의 단계 시리즈와 연속된 동일 단계 구간(블록) 목록 생성"""
    stages = _classify_stage_sequence(weekly_close, ma30)
    stage_series = pd.Series(stages, index=weekly_close.index, dtype=str)
    blocks = _build_stage_blocks(weekly_close, stages)
    return stage_series, blocks


def _evaluate_latest_breakout(
    s_weekly: pd.Series, ma30: pd.Series, w_vol: pd.Series
) -> tuple[bool, float, bool]:
    """
    가장 최근 주봉 기준 Breakout(돌파) 조건 판별:
    1) 최근 거래량이 직전 4주 평균 거래량의 2배 이상
    2) 30주 이동평균선을 상향 돌파(직전 주봉 종가 <= 직전 30주선 & 최근 주봉 종가 >= 최근 30주선)
    반환: (is_breakout, vol_ratio_vs_4w, crossed_ma30)
    """
    if len(s_weekly) < 2 or w_vol.empty:
        return False, 0.0, False

    curr_close = float(s_weekly.iloc[-1])
    prev_close = float(s_weekly.iloc[-2])

    curr_ma = float(ma30.iloc[-1]) if pd.notna(ma30.iloc[-1]) else np.nan
    prev_ma = float(ma30.iloc[-2]) if pd.notna(ma30.iloc[-2]) else np.nan
    crossed_ma30 = bool(
        np.isfinite(curr_ma)
        and np.isfinite(prev_ma)
        and prev_close <= prev_ma
        and curr_close >= curr_ma
    )

    curr_vol = float(w_vol.iloc[-1])
    prior_4w_vol = w_vol.iloc[-5:-1] if len(w_vol) >= 5 else w_vol.iloc[:-1]
    avg_4w_vol = float(prior_4w_vol.mean()) if not prior_4w_vol.empty else 0.0
    vol_ratio = (curr_vol / avg_4w_vol) if avg_4w_vol > 0 else 0.0
    vol_2x = bool(vol_ratio >= 2.0)

    return bool(vol_2x and crossed_ma30), float(vol_ratio), crossed_ma30


def _prepare_weekly_stage_items(
    df_daily: pd.DataFrame,
    df_vol_daily: pd.DataFrame,
    tickers: list[str],
    name_map: dict[str, str],
    kospi_daily: pd.Series,
) -> list[dict]:
    """각 ETF별 최근 2년 주봉 종가/거래량, 30주 이동평균선, 단계 구간, Mansfield RS, Breakout 판별 후 정렬"""
    items: list[dict] = []
    if df_daily.empty:
        return items

    cutoff_hist = df_daily.index.max() - pd.DateOffset(years=3, months=2)
    df_hist = df_daily.loc[df_daily.index >= cutoff_hist].copy()
    df_vol_hist = (
        df_vol_daily.loc[df_vol_daily.index >= cutoff_hist].copy()
        if not df_vol_daily.empty
        else pd.DataFrame()
    )
    kospi_hist = (
        kospi_daily.loc[kospi_daily.index >= cutoff_hist].copy()
        if not kospi_daily.empty
        else pd.Series(dtype=float)
    )

    for ticker in tickers:
        short_t = ticker.replace(".KS", "").replace(".KQ", "")
        col = ticker if ticker in df_hist.columns else (short_t if short_t in df_hist.columns else None)
        if col is None:
            continue

        s_daily = pd.to_numeric(df_hist[col], errors="coerce").dropna()
        if len(s_daily) < 30:
            continue

        v_col = (
            ticker
            if ticker in df_vol_hist.columns
            else (short_t if short_t in df_vol_hist.columns else None)
        )
        v_daily = (
            pd.to_numeric(df_vol_hist[v_col], errors="coerce").reindex(s_daily.index).fillna(0.0)
            if v_col is not None
            else pd.Series(0.0, index=s_daily.index)
        )

        s_weekly_full = s_daily.resample("W-FRI").last().dropna()
        if len(s_weekly_full) < 10:
            continue

        w_vol_full = v_daily.resample("W-FRI").sum().reindex(s_weekly_full.index).fillna(0.0)
        w_vol_ma4_full = w_vol_full.shift(1).rolling(window=4, min_periods=1).mean()

        ma30_full = s_weekly_full.rolling(window=30, min_periods=10).mean()
        mrs_full, rs_1w_full = _compute_mansfield_rs(s_weekly_full, kospi_hist)
        stage_full, _ = _compute_stage_series_and_blocks(s_weekly_full, ma30_full)

        chart_cutoff = s_weekly_full.index.max() - pd.DateOffset(years=2)
        mask_2y = s_weekly_full.index >= chart_cutoff
        if mask_2y.sum() < 8:
            mask_2y = pd.Series(True, index=s_weekly_full.index)

        s_weekly = s_weekly_full.loc[mask_2y]
        w_vol = w_vol_full.loc[mask_2y]
        w_vol_ma4 = w_vol_ma4_full.loc[mask_2y]
        ma30 = ma30_full.loc[mask_2y]
        mrs = mrs_full.loc[mask_2y]
        rs_1w = rs_1w_full.loc[mask_2y]
        stage_series = stage_full.loc[mask_2y]
        stage_blocks = _build_stage_blocks(s_weekly, stage_series.tolist())

        full_name = _clean_etf_name(
            name_map.get(ticker) or name_map.get(short_t),
            ticker,
        )
        raw_theme = clean_theme_name(full_name)
        sector = group_theme_category(ticker, full_name, raw_theme)

        curr_stage = str(stage_series.iloc[-1]) if not stage_series.empty else "데이터 부족"
        stage_order = STAGE_SORT_ORDER.get(curr_stage, 99)
        stage_color = STAGE_VISUAL_STYLE.get(curr_stage, STAGE_VISUAL_STYLE["데이터 부족"])["line"]

        curr_price = float(s_weekly.iloc[-1])
        curr_vol = float(w_vol.iloc[-1]) if not w_vol.empty else 0.0
        curr_ma30 = float(ma30.dropna().iloc[-1]) if not ma30.dropna().empty else np.nan
        curr_mrs = float(mrs.iloc[-1]) if not mrs.empty else np.nan
        curr_rs_1w = float(rs_1w.iloc[-1]) if not rs_1w.empty else np.nan
        dist_pct = ((curr_price - curr_ma30) / curr_ma30 * 100.0) if (np.isfinite(curr_ma30) and curr_ma30 > 0) else 0.0

        is_breakout, vol_ratio_4w, crossed_ma30 = _evaluate_latest_breakout(s_weekly, ma30, w_vol)

        items.append({
            "ticker": ticker,
            "code": short_t,
            "name": full_name,
            "sector": sector,
            "sub_theme": raw_theme,
            "stage": curr_stage,
            "stage_order": stage_order,
            "stage_color": stage_color,
            "curr_price": curr_price,
            "curr_vol": curr_vol,
            "curr_ma30": curr_ma30,
            "curr_rs": curr_mrs,
            "curr_rs_1w": curr_rs_1w,
            "dist_pct": dist_pct,
            "is_breakout": is_breakout,
            "vol_ratio_4w": vol_ratio_4w,
            "crossed_ma30": crossed_ma30,
            "weekly_close": s_weekly,
            "weekly_vol": w_vol,
            "weekly_vol_ma4": w_vol_ma4,
            "ma30": ma30,
            "rs": mrs,
            "rs_1w": rs_1w,
            "stage_series": stage_series,
            "stage_blocks": stage_blocks,
            "holdings": _get_top_holdings_text(full_name),
        })

    items.sort(key=lambda x: (x["stage_order"], -x["dist_pct"], x["name"]))
    return items


def _build_plotly_weekly_chart(item: dict) -> go.Figure:
    """
    상단: 2년 주봉 종가(1~4단계 구간 음영·색상·라벨) + 30주 이동평균선 + 최근 Breakout '돌파' 표시
    중단: 주봉 거래량 + 직전 4주 평균 거래량
    하단: Mansfield Relative Strength (52주 이동평균 대비 상대강도 %) 추세 패널 + X축 날짜 하단 요약 문구
    """
    s_weekly: pd.Series = item["weekly_close"]
    w_vol: pd.Series = item.get("weekly_vol", pd.Series(0.0, index=s_weekly.index))
    w_vol_ma4: pd.Series = item.get("weekly_vol_ma4", pd.Series(0.0, index=s_weekly.index))
    ma30: pd.Series = item["ma30"]
    mrs_trend: pd.Series = item["rs"]
    rs_1w: pd.Series = item.get("rs_1w", pd.Series(1.0, index=s_weekly.index))
    stage_series: pd.Series = item.get("stage_series", pd.Series("데이터 부족", index=s_weekly.index))
    stage_blocks: list[dict] = item.get("stage_blocks", [])
    is_breakout: bool = bool(item.get("is_breakout", False))

    fig = make_subplots(
        rows=3,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.055,
        row_heights=[0.54, 0.20, 0.26],
    )

    for blk in stage_blocks:
        st_label = blk["stage"]
        style = STAGE_VISUAL_STYLE.get(st_label, STAGE_VISUAL_STYLE["데이터 부족"])
        x0 = blk["start_date"]
        x1 = blk["end_date"]
        span_weeks = blk["end_idx"] - blk["start_idx"] + 1

        fig.add_vrect(
            x0=x0,
            x1=x1,
            fillcolor=style["fill"],
            line_width=0,
            layer="below",
            row=1,
            col=1,
        )

        if span_weeks >= 4:
            mid_dt = x0 + (x1 - x0) / 2
            fig.add_annotation(
                x=mid_dt,
                y=1.0,
                yref="y domain",
                text=style["short"],
                showarrow=False,
                yshift=8,
                font=dict(size=9.5, color=style["line"]),
            )

    seen_stages: set[str] = set()
    for blk in stage_blocks:
        s_idx = blk["start_idx"]
        e_idx = min(len(s_weekly) - 1, blk["end_idx"] + 1)
        seg_slice = s_weekly.iloc[s_idx : e_idx + 1]
        if seg_slice.empty:
            continue
        st_label = blk["stage"]
        style = STAGE_VISUAL_STYLE.get(st_label, STAGE_VISUAL_STYLE["데이터 부족"])
        show_leg = st_label not in seen_stages
        seen_stages.add(st_label)

        seg_stages = stage_series.iloc[s_idx : e_idx + 1].tolist()
        fig.add_trace(
            go.Scatter(
                x=seg_slice.index,
                y=seg_slice.values,
                mode="lines",
                name=st_label,
                legendgroup=st_label,
                showlegend=show_leg,
                line=dict(color=style["line"], width=2.2),
                customdata=seg_stages,
                hovertemplate=(
                    "날짜: %{x|%Y-%m-%d}<br>"
                    "주봉 종가: %{y:,.0f}원<br>"
                    "단계: %{customdata}<extra></extra>"
                ),
            ),
            row=1,
            col=1,
        )

    fig.add_trace(
        go.Scatter(
            x=ma30.index,
            y=ma30.values,
            mode="lines",
            name="30주 이동평균선",
            line=dict(color="#f97316", width=2.2, dash="dash"),
            hovertemplate="날짜: %{x|%Y-%m-%d}<br>30주선: %{y:,.0f}원<extra></extra>",
        ),
        row=1,
        col=1,
    )

    if is_breakout and len(s_weekly) > 0:
        last_dt = s_weekly.index[-1]
        last_px = float(s_weekly.iloc[-1])
        fig.add_trace(
            go.Scatter(
                x=[last_dt],
                y=[last_px],
                mode="markers",
                name="돌파 (Breakout)",
                marker=dict(
                    symbol="triangle-up",
                    size=13,
                    color="#facc15",
                    line=dict(color="#0f172a", width=1.2),
                ),
                hovertemplate=(
                    "날짜: %{x|%Y-%m-%d}<br>"
                    "종가: %{y:,.0f}원<br>"
                    f"4주 평균 거래량 대비: {item.get('vol_ratio_4w', 0.0):.2f}배 (30주선 돌파)<extra></extra>"
                ),
            ),
            row=1,
            col=1,
        )
        fig.add_annotation(
            x=0.015,
            y=0.96,
            xref="x domain",
            yref="y domain",
            text="<b>돌파</b>",
            showarrow=False,
            xanchor="left",
            yanchor="top",
            bgcolor="#f59e0b",
            bordercolor="#fef08a",
            borderwidth=1.2,
            borderpad=4,
            font=dict(size=12, color="#0f172a"),
        )

    vol_arr = w_vol.to_numpy(dtype=float)
    close_arr = s_weekly.to_numpy(dtype=float)
    prev_close_arr = np.roll(close_arr, 1)
    prev_close_arr[0] = close_arr[0] if len(close_arr) > 0 else 0.0
    vol_colors = [
        "#22c55e" if c >= p else "#ef4444"
        for c, p in zip(close_arr, prev_close_arr)
    ]

    fig.add_trace(
        go.Bar(
            x=w_vol.index,
            y=vol_arr,
            name="주봉 거래량",
            marker=dict(color=vol_colors, opacity=0.75),
            hovertemplate="날짜: %{x|%Y-%m-%d}<br>거래량: %{y:,.0f}주<extra></extra>",
        ),
        row=2,
        col=1,
    )
    fig.add_trace(
        go.Scatter(
            x=w_vol_ma4.index,
            y=w_vol_ma4.to_numpy(dtype=float),
            mode="lines",
            name="4주 평균 거래량",
            line=dict(color="#38bdf8", width=1.5, dash="dot"),
            hovertemplate="날짜: %{x|%Y-%m-%d}<br>4주 평균 거래량: %{y:,.0f}주<extra></extra>",
        ),
        row=2,
        col=1,
    )

    mrs_arr = mrs_trend.to_numpy(dtype=float)
    mrs_finite = mrs_arr[np.isfinite(mrs_arr)]
    if mrs_finite.size > 0:
        min_v = float(np.min(mrs_finite))
        max_v = float(np.max(mrs_finite))
        abs_bound = max(abs(min_v), abs(max_v), 5.0)
        mrs_y_min = -abs_bound * 1.15
        mrs_y_max = abs_bound * 1.15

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
            line=dict(color="#38bdf8", width=1.2, dash="solid"),
            row=3,
            col=1,
        )
    else:
        mrs_y_min, mrs_y_max = -15.0, 15.0

    fig.add_trace(
        go.Scatter(
            x=mrs_trend.index,
            y=mrs_trend.values,
            mode="lines",
            name="Mansfield RS (vs KOSPI)",
            line=dict(color="#eab308", width=2.0),
            connectgaps=True,
            customdata=rs_1w.reindex(mrs_trend.index).to_numpy(dtype=float),
            hovertemplate=(
                "날짜: %{x|%Y-%m-%d}<br>"
                "Mansfield RS: %{y:+.2f}%<br>"
                "1주 등락률 비율: %{customdata:.2f}<extra></extra>"
            ),
        ),
        row=3,
        col=1,
    )

    ma30_str = f"{item['curr_ma30']:,.0f}" if pd.notna(item["curr_ma30"]) else "-"
    mrs_str = f"{item['curr_rs']:+.2f}%" if pd.notna(item["curr_rs"]) else "-"
    vol_ratio_str = f"{item.get('vol_ratio_4w', 0.0):.2f}배"
    footer_summary = (
        f"시장/섹터: {item['sector']} | 현재가: {item['curr_price']:,.0f}원 | "
        f"30주선: {ma30_str}원 ({item['dist_pct']:+.2f}%) | 거래량(4주평균비): {vol_ratio_str} | "
        f"Mansfield RS: {mrs_str}"
    )

    fig.add_annotation(
        x=0.0,
        y=-0.28,
        xref="paper",
        yref="paper",
        text=footer_summary,
        showarrow=False,
        xanchor="left",
        yanchor="top",
        font=dict(size=11, color="#94a3b8"),
    )

    fig.update_layout(
        title=dict(
            text=f"<b>{item['name']}</b> ({item['code']})",
            font=dict(size=15, color="#f8fafc"),
            x=0.02,
            y=0.97,
        ),
        paper_bgcolor="#0f172a",
        plot_bgcolor="#0f172a",
        height=550,
        margin=dict(l=55, r=20, t=68, b=86),
        legend=dict(
            orientation="h",
            yanchor="bottom",
            y=1.01,
            xanchor="right",
            x=1.0,
            font=dict(size=10, color="#e2e8f0"),
        ),
        xaxis=dict(
            showgrid=True,
            gridcolor="#1e293b",
            tickfont=dict(color="#cbd5e1", size=10),
        ),
        xaxis2=dict(
            showgrid=True,
            gridcolor="#1e293b",
            tickfont=dict(color="#cbd5e1", size=10),
        ),
        xaxis3=dict(
            tickformat="%Y-%m-%d",
            tickangle=-30,
            showgrid=True,
            gridcolor="#1e293b",
            tickfont=dict(color="#cbd5e1", size=10),
        ),
        yaxis=dict(
            title=dict(text="가격 (원)", font=dict(size=10, color="#94a3b8")),
            showgrid=True,
            gridcolor="#1e293b",
            tickformat=",",
            tickfont=dict(color="#cbd5e1", size=10),
        ),
        yaxis2=dict(
            title=dict(text="거래량", font=dict(size=10, color="#94a3b8")),
            showgrid=True,
            gridcolor="#1e293b",
            tickformat=",",
            tickfont=dict(color="#cbd5e1", size=9.5),
        ),
        yaxis3=dict(
            title=dict(text="Mansfield RS (%)", font=dict(size=10, color="#facc15")),
            showgrid=True,
            gridcolor="#1e293b",
            ticksuffix="%",
            tickformat=".1f",
            autorange=False,
            range=[mrs_y_min, mrs_y_max],
            tickfont=dict(color="#facc15", size=9.5),
        ),
    )
    return fig


def _render_etf_title_with_bubble(item: dict) -> None:
    """ETF 제목에 마우스를 올리면 소속 주요 기업들이 말풍선으로 표시되는 헤더 렌더링"""
    safe_name = (
        item["name"].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    )
    safe_sector = (
        item["sector"].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    )
    safe_stage = (
        item["stage"].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    )
    safe_holdings = (
        item["holdings"].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    )
    stage_color = item["stage_color"]

    breakout_badge = ""
    if item.get("is_breakout"):
        breakout_badge = """
        <span style="
          background-color: #f59e0b;
          color: #0f172a;
          padding: 2px 8px;
          border-radius: 10px;
          font-size: 11px;
          font-weight: 800;
          flex-shrink: 0;
          margin-left: 8px;
        ">돌파</span>
        """

    html = f"""
    <style>
      .etf-stage-header-wrap {{
        position: relative;
        display: flex;
        justify-content: space-between;
        align-items: center;
        background-color: #1e293b;
        border-left: 5px solid {stage_color};
        padding: 9px 14px;
        border-radius: 8px;
        margin-bottom: 6px;
        cursor: help;
      }}
      .etf-stage-title-text {{
        color: #f8fafc;
        font-weight: 700;
        font-size: 14px;
        border-bottom: 1px dotted #94a3b8;
        padding-bottom: 1px;
      }}
      .etf-stage-header-wrap:hover .etf-stage-title-text {{
        color: #fbbf24;
        border-bottom-color: #fbbf24;
      }}
      .etf-stage-popup-card {{
        display: none;
        position: absolute;
        top: 108%;
        left: 12px;
        background-color: #020617;
        color: #f8fafc;
        border: 1px solid #38bdf8;
        border-radius: 10px;
        padding: 10px 14px;
        font-size: 12.5px;
        line-height: 1.5;
        width: max-content;
        max-width: 360px;
        white-space: normal;
        box-shadow: 0 12px 28px rgba(0, 0, 0, 0.75);
        z-index: 9999;
        pointer-events: none;
      }}
      .etf-stage-popup-card::before {{
        content: "";
        position: absolute;
        bottom: 100%;
        left: 24px;
        border-width: 6px;
        border-style: solid;
        border-color: transparent transparent #38bdf8 transparent;
      }}
      .etf-stage-header-wrap:hover .etf-stage-popup-card {{
        display: block;
      }}
      .etf-stage-badge {{
        background-color: {stage_color};
        color: #ffffff;
        padding: 2px 10px;
        border-radius: 12px;
        font-size: 12px;
        font-weight: 700;
        flex-shrink: 0;
        margin-left: 8px;
      }}
    </style>
    <div class="etf-stage-header-wrap">
      <div style="display: flex; align-items: center; flex-wrap: wrap;">
        <span class="etf-stage-title-text">[{safe_sector}] {safe_name}</span>
        {breakout_badge}
      </div>
      <span class="etf-stage-badge">{safe_stage}</span>
      <div class="etf-stage-popup-card">
        <div style="font-weight:700; color:#38bdf8; margin-bottom:4px;">{safe_name} 주요 구성 기업</div>
        <div style="color:#f8fafc;">{safe_holdings}</div>
      </div>
    </div>
    """
    st.markdown(html, unsafe_allow_html=True)


def _find_or_install_korean_font_path() -> str | None:
    """PDF 생성 시 한글이 깨지지 않도록 TTF/OTF 한글 폰트 경로를 탐색하거나 설치"""
    here = Path(__file__).resolve()
    candidate_paths = [
        here.parent / "fonts" / "NanumGothic.ttf",
        here.parent.parent / "fonts" / "NanumGothic.ttf",
        here.parent / "NanumGothic.ttf",
        here.parent.parent / "NanumGothic.ttf",
        here.parent / "fonts" / "NotoSansKR-Regular.ttf",
        here.parent.parent / "fonts" / "NotoSansKR-Regular.ttf",
        Path("C:/Windows/Fonts/malgun.ttf"),
        Path("C:/Windows/Fonts/NanumGothic.ttf"),
        Path("/System/Library/Fonts/AppleSDGothicNeo.ttc"),
        Path("/usr/share/fonts/truetype/nanum/NanumGothic.ttf"),
        Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
    ]

    for p in candidate_paths:
        if p.exists():
            return str(p)

    kr_keywords = (
        "nanum",
        "malgun",
        "noto sans cjk",
        "applegothic",
        "applesdgothic",
        "unbatang",
        "baekmuk",
    )
    for f in fm.fontManager.ttflist:
        low_name = (f.name or "").lower()
        if any(k in low_name for k in kr_keywords) and Path(f.fname).exists():
            return f.fname

    if sys.platform.startswith("linux"):
        try:
            subprocess.run(
                ["apt-get", "update", "-qq"],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=20,
            )
            subprocess.run(
                ["apt-get", "install", "-y", "-qq", "fonts-nanum"],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=40,
            )
            for p in fm.findSystemFonts(fontpaths=["/usr/share/fonts"], fontext="ttf"):
                if "nanum" in Path(p).name.lower():
                    return p
        except Exception:
            pass

    return None


@st.cache_data(ttl=1800, show_spinner=False)
def _generate_pdf_bytes(items_serializable: list[dict], run_date_str: str) -> bytes:
    """
    PDF 각 종목에 상단(주봉 종가 & 30주선), 중단(거래량 & 4주 평균 거래량),
    하단(Mansfield RS) 3단 차트와 겹치지 않는 크기의 제목 및 '돌파' 표시를 렌더링
    """
    font_path = _find_or_install_korean_font_path()
    kr_prop = fm.FontProperties(fname=font_path) if font_path else None

    if font_path:
        try:
            fm.fontManager.addfont(font_path)
            registered_name = fm.FontProperties(fname=font_path).get_name()
            plt.rcParams["font.family"] = registered_name
        except Exception:
            pass

    plt.rcParams["axes.unicode_minus"] = False
    buf = BytesIO()

    with PdfPages(buf) as pdf:
        per_page = 2
        total_pages = max(1, (len(items_serializable) + per_page - 1) // per_page)

        for page_idx in range(total_pages):
            batch = items_serializable[page_idx * per_page : (page_idx + 1) * per_page]
            fig = plt.figure(figsize=(11.69, 6.8))
            fig.patch.set_facecolor("#ffffff")
            outer_gs = fig.add_gridspec(1, 2, wspace=0.22, left=0.06, right=0.98, top=0.87, bottom=0.10)

            title_text = (
                f"섹터별 주봉 4단계 · 거래량 & Mansfield RS 리포트  |  "
                f"기준일: {run_date_str}  ({page_idx + 1}/{total_pages})"
            )
            if kr_prop:
                fig.suptitle(title_text, fontsize=11, fontweight="bold", y=0.96, fontproperties=kr_prop)
            else:
                fig.suptitle(title_text, fontsize=11, fontweight="bold", y=0.96)

            for idx in range(2):
                sub_gs = outer_gs[0, idx].subgridspec(3, 1, height_ratios=[2.2, 0.9, 1.1], hspace=0.14)
                ax_top = fig.add_subplot(sub_gs[0, 0])
                ax_vol = fig.add_subplot(sub_gs[1, 0], sharex=ax_top)
                ax_bot = fig.add_subplot(sub_gs[2, 0], sharex=ax_top)

                if idx >= len(batch):
                    ax_top.axis("off")
                    ax_vol.axis("off")
                    ax_bot.axis("off")
                    continue

                item = batch[idx]
                dates = pd.to_datetime(item["dates"])
                closes = np.array(item["closes"], dtype=float)
                vols = np.array(item.get("vols", [0.0] * len(dates)), dtype=float)
                vol_ma4 = np.array(item.get("vol_ma4", [0.0] * len(dates)), dtype=float)
                ma30 = np.array(item["ma30"], dtype=float)
                stages = item.get("stages", ["데이터 부족"] * len(dates))
                mrs_vals = (
                    pd.Series(item.get("rs", [0.0] * len(dates)), dtype=float)
                    .interpolate(method="linear", limit_direction="both")
                    .to_numpy(dtype=float)
                )

                for i in range(len(dates) - 1):
                    st_lbl = stages[i]
                    style = STAGE_VISUAL_STYLE.get(st_lbl, STAGE_VISUAL_STYLE["데이터 부족"])
                    ax_top.axvspan(dates[i], dates[i + 1], color=style["pdf_fill"], alpha=0.12, lw=0)
                    ax_top.plot(
                        dates[i : i + 2],
                        closes[i : i + 2],
                        color=style["pdf_fill"],
                        linewidth=1.5,
                    )

                ax_top.plot(dates, ma30, color="#ea580c", linewidth=1.4, linestyle="--", label="30주선")

                if item.get("is_breakout") and len(dates) > 0:
                    ax_top.scatter([dates[-1]], [closes[-1]], color="#f59e0b", edgecolor="#111827", s=36, zorder=5)
                    brk_box = ax_top.text(
                        0.03,
                        0.84,
                        "돌파",
                        transform=ax_top.transAxes,
                        fontsize=8,
                        fontweight="bold",
                        color="#111827",
                        bbox=dict(boxstyle="round,pad=0.22", facecolor="#fbbf24", edgecolor="#b45309", lw=0.8),
                    )
                    if kr_prop and brk_box:
                        brk_box.set_fontproperties(kr_prop)

                mrs_str = f"{item['curr_rs']:+.2f}%" if pd.notna(item.get("curr_rs", np.nan)) else "-"
                short_name = str(item["name"])[:15]
                sub_title = (
                    f"{short_name} [{item['stage'][:4]}] "
                    f"{item['curr_price']:,.0f}원 | 30주 {item['dist_pct']:+.1f}% | RS {mrs_str}"
                )
                if kr_prop:
                    ax_top.set_title(sub_title, fontsize=7.6, fontweight="bold", pad=5, loc="left", fontproperties=kr_prop)
                else:
                    ax_top.set_title(sub_title, fontsize=7.6, fontweight="bold", pad=5, loc="left")

                ax_top.tick_params(axis="x", labelbottom=False)
                ax_top.tick_params(axis="y", labelsize=7)
                ax_top.grid(True, linestyle="--", alpha=0.3)

                leg = ax_top.legend(loc="upper right", fontsize=6.5, frameon=True)
                if kr_prop and leg:
                    for txt in leg.get_texts():
                        txt.set_fontproperties(kr_prop)

                # 중단: 거래량 & 4주 평균 거래량
                prev_c = np.roll(closes, 1)
                prev_c[0] = closes[0] if len(closes) > 0 else 0.0
                bar_colors = ["#22c55e" if c >= p else "#ef4444" for c, p in zip(closes, prev_c)]
                ax_vol.bar(dates, vols, width=4.2, color=bar_colors, alpha=0.68)
                ax_vol.plot(dates, vol_ma4, color="#0284c7", linewidth=1.0, linestyle=":")
                vol_lbl = ax_vol.set_ylabel("거래량", fontsize=7, color="#334155")
                if kr_prop and vol_lbl:
                    vol_lbl.set_fontproperties(kr_prop)
                ax_vol.tick_params(axis="x", labelbottom=False)
                ax_vol.tick_params(axis="y", labelsize=6.5)
                ax_vol.grid(True, linestyle="--", alpha=0.25)

                # 하단: Mansfield RS
                ax_bot.axhline(0.0, color="#2563eb", linewidth=0.8, linestyle="-", alpha=0.8)
                ax_bot.plot(dates, mrs_vals, color="#b45309", linewidth=1.2, label="Mansfield RS")
                mrs_finite = mrs_vals[np.isfinite(mrs_vals)]
                if mrs_finite.size > 0:
                    abs_b = max(abs(float(np.min(mrs_finite))), abs(float(np.max(mrs_finite))), 5.0)
                    ax_bot.set_ylim(-abs_b * 1.15, abs_b * 1.15)
                ax_bot.set_ylabel("RS (%)", fontsize=7, color="#92400e")
                ax_bot.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m"))
                ax_bot.xaxis.set_major_locator(mdates.MonthLocator(interval=5))
                ax_bot.tick_params(axis="x", labelsize=7, rotation=20)
                ax_bot.tick_params(axis="y", labelsize=6.5)
                ax_bot.grid(True, linestyle="--", alpha=0.25)

                ma30_str = f"{item['curr_ma30']:,.0f}" if pd.notna(item.get("curr_ma30", np.nan)) else "-"
                foot_txt = (
                    f"{item['sector']} | 30주선 {ma30_str}원 | "
                    f"거래량 {item.get('vol_ratio_4w', 0.0):.1f}배"
                )
                foot_obj = ax_bot.text(
                    0.0,
                    -0.46,
                    foot_txt,
                    transform=ax_bot.transAxes,
                    fontsize=6.8,
                    color="#475569",
                )
                if kr_prop and foot_obj:
                    foot_obj.set_fontproperties(kr_prop)

            pdf.savefig(fig, dpi=150)
            plt.close(fig)

    buf.seek(0)
    return buf.getvalue()


def render():
    now = datetime.now(KST)
    run_date_str = now.strftime("%Y-%m-%d")
    file_date_str = now.strftime("%Y%m%d")
    run_timestamp = now.strftime("%Y-%m-%d %H:%M:%S (KST)")

    col_head, col_refresh = st.columns([8, 2])
    with col_head:
        st.markdown("## 📊 섹터별 주식단계 분석 (4단계 구간 & Mansfield RS)")
        st.caption(
            f"주식 단계 오름차순(1단계 → 4단계) 정렬 | Mansfield RS = 코스피 대비 52주 이동평균 상대강도(%) | 조회 시각: {run_timestamp}"
        )
    with col_refresh:
        if st.button("🔄 데이터 새로고침", key="refresh_sector_price_stage"):
            st.cache_data.clear()
            st.rerun()

    normalized_tickers, pre_names = _normalize_tickers_and_names(etf_tickers, {})

    with st.spinner("최근 ETF 및 코스피 주가 데이터를 불러와 4단계 구간과 Mansfield RS를 계산하는 중입니다..."):
        df_daily, df_vol_daily, mapped_names, kospi_daily = _load_3y_etf_prices_and_volumes(normalized_tickers)
        _, merged_names = _normalize_tickers_and_names(etf_tickers, {**pre_names, **mapped_names})
        all_items = _prepare_weekly_stage_items(df_daily, df_vol_daily, normalized_tickers, merged_names, kospi_daily)

    if not all_items:
        st.warning("표시할 ETF 주가 데이터가 없습니다. 네트워크 상태 또는 종목 구성을 확인해 주세요.")
        return

    sectors = ["전체"] + sorted(list({item["sector"] for item in all_items}))
    stages = [
        "전체",
        "1단계 (바닥/기초)",
        "2단계 (상승 국면)",
        "3단계 (천장/횡보)",
        "4단계 (하락 국면)",
    ]

    col_f1, col_f2, col_pdf = st.columns([3, 3, 4])
    with col_f1:
        selected_sector = st.selectbox("대분류 섹터 필터", sectors, index=0, key="stage_sector_filter")
    with col_f2:
        selected_stage = st.selectbox("주식 단계 필터", stages, index=0, key="stage_phase_filter")

    filtered_items = [
        item
        for item in all_items
        if (selected_sector == "전체" or item["sector"] == selected_sector)
        and (selected_stage == "전체" or item["stage"] == selected_stage)
    ]
    filtered_items.sort(key=lambda x: (x["stage_order"], -x["dist_pct"], x["name"]))

    serializable_for_pdf = [
        {
            "ticker": it["ticker"],
            "code": it["code"],
            "name": it["name"],
            "sector": it["sector"],
            "stage": it["stage"],
            "stage_order": it["stage_order"],
            "curr_price": it["curr_price"],
            "curr_ma30": it["curr_ma30"],
            "curr_rs": it["curr_rs"],
            "dist_pct": it["dist_pct"],
            "is_breakout": it["is_breakout"],
            "vol_ratio_4w": it["vol_ratio_4w"],
            "dates": [d.strftime("%Y-%m-%d") for d in it["weekly_close"].index],
            "closes": it["weekly_close"].tolist(),
            "vols": it["weekly_vol"].tolist(),
            "vol_ma4": [float(v) if pd.notna(v) else 0.0 for v in it["weekly_vol_ma4"].tolist()],
            "ma30": it["ma30"].tolist(),
            "stages": it["stage_series"].tolist(),
            "rs": [float(v) if pd.notna(v) else 0.0 for v in it["rs"].tolist()],
        }
        for it in filtered_items
    ]

    pdf_filename = f"섹터별_주식단계_{file_date_str}.pdf"
    with col_pdf:
        st.markdown("<div style='height: 28px;'></div>", unsafe_allow_html=True)
        if serializable_for_pdf:
            pdf_bytes = _generate_pdf_bytes(serializable_for_pdf, run_date_str)
            st.download_button(
                label=f"📥 PDF 다운로드 ({pdf_filename})",
                data=pdf_bytes,
                file_name=pdf_filename,
                mime="application/pdf",
                use_container_width=True,
                key="download_sector_stage_pdf",
            )

    if not filtered_items:
        st.info("선택한 필터 조건에 해당하는 ETF가 없습니다.")
        return

    with st.expander(f"📋 섹터별 주식단계 요약표 보기 (총 {len(filtered_items)}개 ETF · 단계 오름차순)", expanded=False):
        summary_df = pd.DataFrame([
            {
                "주식 단계": it["stage"],
                "돌파 여부": "돌파" if it.get("is_breakout") else "-",
                "대분류 섹터": it["sector"],
                "ETF명": it["name"],
                "주요 구성 기업": it["holdings"],
                "종목코드": it["code"],
                "현재가(원)": f"{it['curr_price']:,.0f}",
                "30주 이동평균(원)": f"{it['curr_ma30']:,.0f}" if pd.notna(it["curr_ma30"]) else "-",
                "30주선 대비(%)": f"{it['dist_pct']:+.2f}%",
                "거래량(4주평균비)": f"{it.get('vol_ratio_4w', 0.0):.2f}배",
                "Mansfield RS(%)": f"{it['curr_rs']:+.2f}%" if pd.notna(it["curr_rs"]) else "-",
                "1주 등락률 비율": f"{it['curr_rs_1w']:.2f}" if pd.notna(it.get("curr_rs_1w", np.nan)) else "-",
            }
            for it in filtered_items
        ])
        st.dataframe(summary_df, use_container_width=True, hide_index=True)

    st.markdown("---")

    # 한 화면(한 행)에 ETF 2개씩 나란히 배치 (주식 단계 오름차순)
    for i in range(0, len(filtered_items), 2):
        cols = st.columns(2)
        for col_idx in range(2):
            item_idx = i + col_idx
            if item_idx >= len(filtered_items):
                break

            item = filtered_items[item_idx]
            with cols[col_idx]:
                _render_etf_title_with_bubble(item)
                fig = _build_plotly_weekly_chart(item)
                st.plotly_chart(fig, use_container_width=True, key=f"chart_{item['code']}_{item_idx}")
