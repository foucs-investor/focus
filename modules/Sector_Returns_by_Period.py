from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
import io
import re
import urllib.parse
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import requests
import streamlit as st

MENU_NAME = "기간별(월별) 섹터별 수익률"
KST = ZoneInfo("Asia/Seoul")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/533.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/533.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
}

# 한국 대표 섹터/업종 ETF 유니버스
CLEAN_SECTOR_ETF_UNIVERSE = [
    {"섹터": "에너지", "코드": "139250", "ETF명": "TIGER 200 에너지화학", "WI26": "WI100"},
    {"섹터": "화학", "코드": "305720", "ETF명": "KODEX 2차전지산업", "WI26": "WI110"},
    {"섹터": "비철,목재등", "코드": "117680", "ETF명": "KODEX 철강", "WI26": "WI200"},
    {"섹터": "철강", "코드": "117680", "ETF명": "KODEX 철강", "WI26": "WI210"},
    {"섹터": "건설,건축관련", "코드": "117700", "ETF명": "KODEX 건설", "WI26": "WI220"},
    {"섹터": "기계", "코드": "102960", "ETF명": "KODEX 기계장비", "WI26": "WI230"},
    {"섹터": "조선", "코드": "466920", "ETF명": "SOL 조선TOP3플러스", "WI26": "WI240"},
    {"섹터": "상사,자본재", "코드": "463250", "ETF명": "TIGER K방산&우주", "WI26": "WI250"},
    {"섹터": "운송", "코드": "140710", "ETF명": "KODEX 운송", "WI26": "WI260"},
    {"섹터": "자동차", "코드": "091180", "ETF명": "KODEX 자동차", "WI26": "WI300"},
    {"섹터": "화장품,의류,완구", "코드": "228790", "ETF명": "TIGER 화장품", "WI26": "WI310"},
    {"섹터": "호텔,레저서비스", "코드": "228800", "ETF명": "TIGER 여행레저", "WI26": "WI320"},
    {"섹터": "미디어,교육", "코드": "228810", "ETF명": "TIGER 미디어콘텐츠", "WI26": "WI330"},
    {"섹터": "소매(유통)", "코드": "227560", "ETF명": "TIGER 200 생활소비재", "WI26": "WI340"},
    {"섹터": "필수소비재", "코드": "266410", "ETF명": "KODEX 필수소비재", "WI26": "WI400"},
    {"섹터": "건강관리", "코드": "143860", "ETF명": "TIGER 헬스케어", "WI26": "WI410"},
    {"섹터": "은행", "코드": "091170", "ETF명": "KODEX 은행", "WI26": "WI500"},
    {"섹터": "증권", "코드": "102970", "ETF명": "KODEX 증권", "WI26": "WI510"},
    {"섹터": "보험", "코드": "140700", "ETF명": "KODEX 보험", "WI26": "WI520"},
    {"섹터": "소프트웨어", "코드": "157490", "ETF명": "TIGER 소프트웨어", "WI26": "WI600"},
    {"섹터": "IT하드웨어", "코드": "139260", "ETF명": "TIGER 200 IT", "WI26": "WI610"},
    {"섹터": "반도체", "코드": "091160", "ETF명": "KODEX 반도체", "WI26": "WI620"},
    {"섹터": "IT가전", "코드": "305540", "ETF명": "TIGER 2차전지테마", "WI26": "WI630"},
    {"섹터": "디스플레이", "코드": "139260", "ETF명": "TIGER 200 IT", "WI26": "WI640"},
    {"섹터": "통신서비스", "코드": "315270", "ETF명": "TIGER 200 커뮤니케이션서비스", "WI26": "WI700"},
    {"섹터": "유틸리티", "코드": "139280", "ETF명": "TIGER 경기방어", "WI26": "WI800"},
]

# 섹터별 대표 구성기업 (네이버 fchart 월봉 조회용)
SECTOR_CONSTITUENTS: dict[str, list[tuple[str, str]]] = {
    "에너지": [('096770', 'SK이노베이션'), ('010950', 'S-Oil'), ('078930', 'GS'), ('267250', 'HD현대'), ('009830', '한화솔루션'), ('336370', '씨에스윈드'), ('018670', 'SK가스'), ('011790', 'E1'), ('069620', '지역난방공사'), ('076340', '우진엔텍')],
    "화학": [('051910', 'LG화학'), ('003670', '포스코퓨처엠'), ('086520', '에코프로'), ('011170', '롯데케미칼'), ('016170', '금호석유'), ('009830', '한화솔루션'), ('006120', 'SKC'), ('010060', 'OCI홀딩스'), ('005070', '코스모신소재'), ('007860', '이수스페셜티케미컬')],
    "비철,목재등": [('010130', '고려아연'), ('105840', '풍산'), ('001470', '알루코'), ('009420', '한솔제지'), ('006800', '무림P&P'), ('028050', '동원시스템즈'), ('004170', '울촌화학'), ('002310', '아세아제지'), ('008800', '삼아알미늄'), ('251970', '펌텍코리아')],
    "철강": [('005490', 'POSCO홀딩스'), ('004020', '현대제철'), ('003000', '세아제강지주'), ('001430', '세아베스틸지주'), ('016380', 'KG스틸'), ('001230', '동국홀딩스'), ('001120', '대한제강'), ('004270', '휴스틸'), ('002710', 'TCC스틸'), ('000240', '고려제강')],
    "건설,건축관련": [('000720', '현대건설'), ('028050', '삼성E&A'), ('047040', '대우건설'), ('006360', 'GS건설'), ('375500', 'DL이앤씨'), ('294870', 'HDC현대산업개발'), ('002380', 'KCC'), ('011780', '한솔'), ('005850', 'LX하우시스')],
    "기계": [('034020', '두산에너빌리티'), ('267260', 'HD현대일렉트릭'), ('298040', '효성중공업'), ('006260', 'LS ELECTRIC'), ('064350', '현대로템'), ('024110', '두산밥캣'), ('443060', '레인보우로보틱스'), ('000150', '두산로보틱스'), ('042670', 'HD현대인프라코어'), ('001440', '대한전선')],
    "조선": [('009540', 'HD한국조선해양'), ('329180', 'HD현대중공업'), ('042660', '한화오션'), ('010140', '삼성중공업'), ('010620', 'HD현대미포'), ('372910', 'HD현대마린엔진'), ('012450', '한화엔진'), ('017900', '한국카본'), ('119430', '동성화인텍'), ('012690', '세진중공업')],
    "상사,자본재": [('012450', '한화에어로스페이스'), ('028260', '삼성물산'), ('047050', '포스코인터내셔널'), ('034730', 'SK'), ('006260', 'LG'), ('000150', '두산'), ('000880', '한화'), ('047810', '한국항공우주'), ('079550', 'LIG넥스원'), ('272210', '한화시스템')],
    "운송": [('011200', 'HMM'), ('003490', '대한항공'), ('086280', '현대글로비스'), ('000120', 'CJ대한통운'), ('028670', '팬오션'), ('180640', '한진칼'), ('089590', '제주항공'), ('091810', '티웨이항공'), ('047050', 'KSS해운'), ('002320', '한진')],
    "자동차": [('005380', '현대차'), ('000270', '기아'), ('012330', '현대모비스'), ('161390', '한국타이어앤테크놀로지'), ('204320', 'HL만도'), ('018880', '한온시스템'), ('011210', '현대위아'), ('011150', '에스엘'), ('002350', '금호타이어'), ('090350', '성우하이텍')],
    "화장품,의류,완구": [('090430', '아모레퍼시픽'), ('051900', 'LG생활건강'), ('161890', '한국콜마'), ('002790', '코스맥스'), ('383220', 'F&F'), ('111770', '영원무역'), ('105630', '한세실업'), ('021240', '코웨이'), ('263720', '브이티'), ('257720', '실리콘투')],
    "호텔,레저서비스": [('035250', '강원랜드'), ('034230', '파라다이스'), ('008770', '호텔신라'), ('039130', '하나투어'), ('047770', '롯데관광개발'), ('114090', 'GKL'), ('027710', '모두투어'), ('060000', '아난티'), ('317330', '골프존'), ('033500', '노랑풍선')],
    "미디어,교육": [('352820', '하이브'), ('035900', 'JYP Ent.'), ('041510', '에스엠'), ('122870', '와이지엔터테인먼트'), ('035760', 'CJ ENM'), ('253450', '스튜디오드래곤'), ('030000', '제일기획'), ('080220', '이노션'), ('216080', '메가스터디교육'), ('034120', 'SBS')],
    "소매(유통)": [('004170', '신세계'), ('139480', '이마트'), ('023530', '롯데쇼핑'), ('069960', '현대백화점'), ('282330', 'BGF리테일'), ('007070', 'GS리테일'), ('057050', '현대홈쇼핑'), ('005420', '광주신세계'), ('006650', '세이브존I&C'), ('093370', '한화갤러리아')],
    "필수소비재": [('033780', 'KT&G'), ('003230', '삼양식품'), ('097950', 'CJ제일제당'), ('271560', '오리온'), ('004370', '농심'), ('007310', '오뚜기'), ('280360', '롯데웰푸드'), ('005800', '동서'), ('000080', '하이트진로'), ('005180', '빙그레')],
    "건강관리": [('207940', '삼성바이오로직스'), ('068270', '셀트리온'), ('196170', '알테오젠'), ('000100', '유한양행'), ('028300', 'HLB'), ('326030', 'SK바이오팜'), ('128940', '한미약품'), ('141080', '리가켐바이오'), ('214450', '파마리서치'), ('039030', '클래시스')],
    "은행": [('105560', 'KB금융'), ('055550', '신한지주'), ('086790', '하나금융지주'), ('316140', '우리금융지주'), ('024110', '기업은행'), ('323410', '카카오뱅크'), ('138930', 'BNK금융지주'), ('175330', 'JB금융지주'), ('139130', 'DGB금융지주'), ('029780', '삼성카드')],
    "증권": [('008560', '메리츠금융지주'), ('006800', '미래에셋증권'), ('071050', '한국금융지주'), ('005940', 'NH투자증권'), ('016360', '삼성증권'), ('039490', '키움증권'), ('003540', '대신증권'), ('003470', '유안타증권'), ('001530', '한화투자증권'), ('030610', '교보증권')],
    "보험": [('000810', '삼성화재'), ('032830', '삼성생명'), ('005830', 'DB손해보험'), ('001450', '현대해상'), ('088350', '한화생명'), ('003690', '코리안리'), ('082640', '미래에셋생명'), ('082800', '동양생명'), ('000540', '한화손해보험'), ('000500', '흥국화재')],
    "소프트웨어": [('035420', 'NAVER'), ('035720', '카카오'), ('259960', '크래프톤'), ('018260', '삼성에스디에스'), ('036570', '엔씨소프트'), ('263750', '넷마블'), ('012510', '더존비즈온'), ('036530', '카카오페이'), ('308100', '현대오토에버')],
    "IT하드웨어": [('009150', '삼성전기'), ('011070', 'LG이노텍'), ('036670', '심텍'), ('353200', '대덕전자'), ('049070', '비에이치'), ('137400', '파크시스템스'), ('067310', '고영'), ('336570', '인텔리안테크'), ('065450', 'RFHIC')],
    "반도체": [('005930', '삼성전자'), ('000660', 'SK하이닉스'), ('042700', '한미반도체'), ('058470', '리노공업'), ('403870', 'HPSP'), ('082920', '이오테크닉스'), ('033690', '주성엔지니어링'), ('313680', '솔브레인'), ('005290', '동진쎄미켐'), ('099340', '원익IPS')],
    "IT가전": [('373220', 'LG에너지솔루션'), ('006400', '삼성SDI'), ('066570', 'LG전자'), ('086520', '에코프로'), ('247540', '엘앤에프'), ('348370', '엔켐'), ('036930', '피엔티'), ('365330', '더블유씨피'), ('136480', '두산퓨얼셀'), ('009150', '삼화콘덴서')],
    "디스플레이": [('034220', 'LG디스플레이'), ('078600', 'LX세미콘'), ('095610', '덕산네오룩스'), ('080580', '이녹스첨단소재'), ('046890', '서울반도체'), ('089030', 'AP시스템'), ('033690', '주성엔지니어링'), ('030530', '원익IPS'), ('052710', '선익시스템'), ('213500', '토비스')],
    "통신서비스": [('017670', 'SK텔레콤'), ('030200', 'KT'), ('032640', 'LG유플러스'), ('039310', '세종텔레콤'), ('011500', '인스코비'), ('036190', '와이어블')],
    "유틸리티": [('015760', '한국전력'), ('036460', '한국가스공사'), ('052690', '한전기술'), ('051600', '한전KPS'), ('004690', '삼천리'), ('017390', '서울가스'), ('069620', '지역난방공사'), ('153710', '경동도시가스'), ('012860', '한전산업'), ('033050', '인천도시가스')],
}


def _fetch_fchart_monthly_closes(code: str, count: int = 30) -> dict[str, float]:
    url = (
        f"https://fchart.stock.naver.com/sise.nhn"
        f"?symbol={code}&timeframe=month&count={count}&requestType=0"
    )
    closes: dict[str, float] = {}
    try:
        r = requests.get(url, headers=HEADERS, timeout=10)
        if r.status_code != 200 or "<item data=" not in r.text:
            return {}
        for item in re.findall(r'<item data="([^"]+)"', r.text):
            parts = item.split("|")
            if len(parts) < 5:
                continue
            ymd = re.sub(r"[^0-9]", "", parts[0].strip())
            if len(ymd) < 6:
                continue
            ym = f"{ymd[:4]}-{ymd[4:6]}"
            try:
                px = float(parts[4].replace(",", "").strip())
                if px > 0:
                    closes[ym] = px
            except ValueError:
                continue
    except Exception:
        return {}
    return closes


def _fetch_yfinance_monthly_closes(code: str) -> dict[str, float]:
    try:
        import yfinance as yf
    except ImportError:
        return {}

    closes: dict[str, float] = {}
    for suffix in (".KS", ".KQ"):
        ticker = f"{code}{suffix}"
        try:
            df = yf.download(ticker, period="2y", interval="1mo", progress=False, auto_adjust=True)
            if df is None or df.empty:
                continue
            close_col = df["Close"]
            if isinstance(close_col, pd.DataFrame):
                close_col = close_col.iloc[:, 0]
            for dt_idx, val in close_col.dropna().items():
                ym = pd.Timestamp(dt_idx).strftime("%Y-%m")
                px = float(val)
                if px > 0:
                    closes[ym] = px
            if len(closes) >= 2:
                return closes
        except Exception:
            continue
    return closes


@st.cache_data(ttl=3600 * 3, show_spinner=False)
def fetch_monthly_returns_by_code(code: str, months_back: int = 6) -> tuple[dict[str, float], str]:
    closes = _fetch_fchart_monthly_closes(code, count=max(18, months_back + 8))
    source = "naver_fchart"
    if len(closes) < 2:
        closes = _fetch_yfinance_monthly_closes(code)
        source = "yfinance"

    if len(closes) < 2:
        return {}, "none"

    ordered_yms = sorted(closes.keys())
    rets: dict[str, float] = {}
    for i in range(1, len(ordered_yms)):
        prev_ym, cur_ym = ordered_yms[i - 1], ordered_yms[i]
        prev_px, cur_px = closes[prev_ym], closes[cur_ym]
        if prev_px > 0:
            rets[cur_ym] = round((cur_px / prev_px - 1.0) * 100.0, 2)
    return rets, source


def _build_wide_table(df_long: pd.DataFrame, target_yms: list[str]) -> pd.DataFrame:
    df_wide = df_long.pivot_table(index="업종명", columns="월", values="수익률(%)", aggfunc="mean").reset_index()
    for ym in target_yms:
        if ym not in df_wide.columns:
            df_wide[ym] = np.nan

    df_wide["기간평균(%)"] = df_wide[target_yms].mean(axis=1).round(2)

    def _cum_ret(row):
        vals = [row[ym] for ym in target_yms if pd.notna(row[ym])]
        if not vals:
            return np.nan
        acc = 1.0
        for v in vals:
            acc *= (1.0 + float(v) / 100.0)
        return round((acc - 1.0) * 100.0, 2)

    df_wide["기간누적(%)"] = df_wide.apply(_cum_ret, axis=1)
    df_wide = df_wide[["업종명"] + target_yms + ["기간평균(%)", "기간누적(%)"]]
    return df_wide.sort_values(by="기간평균(%)", ascending=False).reset_index(drop=True)


@st.cache_data(ttl=3600 * 3, show_spinner=False)
def fetch_monthly_closes_by_code(code: str, count: int = 48) -> dict[str, float]:
    closes = _fetch_fchart_monthly_closes(code, count=count)
    if len(closes) < 2:
        closes = _fetch_yfinance_monthly_closes(code)
    return closes


@st.cache_data(ttl=3600 * 3, show_spinner=False)
def fetch_index_monthly_closes(symbol: str, count: int = 48) -> dict[str, float]:
    return _fetch_fchart_index_monthly_closes(symbol, count=count)


def _compute_mansfield_rs(
    target_closes: dict[str, float],
    bench_closes: dict[str, float],
    target_yms: list[str],
    lookback: int = 12,
) -> pd.Series:
    common_yms = sorted(set(target_closes.keys()) & set(bench_closes.keys()))
    if not common_yms:
        return pd.Series(dtype=float)

    ratio = pd.Series(
        {ym: target_closes[ym] / bench_closes[ym] for ym in common_yms if bench_closes[ym] > 0},
        dtype=float,
    )
    if ratio.empty:
        return pd.Series(dtype=float)

    win = min(max(int(lookback), 2), len(ratio))
    rs_ma = ratio.rolling(window=win, min_periods=2).mean()
    mansfield_rs = ((ratio / rs_ma) - 1.0) * 100.0
    if target_yms:
        mansfield_rs = mansfield_rs.reindex(target_yms)
    return mansfield_rs


def _fetch_fchart_index_monthly_closes(symbol: str, count: int = 30) -> dict[str, float]:
    url = (
        f"https://fchart.stock.naver.com/sise.nhn"
        f"?symbol={symbol}&timeframe=month&count={count}&requestType=0"
    )
    closes: dict[str, float] = {}
    try:
        r = requests.get(url, headers=HEADERS, timeout=10)
        if r.status_code != 200 or "<item data=" not in r.text:
            return {}
        for item in re.findall(r'<item data="([^"]+)"', r.text):
            parts = item.split("|")
            if len(parts) < 5:
                continue
            ymd = re.sub(r"[^0-9]", "", parts[0].strip())
            if len(ymd) < 6:
                continue
            ym = f"{ymd[:4]}-{ymd[4:6]}"
            try:
                px = float(parts[4].replace(",", "").strip())
                if px > 0:
                    closes[ym] = px
            except ValueError:
                continue
    except Exception:
        return {}
    return closes


@st.cache_data(ttl=3600 * 3, show_spinner=False)
def fetch_index_monthly_returns(symbol: str, months_back: int = 6) -> dict[str, float]:
    closes = _fetch_fchart_index_monthly_closes(symbol, count=max(18, months_back + 8))
    if len(closes) < 2:
        return {}
    ordered_yms = sorted(closes.keys())
    rets: dict[str, float] = {}
    for i in range(1, len(ordered_yms)):
        prev_ym, cur_ym = ordered_yms[i - 1], ordered_yms[i]
        prev_px, cur_px = closes[prev_ym], closes[cur_ym]
        if prev_px > 0:
            rets[cur_ym] = round((cur_px / prev_px - 1.0) * 100.0, 2)
    return rets


def build_monthly_top5_tables(
    df_long: pd.DataFrame,
    target_yms: list[str],
    top_n: int = 5,
    kospi_rets: dict[str, float] | None = None,
    kosdaq_rets: dict[str, float] | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    detail_rows = []
    for ym in target_yms:
        sub = df_long[df_long["월"] == ym].sort_values(by="수익률(%)", ascending=False).head(top_n).reset_index(drop=True)
        for rank_idx, r in sub.iterrows():
            detail_rows.append(
                {
                    "월": ym,
                    "순위": rank_idx + 1,
                    "업종명": r["업종명"],
                    "수익률(%)": round(float(r["수익률(%)"]), 2),
                }
            )
    df_detail = pd.DataFrame(detail_rows)

    kospi_rets = kospi_rets or {}
    kosdaq_rets = kosdaq_rets or {}

    pivot_rows = []

    kospi_row = {"순위": "코스피"}
    kosdaq_row = {"순위": "코스닥"}
    for ym in target_yms:
        k_val = kospi_rets.get(ym)
        q_val = kosdaq_rets.get(ym)
        kospi_row[ym] = f"{k_val:+.2f}%" if k_val is not None and pd.notna(k_val) else "-"
        kosdaq_row[ym] = f"{q_val:+.2f}%" if q_val is not None and pd.notna(q_val) else "-"
    pivot_rows.append(kospi_row)
    pivot_rows.append(kosdaq_row)

    for rank in range(1, top_n + 1):
        rec = {"순위": f"{rank}위"}
        for ym in target_yms:
            m = df_detail[(df_detail["월"] == ym) & (df_detail["순위"] == rank)]
            if not m.empty:
                r = m.iloc[0]
                rec[ym] = f"{r['업종명']} ({r['수익률(%)']:+.2f}%)"
            else:
                rec[ym] = "-"
        pivot_rows.append(rec)
    return pd.DataFrame(pivot_rows), df_detail


def collect_sector_etf_returns(months_back: int = 6, max_workers: int = 8):
    records: list[dict] = []
    source_counts: dict[str, int] = {}

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {
            executor.submit(fetch_monthly_returns_by_code, item["코드"], months_back): item
            for item in CLEAN_SECTOR_ETF_UNIVERSE
        }
        for fut in as_completed(futures):
            item = futures[fut]
            try:
                rets, src = fut.result()
                source_counts[src] = source_counts.get(src, 0) + 1
                for ym, val in rets.items():
                    records.append({"업종명": item["섹터"], "월": ym, "수익률(%)": val})
            except Exception:
                continue

    if not records:
        return pd.DataFrame(), pd.DataFrame(), [], source_counts

    df_all_long = pd.DataFrame(records)
    avail_yms = sorted(df_all_long["월"].unique().tolist())
    target_yms = avail_yms[-months_back:] if len(avail_yms) >= months_back else avail_yms
    df_long = df_all_long[df_all_long["월"].isin(target_yms)].copy()
    df_wide = _build_wide_table(df_long, target_yms)
    return df_wide, df_long, target_yms, source_counts


def _fetch_naver_sector_constituents(sector_name: str, limit: int = 20) -> list[tuple[str, str]]:
    """네이버 금융 업종/테마 페이지 및 ETF 구성종목(WIS/네이버)에서 섹터 구성종목 (코드, 종목명)을 수집합니다."""
    sector_to_no = {
        "IT가전": "263",
        "IT하드웨어": "266",
        "건강관리": "260",
        "건설": "262",
        "기계": "267",
        "디스플레이": "266",
        "미디어,교육": "282",
        "반도체": "266",
        "보험": "273",
        "비철금속": "274",
        "상사,자본재": "267",
        "소매(유통)": "278",
        "소프트웨어": "263",
        "에너지": "275",
        "운송": "268",
        "유틸리티": "275",
        "은행": "271",
        "자동차": "264",
        "조선": "265",
        "증권": "272",
        "철강": "274",
        "통신서비스": "263",
        "필수소비재": "278",
        "호텔,레저": "282",
        "화장품,의류": "278",
        "화학": "275",
    }
    seen: set[str] = set()
    out: list[tuple[str, str]] = []

    no = sector_to_no.get(sector_name)
    if no:
        url = f"https://finance.naver.com/sise/sise_group_detail.naver?type=upjong&no={no}"
        try:
            r = requests.get(url, headers=HEADERS, timeout=10)
            r.encoding = r.apparent_encoding or "euc-kr"
            if r.status_code == 200:
                html = r.text
                matches = re.findall(r'href="/item/main\.naver\?code=(\d{6})"[^>]*>([^<]+)</a>', html)
                for code, name in matches:
                    clean_name = re.sub(r"\s+", " ", name).strip()
                    if code in seen or not clean_name:
                        continue
                    seen.add(code)
                    out.append((code, clean_name))
                    if len(out) >= limit:
                        return out
        except Exception:
            pass

    # 업종 페이지가 비어 있거나 종목 수가 부족할 때 대표 섹터 ETF의 구성종목 API/페이지로 보완
    etf_item = next((x for x in CLEAN_SECTOR_ETF_UNIVERSE if x["섹터"] == sector_name), None)
    etf_code = etf_item["코드"] if etf_item else ""
    if etf_code:
        for api_url in (
            f"https://m.stock.naver.com/api/stock/{etf_code}/integration",
            f"https://finance.naver.com/item/main.naver?code={etf_code}",
        ):
            try:
                r = requests.get(api_url, headers=HEADERS, timeout=10)
                if r.status_code != 200:
                    continue
                if "integration" in api_url:
                    data = r.json()
                    cu_list = data.get("etfCuItems") or data.get("cuItems") or []
                    for row in cu_list:
                        code = re.sub(r"[^0-9]", "", str(row.get("itemCode") or row.get("code") or ""))
                        name = str(row.get("itemName") or row.get("name") or "").strip()
                        if len(code) == 6 and code not in seen and name:
                            seen.add(code)
                            out.append((code, name))
                            if len(out) >= limit:
                                return out
                else:
                    matches = re.findall(r'href="/item/main\.naver\?code=(\d{6})"[^>]*>([^<]+)</a>', r.text)
                    for code, name in matches:
                        clean_name = re.sub(r"\s+", " ", name).strip()
                        if code == etf_code or code in seen or not clean_name:
                            continue
                        seen.add(code)
                        out.append((code, clean_name))
                        if len(out) >= limit:
                            return out
            except Exception:
                continue
    return out


def get_sector_constituents(sector_name: str, limit: int = 5) -> list[tuple[str, str]]:
    base = list(SECTOR_CONSTITUENTS.get(sector_name, []))
    if len(base) < limit:
        dyn = _fetch_naver_sector_constituents(sector_name, limit=max(limit + 10, 25))
        seen = {c for c, _ in base}
        for c, n in dyn:
            if c not in seen:
                base.append((c, n))
                seen.add(c)
            if len(base) >= limit:
                break
    return base[:limit]


@st.cache_data(ttl=3600 * 3, show_spinner=False)
def collect_sector_constituent_returns(sector_name: str, target_yms: tuple[str, ...], limit: int = 5) -> pd.DataFrame:
    req_limit = max(int(limit), 1)
    items = get_sector_constituents(sector_name, limit=req_limit)
    if not items:
        return pd.DataFrame()

    months_back = len(target_yms) if target_yms else 3
    rows = []

    def _job(code: str, name: str):
        rets, src = fetch_monthly_returns_by_code(code, months_back=months_back)
        rec = {
            "종목코드": _tradingview_url(code),
            "종목명": name,
            "FnGuide": _fnguide_url(code),
            "출처링크": _source_url(src, code),
        }
        vals = []
        for ym in target_yms:
            v = rets.get(ym, np.nan)
            rec[ym] = v
            if pd.notna(v):
                vals.append(float(v))
        rec["기간평균(%)"] = round(sum(vals) / len(vals), 2) if vals else np.nan
        if vals:
            acc = 1.0
            for v in vals:
                acc *= (1.0 + v / 100.0)
            rec["기간누적(%)"] = round((acc - 1.0) * 100.0, 2)
        else:
            rec["기간누적(%)"] = np.nan
        return rec

    with ThreadPoolExecutor(max_workers=6) as ex:
        futs = [ex.submit(_job, code, name) for code, name in items]
        for f in as_completed(futs):
            try:
                rows.append(f.result())
            except Exception:
                continue

    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows)
    cols = ["종목코드", "종목명", "FnGuide"] + list(target_yms) + ["기간평균(%)", "기간누적(%)", "출처링크"]
    cols = [c for c in cols if c in df.columns]
    return df[cols].sort_values(by="기간평균(%)", ascending=False).reset_index(drop=True)


def to_excel_bytes(df_wide: pd.DataFrame, df_pivot: pd.DataFrame, df_detail: pd.DataFrame, df_const: pd.DataFrame | None = None) -> io.BytesIO:
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        df_pivot.to_excel(writer, index=False, sheet_name="월별_TOP5_요약")
        df_detail.to_excel(writer, index=False, sheet_name="월별_TOP5_상세")
        df_wide.to_excel(writer, index=False, sheet_name="전체섹터_월별수익률")
        if df_const is not None and not df_const.empty:
            df_const.drop(columns=["출처", "티커링크"], errors="ignore").to_excel(writer, index=False, sheet_name="선택섹터_구성기업")
        from openpyxl.styles import Alignment, Font, PatternFill

        fill = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
        font = Font(color="FFFFFF", bold=True)
        for ws in writer.sheets.values():
            for cell in ws[1]:
                cell.fill = fill
                cell.font = font
                cell.alignment = Alignment(horizontal="center", vertical="center")
            ws.freeze_panes = "A2"
            ws.auto_filter.ref = ws.dimensions
    output.seek(0)
    return output


def _tradingview_url(code: str) -> str:
    clean_code = re.sub(r"[^0-9A-Za-z]", "", str(code or "").strip())
    if not clean_code:
        return ""
    return f"https://kr.tradingview.com/chart/juv6fv8r/?symbol=KRX%3A{clean_code}"


def _fnguide_url(code: str) -> str:
    clean_code = re.sub(r"[^0-9A-Za-z]", "", str(code or "").strip())
    if not clean_code:
        return ""
    return f"https://wcomp.fnguide.com/?c_id=AA&menu_type=01&cmp_cd={clean_code}"


def _google_news_search_url(query: str, period: str = "w") -> str:
    clean_query = re.sub(r"\s+", " ", str(query or "").strip())
    if not clean_query:
        return ""
    params = {
        "q": clean_query,
        "newwindow": "1",
        "tbm": "nws",
        "source": "lnt",
        "tbs": f"qdr:{period}",
    }
    return f"https://www.google.com/search?{urllib.parse.urlencode(params)}"


def _source_url(source_key: str, code: str = "") -> str:
    if source_key == "naver_fchart":
        return (
            f"https://fchart.stock.naver.com/sise.nhn"
            f"?symbol={code}&timeframe=month&count=24&requestType=0"
            if code
            else "https://fchart.stock.naver.com/sise.nhn"
        )
    if source_key == "yfinance":
        return f"https://finance.yahoo.com/quote/{code}.KS" if code else "https://finance.yahoo.com/"
    return ""


def _extract_sector_from_cell(cell_val: str) -> str:
    if not cell_val or cell_val == "-":
        return ""
    s = str(cell_val).strip()
    if re.match(r"^[+-]?\d+(?:\.\d+)?%$", s):
        return ""
    m = re.match(r"^(.+?)\s*\([+-]?\d+(?:\.\d+)?%\)$", str(cell_val).strip())
    return m.group(1).strip() if m else str(cell_val).strip()


def render():
    st.title(f"📊 {MENU_NAME}")
    unique_codes = len({x["코드"] for x in CLEAN_SECTOR_ETF_UNIVERSE})
    st.caption(
        f"WI26 기준 **총 {len(CLEAN_SECTOR_ETF_UNIVERSE)}개 섹터** (매핑 ETF 코드 {unique_codes}종) 월봉 기반 "
        "**월별 TOP 5 요약표**와 **전체 섹터 월별 수익률 변화표**를 제공합니다. "
        "TOP 5 요약표의 섹터를 클릭(또는 선택)하면 해당 섹터 대표 기업들의 월별 수익률을 바로 확인할 수 있습니다."
    )

    c1, c2, c3 = st.columns([1.4, 1.2, 1.4])
    with c1:
        months_back = st.selectbox("분석 기간(개월)", options=[3, 6, 12], index=1, format_func=lambda x: f"최근 {x}개월")
    with c2:
        top_n = st.number_input("월별 상위 업종 수", min_value=1, max_value=15, value=5, step=1)
    with c3:
        st.write("")
        st.write("")
        b_col1, b_col2 = st.columns([2, 1])
        with b_col1:
            run_btn = st.button("🔄 섹터 월별 수익률 조회", type="primary", use_container_width=True)
        with b_col2:
            if st.button("🧹 캐시초기화", use_container_width=True):
                st.cache_data.clear()
                for k in list(st.session_state.keys()):
                    if k.startswith("sector_etf_"):
                        del st.session_state[k]
                st.rerun()

    universe_sig = f"{len(CLEAN_SECTOR_ETF_UNIVERSE)}_{'_'.join(x['섹터'] for x in CLEAN_SECTOR_ETF_UNIVERSE)}"
    sig = f"etf_{months_back}_{hash(universe_sig)}"
    if run_btn or st.session_state.get("sector_etf_sig") != sig:
        with st.spinner("대표 섹터 ETF 월별 수익률을 조회 중입니다..."):
            df_wide, df_long, target_yms, src_counts = collect_sector_etf_returns(months_back=int(months_back))
            st.session_state["sector_etf_wide"] = df_wide
            st.session_state["sector_etf_long"] = df_long
            st.session_state["sector_etf_yms"] = target_yms
            st.session_state["sector_etf_src"] = src_counts
            st.session_state["sector_etf_sig"] = sig
    else:
        df_wide = st.session_state.get("sector_etf_wide", pd.DataFrame())
        df_long = st.session_state.get("sector_etf_long", pd.DataFrame())
        target_yms = st.session_state.get("sector_etf_yms", [])
        src_counts = st.session_state.get("sector_etf_src", {})

    if df_wide.empty or df_long.empty:
        st.error("월별 수익률 데이터를 불러오지 못했습니다.")
        return

    kospi_rets = fetch_index_monthly_returns("KPI200" if False else "KOSPI", months_back=int(months_back))
    if not kospi_rets:
        kospi_rets = fetch_index_monthly_returns("KPI", months_back=int(months_back))
    kosdaq_rets = fetch_index_monthly_returns("KOSDAQ", months_back=int(months_back))
    if not kosdaq_rets:
        kosdaq_rets = fetch_index_monthly_returns("KQ11", months_back=int(months_back))
    df_pivot, df_detail = build_monthly_top5_tables(
        df_long,
        target_yms,
        top_n=int(top_n),
        kospi_rets=kospi_rets,
        kosdaq_rets=kosdaq_rets,
    )

    st.subheader(f"🏆 월별 수익률 TOP {int(top_n)} 섹터 요약표 (셀/행 클릭 시 구성기업 수익률 표시)")
    top5_candidates = list(dict.fromkeys(df_detail["업종명"].tolist()))
    all_sector_options = top5_candidates if top5_candidates else list(SECTOR_CONSTITUENTS.keys())

    if "selected_top5_sector" not in st.session_state or st.session_state["selected_top5_sector"] not in all_sector_options:
        st.session_state["selected_top5_sector"] = all_sector_options[0] if all_sector_options else ""

    # Streamlit 1.35+ on_select 지원 여부 체크 후 셀/행 클릭 연동
    event = None
    try:
        event = st.dataframe(
            df_pivot,
            use_container_width=True,
            on_select="rerun",
            selection_mode="single-cell",
            key="top5_summary_table",
        )
    except TypeError:
        try:
            event = st.dataframe(
                df_pivot,
                use_container_width=True,
                on_select="rerun",
                selection_mode="single-row",
                key="top5_summary_table_row",
            )
        except TypeError:
            st.dataframe(df_pivot, use_container_width=True)

    clicked_sector = ""
    if event is not None and hasattr(event, "selection"):
        sel = event.selection
        cells = sel.get("cells", []) if isinstance(sel, dict) else (getattr(sel, "cells", None) or [])
        if cells:
            cell = cells[0]
            if isinstance(cell, dict):
                r_idx = cell.get("row")
                c_name = cell.get("column")
            elif isinstance(cell, (list, tuple)) and len(cell) >= 2:
                r_idx, c_name = cell[0], cell[1]
            else:
                r_idx = getattr(cell, "row", None)
                c_name = getattr(cell, "column", None)
            if isinstance(c_name, int) and 0 <= c_name < len(df_pivot.columns):
                c_name = df_pivot.columns[c_name]
            if r_idx is not None and c_name in df_pivot.columns and c_name != "순위":
                clicked_sector = _extract_sector_from_cell(df_pivot.iloc[int(r_idx)][c_name])
        else:
            rows = sel.get("rows", []) if isinstance(sel, dict) else (getattr(sel, "rows", None) or [])
            if rows:
                r_idx = int(rows[0])
                for col in df_pivot.columns:
                    if col != "순위":
                        cand = _extract_sector_from_cell(df_pivot.iloc[r_idx][col])
                        if cand:
                            clicked_sector = cand
                            break

    # 셀 클릭이 감지되면 selectbox의 session_state 키를 직접 갱신해 양방향 동기화
    if clicked_sector and clicked_sector in all_sector_options:
        st.session_state["selected_top5_sector"] = clicked_sector
        st.session_state["top5_sector_selector"] = clicked_sector

    pick_col, cnt_col, info_col = st.columns([1.6, 0.8, 2.2])
    with pick_col:
        current_val = st.session_state.get("selected_top5_sector", all_sector_options[0] if all_sector_options else "")
        if "top5_sector_selector" not in st.session_state or st.session_state["top5_sector_selector"] not in all_sector_options:
            st.session_state["top5_sector_selector"] = current_val
        chosen_sector = st.selectbox(
            "선택된 섹터 (표 셀 클릭 시 자동 연동)",
            options=all_sector_options,
            key="top5_sector_selector",
        )
        selected_sector = chosen_sector
        st.session_state["selected_top5_sector"] = selected_sector
    with cnt_col:
        constituent_count = int(
            st.number_input(
                "섹터 기업 수",
                min_value=1,
                max_value=20,
                value=5,
                step=1,
                key="sector_constituent_count",
            )
        )

    df_const = pd.DataFrame()
    if selected_sector:
        with info_col:
            st.markdown(f"### 🏢 `{selected_sector}` 섹터 주요 기업 월별 수익률 (상위 {constituent_count}개)")
        with st.spinner(f"{selected_sector} 섹터 기업들의 월별 수익률을 조회 중입니다..."):
            df_const = collect_sector_constituent_returns(selected_sector, tuple(target_yms), limit=constituent_count)
            if not df_const.empty:
                df_const = df_const.head(constituent_count).reset_index(drop=True)
        if not df_const.empty:
            col_cfg = {}
            view_const = df_const.drop(columns=["출처", "티커링크"], errors="ignore")
            if hasattr(st, "column_config"):
                if "종목코드" in view_const.columns:
                    col_cfg["종목코드"] = st.column_config.LinkColumn(
                        "종목코드",
                        display_text=r"symbol=KRX%3A([^&]+)",
                    )
                if "FnGuide" in view_const.columns:
                    col_cfg["FnGuide"] = st.column_config.LinkColumn("FnGuide", display_text="기업정보")
                if "출처링크" in view_const.columns:
                    col_cfg["출처링크"] = st.column_config.LinkColumn("출처 링크", display_text="원본 보기")
            st.dataframe(view_const, use_container_width=True, column_config=col_cfg)
        else:
            st.info("해당 섹터의 구성기업 수익률 데이터가 없습니다.")
        if not df_const.empty and "종목코드" in df_const.columns:
            tv_md = " · ".join(
                f"[{r['종목명']}]({r['종목코드']})"
                for _, r in df_const.iterrows()
                if r.get("종목코드")
            )
            fg_md = " · ".join(
                f"[{r['종목명']}]({r['FnGuide']})"
                for _, r in df_const.iterrows()
                if r.get("FnGuide")
            )
            src_md = " · ".join(
                f"[{r['종목명']}]({r['출처링크']})"
                for _, r in df_const.iterrows()
                if r.get("출처링크")
            )
            news_md = " · ".join(
                f"[{r['종목명']}]({_google_news_search_url(str(r['종목명']), period='w')})"
                for _, r in df_const.iterrows()
                if r.get("종목명")
            )
            if tv_md:
                st.caption(f"TradingView 차트: {tv_md}")
            if fg_md:
                st.caption(f"FnGuide: {fg_md}")
            if news_md:
                st.caption(f"구글검색(최근 1주 뉴스): {news_md}")
            if src_md:
                st.caption(f"출처 링크: {src_md}")

        # 선택된 섹터 주가차트(기본축: 섹터 ETF, 보조축: 코스피 기본 / 코스닥 선택 토글) + 맨스필드 RS
        etf_meta = next((x for x in CLEAN_SECTOR_ETF_UNIVERSE if x["섹터"] == selected_sector), None)
        etf_code = etf_meta["코드"] if etf_meta else ""
        etf_label = f"{selected_sector} ({etf_meta['ETF명']})" if etf_meta else selected_sector

        chart_hdr_cols = st.columns([3.0, 1.4, 1.6])
        with chart_hdr_cols[1]:
            chart_months = int(
                st.number_input(
                    "차트/RS 기간(개월)",
                    min_value=2,
                    max_value=60,
                    value=int(months_back),
                    step=1,
                    key="chart_rs_months",
                )
            )
        with chart_hdr_cols[0]:
            st.markdown(f"#### 📉 `{selected_sector}` 주가차트 & 맨스필드 RS (최근 {chart_months}개월)")

        toggle_cols = st.columns([1.2, 1.2, 3.6])
        with toggle_cols[0]:
            show_kospi = st.checkbox("보조축: 코스피", value=True, key="chart_show_kospi")
        with toggle_cols[1]:
            show_kosdaq = st.checkbox("보조축: 코스닥", value=False, key="chart_show_kosdaq")

        series_count = max(chart_months + 16, 36)
        sector_closes = fetch_monthly_closes_by_code(etf_code, count=series_count) if etf_code else {}
        kospi_closes = fetch_index_monthly_closes("KOSPI", count=series_count)
        if not kospi_closes:
            kospi_closes = fetch_index_monthly_closes("KPI", count=series_count)
        kosdaq_closes = fetch_index_monthly_closes("KOSDAQ", count=series_count)
        if not kosdaq_closes:
            kosdaq_closes = fetch_index_monthly_closes("KQ11", count=series_count)

        all_chart_yms = sorted(sector_closes.keys())
        period_yms = all_chart_yms[-chart_months:] if all_chart_yms else list(target_yms)
        sec_vals = [sector_closes.get(ym, np.nan) for ym in period_yms]
        kospi_vals = [kospi_closes.get(ym, np.nan) for ym in period_yms]
        kosdaq_vals = [kosdaq_closes.get(ym, np.nan) for ym in period_yms]

        try:
            import plotly.graph_objects as go

            fig_price = go.Figure()
            fig_price.add_trace(
                go.Scatter(
                    x=period_yms,
                    y=sec_vals,
                    name=etf_label,
                    mode="lines+markers",
                    yaxis="y",
                )
            )
            if show_kospi:
                fig_price.add_trace(
                    go.Scatter(
                        x=period_yms,
                        y=kospi_vals,
                        name="코스피 (보조축)",
                        mode="lines+markers",
                        yaxis="y2",
                        line=dict(dash="dash"),
                    )
                )
            if show_kosdaq:
                fig_price.add_trace(
                    go.Scatter(
                        x=period_yms,
                        y=kosdaq_vals,
                        name="코스닥 (보조축)",
                        mode="lines+markers",
                        yaxis="y2",
                        line=dict(dash="dot"),
                    )
                )
            fig_price.update_layout(
                height=340,
                margin=dict(l=20, r=20, t=30, b=20),
                hovermode="x unified",
                xaxis=dict(title="월"),
                yaxis=dict(title=f"{selected_sector} 주가(원)", side="left"),
                yaxis2=dict(title="지수 (pt)", side="right", overlaying="y", showgrid=False),
                legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
            )
            st.plotly_chart(fig_price, use_container_width=True)

            # 맨스필드 RS (선 그래프: 코스피 기준 기본, 코스닥 선택 시 함께 표시)
            rs_lookback = min(max(chart_months, 2), 12)
            rs_kospi = _compute_mansfield_rs(sector_closes, kospi_closes, period_yms, lookback=rs_lookback)
            fig_rs = go.Figure()
            if show_kospi or not show_kosdaq:
                fig_rs.add_trace(
                    go.Scatter(
                        x=period_yms,
                        y=rs_kospi.values,
                        name="Mansfield RS vs 코스피 (%)",
                        mode="lines+markers",
                    )
                )
            if show_kosdaq:
                rs_kosdaq = _compute_mansfield_rs(sector_closes, kosdaq_closes, period_yms, lookback=rs_lookback)
                fig_rs.add_trace(
                    go.Scatter(
                        x=period_yms,
                        y=rs_kosdaq.values,
                        name="Mansfield RS vs 코스닥 (%)",
                        mode="lines+markers",
                        line=dict(dash="dot"),
                    )
                )
            fig_rs.add_hline(y=0, line_width=1, line_dash="dash", line_color="gray")
            fig_rs.update_layout(
                height=260,
                margin=dict(l=20, r=20, t=25, b=20),
                hovermode="x unified",
                xaxis=dict(title="월"),
                yaxis=dict(title="Mansfield RS (%)"),
                legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
            )
            st.plotly_chart(fig_rs, use_container_width=True)
        except ImportError:
            price_df = pd.DataFrame({"월": period_yms, etf_label: sec_vals}).set_index("월")
            if show_kospi:
                price_df["코스피"] = kospi_vals
            if show_kosdaq:
                price_df["코스닥"] = kosdaq_vals
            st.line_chart(price_df, height=320)

            rs_lookback = min(max(chart_months, 2), 12)
            rs_kospi = _compute_mansfield_rs(sector_closes, kospi_closes, period_yms, lookback=rs_lookback)
            rs_df = pd.DataFrame({"월": period_yms, "Mansfield RS vs 코스피": rs_kospi.values}).set_index("월")
            if show_kosdaq:
                rs_kosdaq = _compute_mansfield_rs(sector_closes, kosdaq_closes, period_yms, lookback=rs_lookback)
                rs_df["Mansfield RS vs 코스닥"] = rs_kosdaq.values
            st.line_chart(rs_df, height=240)

    today_str = datetime.now(KST).strftime("%Y%m%d")
    out_filename = f"섹터_월별수익률_전체및TOP{int(top_n)}_{today_str}.xlsx"
    st.download_button(
        label=f"📥 엑셀 다운로드 ({out_filename})",
        data=to_excel_bytes(df_wide, df_pivot, df_detail, df_const=df_const),
        file_name=out_filename,
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        type="primary",
    )

    st.subheader("📈 전체 섹터 월별 수익률 변화표")
    kw = st.text_input("섹터명 검색", placeholder="예: 반도체, 화학, 은행, 2차전지")
    view_wide = df_wide.copy()
    if kw.strip():
        view_wide = view_wide[view_wide["업종명"].str.contains(kw.strip(), case=False, na=False)]
    st.dataframe(view_wide, use_container_width=True, height=520)

    top_sectors = df_wide.head(min(8, len(df_wide)))["업종명"].tolist()
    chart_df = df_long[df_long["업종명"].isin(top_sectors)].pivot_table(
        index="월", columns="업종명", values="수익률(%)", aggfunc="mean"
    )
    if not chart_df.empty:
        st.subheader("📊 기간 평균 상위 섹터 월별 수익률 추이")
        st.line_chart(chart_df, height=320)



if __name__ == "__main__":
    st.set_page_config(page_title=MENU_NAME, layout="wide")
    render()
