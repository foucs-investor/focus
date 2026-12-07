from datetime import datetime, timedelta
import html
import io
import json
import re
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

from openpyxl import load_workbook
import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import streamlit as st
import yfinance as yf

# ==============================================================================
# 1. 메뉴명 정의 (자동 로더 인식용)
# ==============================================================================
MENU_NAME = "자료찾기_FROM_NAVER"
KST = ZoneInfo("Asia/Seoul")

# 기본 API 키 설정 (필요시 UI에서 직접 수정 가능)
DEFAULT_CLIENT_ID = "b0IWGOne3WaxxRJD4tV_"
DEFAULT_CLIENT_SECRET = "YOyQkfImmL"

FNGUIDE_URL_TEMPLATE = "https://wcomp.fnguide.com/?c_id=AA&menu_type=01&cmp_cd={code}"


# ==============================================================================
# 2. 네이버 블로그 검색 함수
# ==============================================================================
def search_naver_blog(query, client_id, client_secret, display=100, start=1):
    if not client_id.strip() or not client_secret.strip():
        return []

    enc_text = urllib.parse.quote(query)
    url = (
        f"https://openapi.naver.com/v1/search/blog.json"
        f"?query={enc_text}&display={display}&start={start}&sort=date"
    )

    request = urllib.request.Request(url)
    request.add_header("X-Naver-Client-Id", client_id.strip())
    request.add_header("X-Naver-Client-Secret", client_secret.strip())

    try:
        response = urllib.request.urlopen(request, timeout=15)
        if response.getcode() == 200:
            return json.loads(response.read().decode("utf-8")).get("items", [])
        return []
    except Exception:
        return []


def _month_windows(start_dt: datetime, end_dt: datetime) -> list[tuple[str, str]]:
    """시작일부터 종료일까지 포함된 월('YYYY.MM' 및 'YYYYMM') 목록을 최신순으로 생성합니다."""
    windows: list[tuple[str, str]] = []
    cur = datetime(end_dt.year, end_dt.month, 1)
    start_ym = datetime(start_dt.year, start_dt.month, 1)

    while cur >= start_ym:
        windows.append((cur.strftime("%Y.%m"), cur.strftime("%Y%m")))
        if cur.month == 1:
            cur = datetime(cur.year - 1, 12, 1)
        else:
            cur = datetime(cur.year, cur.month - 1, 1)

    return windows


def fetch_blog_items_across_months(
    query: str,
    client_id: str,
    client_secret: str,
    max_fetch: int,
    start_dt: datetime,
    end_dt: datetime,
    status_placeholder,
    progress_bar,
) -> list[dict]:
    """
    최근 2개월에 글이 몰려 1,000건 한도에 걸리는 현상을 줄이기 위해
    전체 최신순 수집과 월별 구간 수집을 함께 수행합니다.
    """
    collected: list[dict] = []
    seen_keys: set[str] = set()

    def _add_items(items: list[dict]) -> None:
        for item in items:
            link = str(item.get("link", "") or "").strip()
            title = str(item.get("title", "") or "").strip()
            pdate = str(item.get("postdate", "") or "").strip()
            key = link or f"{title}|{pdate}"
            if key not in seen_keys:
                seen_keys.add(key)
                collected.append(item)

    first_limit = min(max_fetch, 1000)
    first_pages = max(1, (first_limit + 99) // 100)
    for idx, start in enumerate(range(1, first_limit + 1, 100)):
        page_display = min(100, first_limit - start + 1)
        status_placeholder.text(
            f"전체 최신순 데이터 수집 중... ({start}~{start + page_display - 1}건)"
        )
        items = search_naver_blog(
            query, client_id, client_secret, display=page_display, start=start
        )
        if not items:
            break
        _add_items(items)
        progress_bar.progress(min(0.35, (idx + 1) / first_pages * 0.35))
        if len(items) < page_display:
            break

    months = _month_windows(start_dt, end_dt)
    total_months = max(1, len(months))
    per_month_max = min(400, max(100, max_fetch // total_months + 100))

    for m_idx, (ym_dot, _) in enumerate(months):
        status_placeholder.text(
            f"월별({ym_dot}) 블로그 데이터 보완 수집 중... ({m_idx + 1}/{total_months}개월)"
        )
        month_query = f"{query} {ym_dot}"
        for start in range(1, per_month_max + 1, 100):
            page_display = min(100, per_month_max - start + 1)
            items = search_naver_blog(
                month_query,
                client_id,
                client_secret,
                display=page_display,
                start=start,
            )
            if not items:
                break
            _add_items(items)
            if len(items) < page_display:
                break
        progress_bar.progress(0.35 + min(0.65, (m_idx + 1) / total_months * 0.65))

    return collected


def _extract_blog_key(row: pd.Series) -> str:
    """블로그 링크 또는 블로그 홈 링크에서 동일 블로그를 식별할 수 있는 키를 추출합니다."""
    for col in ("bloggerlink", "link"):
        raw = str(row.get(col, "") or "").strip()
        if not raw:
            continue
        parsed = urllib.parse.urlparse(raw)
        host = parsed.netloc.lower().replace("www.", "")
        path_parts = [p for p in parsed.path.split("/") if p]

        if "blog.naver.com" in host and path_parts:
            return f"naver:{path_parts[0].lower()}"
        if "tistory.com" in host:
            return f"tistory:{host}"
        if host and path_parts:
            return f"{host}/{path_parts[0].lower()}"
        if host:
            return host

    return str(row.get("link", ""))


def _clean_html_text(text: str) -> str:
    """HTML 태그를 제거하고 HTML 엔티티(&amp;, &quot; 등)를 원래 문자로 변환합니다."""
    if not text:
        return ""
    no_tags = re.sub(r"<.*?>", "", str(text))
    return html.unescape(no_tags).strip()


def _title_contains_keyword(title: str, keyword: str) -> bool:
    """블로그 제목에 검색 키워드가 포함되어 있는지 확인합니다."""
    if not title or not keyword:
        return False
    t_lower = title.lower()
    k_lower = keyword.lower()
    if k_lower in t_lower:
        return True
    t_nospace = re.sub(r"\s+", "", t_lower)
    k_nospace = re.sub(r"\s+", "", k_lower)
    return bool(k_nospace) and (k_nospace in t_nospace)


# ==============================================================================
# 3. 기업명 기반 주가 데이터 조회 함수 (네이버 종목코드 검색 + yfinance)
# ==============================================================================
def _try_yfinance_history(
    ticker: str, start_date: datetime, end_date: datetime
) -> pd.DataFrame:
    """주어진 티커로 yfinance 일별 종가, 거래량 및 50일/200일 이동평균선 데이터를 조회합니다."""
    try:
        one_year_start = end_date - timedelta(days=365)
        effective_start = min(start_date, one_year_start)
        lookback_start = effective_start - timedelta(days=340)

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
            df_stock["Volume"] = 0
        else:
            df_stock["Volume"] = df_stock["Volume"].fillna(0)

        date_col = df_stock.columns[0]
        df_stock["Date"] = pd.to_datetime(df_stock[date_col]).dt.strftime(
            "%Y-%m-%d"
        )
        df_stock = (
            df_stock.groupby("Date", as_index=False)
            .agg({"Close": "last", "Volume": "last"})
            .sort_values("Date")
        )
        df_stock["MA50"] = df_stock["Close"].rolling(window=50, min_periods=1).mean()
        df_stock["MA200"] = df_stock["Close"].rolling(window=200, min_periods=1).mean()

        start_str = effective_start.strftime("%Y-%m-%d")
        end_str = end_date.strftime("%Y-%m-%d")
        df_stock = df_stock[
            (df_stock["Date"] >= start_str) & (df_stock["Date"] <= end_str)
        ].reset_index(drop=True)

        return df_stock[["Date", "Close", "Volume", "MA50", "MA200"]]
    except Exception:
        return pd.DataFrame()


def resolve_korean_ticker(
    company_name: str, manual_ticker: str = ""
) -> tuple[list[str], str, str]:
    """
    기업명 또는 수동 입력 티커로부터 yfinance 티커 후보 목록, 종목명, 6자리 종목코드를 반환합니다.
    반환값: (candidates, resolved_name, code_6digit)
    """
    manual = manual_ticker.strip().upper()
    if manual:
        m_code = re.search(r"(\d{6})", manual)
        code_6 = m_code.group(1) if m_code else ""
        if manual.endswith((".KS", ".KQ")):
            return [manual], manual, code_6
        if re.fullmatch(r"\d{6}", manual):
            return [f"{manual}.KS", f"{manual}.KQ"], manual, manual
        return [manual], manual, code_6

    query = company_name.strip()
    if not query:
        return [], "", ""

    if re.fullmatch(r"\d{6}", query):
        return [f"{query}.KS", f"{query}.KQ"], query, query

    upper_q = query.upper()
    if upper_q.endswith((".KS", ".KQ")):
        m_code = re.search(r"(\d{6})", upper_q)
        return [upper_q], upper_q, (m_code.group(1) if m_code else "")

    candidates: list[str] = []
    resolved_name = query
    found_code = ""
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
                    suffix = ".KQ" if "KOSDAQ" in market else ".KS"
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

    return candidates, resolved_name, found_code


def fetch_stock_history(
    company_name: str,
    start_date: datetime,
    end_date: datetime,
    manual_ticker: str = "",
) -> tuple[pd.DataFrame, str | None, str, str]:
    """
    검색 기간 및 최근 1년 차트용 일별 주가(종가, 거래량 및 50일/200일 이동평균선)를 가져옵니다.
    반환값: (df_stock, ticker, resolved_name, code_6digit)
    """
    candidates, resolved_name, code_6 = resolve_korean_ticker(
        company_name, manual_ticker=manual_ticker
    )
    for ticker in candidates:
        df_stock = _try_yfinance_history(ticker, start_date, end_date)
        if not df_stock.empty:
            return df_stock, ticker, resolved_name, code_6

    fallback_ticker = candidates[0] if candidates else None
    return pd.DataFrame(), fallback_ticker, resolved_name, code_6


def build_external_links(keyword: str, resolved_name: str, code_6: str) -> tuple[str, str]:
    """
    Google 뉴스(최근 1주) 검색 URL과 FnGuide URL을 생성합니다.
    """
    target_name = (resolved_name or keyword).strip()
    google_query = f"{target_name} {code_6}".strip() if code_6 else target_name
    google_url = (
        "https://www.google.com/search?q="
        f"{urllib.parse.quote(google_query)}"
        "&newwindow=1&tbm=nws&tbs=qdr:w"
    )
    if code_6 and re.fullmatch(r"\d{6}", code_6):
        fnguide_url = FNGUIDE_URL_TEMPLATE.format(code=code_6)
    else:
        fnguide_url = (
            "https://wcomp.fnguide.com/?c_id=AA&menu_type=01"
        )
    return google_url, fnguide_url


# ==============================================================================
# 4. 최근 돌파 감지 로직 (13_RS.py 규칙 적용)
# ==============================================================================
def _find_most_recent_breakout(
    price_s: pd.Series,
    ma_s: pd.Series,
    vol_s: pd.Series,
    vol_lookback: int = 4,
    vol_mult: float = 2.0,
) -> dict:
    """
    이동평균선 상향 돌파 + 직전 4봉 평균 거래량 대비 vol_mult(기본 2.0)배 이상인
    가장 최근 돌파 시점을 반환합니다.
    """
    n = len(price_s)
    curr_vol_last = float(vol_s.iloc[-1]) if n > 0 and not vol_s.empty else 0.0
    prior_vol_last = (
        vol_s.iloc[-(vol_lookback + 1) : -1]
        if n >= (vol_lookback + 1)
        else vol_s.iloc[:-1]
    )
    avg_prior_last = float(prior_vol_last.mean()) if not prior_vol_last.empty else 0.0
    last_ratio = (curr_vol_last / avg_prior_last) if avg_prior_last > 0 else 0.0

    if n < 2 or vol_s.empty:
        return {
            "has_recent_breakout": False,
            "latest_breakout_date_str": None,
            "latest_breakout_price": None,
            "vol_ratio_4p": float(last_ratio),
            "ref_ma_label": None,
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

        curr_vol = float(vol_s.iloc[pos])
        prior_start = max(0, pos - vol_lookback)
        prior_vol = vol_s.iloc[prior_start:pos]
        avg_prior_vol = float(prior_vol.mean()) if not prior_vol.empty else 0.0
        vol_ratio = (curr_vol / avg_prior_vol) if avg_prior_vol > 0 else 0.0

        if vol_ratio >= vol_mult:
            date_label = str(price_s.index[pos])
            return {
                "has_recent_breakout": True,
                "latest_breakout_date_str": date_label,
                "latest_breakout_price": curr_close,
                "vol_ratio_4p": float(vol_ratio),
            }

    return {
        "has_recent_breakout": False,
        "latest_breakout_date_str": None,
        "latest_breakout_price": None,
        "vol_ratio_4p": float(last_ratio),
    }


# ==============================================================================
# 5. 엑셀 파일 생성 (하이퍼링크 적용)
# ==============================================================================
def create_excel_with_hyperlinks(df, sheet_name="블로그글"):
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name=sheet_name)

    output.seek(0)
    wb = load_workbook(output)
    ws = wb[sheet_name]

    header = {cell.value: cell.column for cell in ws[1] if cell.value}
    link_col_name = "블로그링크"

    if link_col_name in header:
        col_idx = header[link_col_name]
        for row_idx in range(2, ws.max_row + 1):
            cell = ws.cell(row=row_idx, column=col_idx)
            url = cell.value
            if url and str(url).startswith("http"):
                cell.hyperlink = url
                cell.style = "Hyperlink"

    excel_data = io.BytesIO()
    wb.save(excel_data)
    excel_data.seek(0)
    return excel_data


# ==============================================================================
# 6. 차트 생성 (13_RS.py 돌파 로직 + 하단 블로그 검색량 유지 + 글자 겹침 방지)
# ==============================================================================
def build_price_and_blog_chart(
    result_df: pd.DataFrame,
    df_stock: pd.DataFrame,
    keyword: str,
    ticker: str | None,
    start_date: datetime,
    end_date: datetime,
) -> tuple[go.Figure, dict]:
    price_start_dt = end_date - timedelta(days=365)
    price_dates = pd.date_range(
        start=price_start_dt.strftime("%Y-%m-%d"),
        end=end_date.strftime("%Y-%m-%d"),
        freq="D",
    )
    price_base_df = pd.DataFrame({"Date": price_dates.strftime("%Y-%m-%d")})

    has_stock = not df_stock.empty
    if has_stock:
        stock_cols = [
            c for c in ["Date", "Close", "Volume", "MA50", "MA200"] if c in df_stock.columns
        ]
        price_merged = pd.merge(
            price_base_df, df_stock[stock_cols], on="Date", how="left"
        )
        price_merged["Close"] = price_merged["Close"].ffill().bfill()
        if "Volume" in price_merged.columns:
            price_merged["Volume"] = price_merged["Volume"].fillna(0).astype(float)
        if "MA50" in price_merged.columns:
            price_merged["MA50"] = price_merged["MA50"].ffill().bfill()
        if "MA200" in price_merged.columns:
            price_merged["MA200"] = price_merged["MA200"].ffill().bfill()
    else:
        price_merged = price_base_df.copy()

    price_merged["DateNum"] = price_merged["Date"].str.replace("-", "", regex=False)

    blog_counts = (
        result_df.groupby("날짜")
        .size()
        .reset_index(name="블로그건수")
        .rename(columns={"날짜": "Date"})
    )
    blog_merged = pd.merge(price_base_df, blog_counts, on="Date", how="left")
    blog_merged["블로그건수"] = blog_merged["블로그건수"].fillna(0).astype(int)
    blog_merged["DateNum"] = blog_merged["Date"].str.replace("-", "", regex=False)

    # 13_RS.py 규칙 기반 최근 돌파 탐색 (MA50 우선, 없으면 MA200 기준)
    brk_info: dict = {
        "has_recent_breakout": False,
        "latest_breakout_date_str": None,
        "latest_breakout_price": None,
        "vol_ratio_4p": 0.0,
        "ref_ma_label": "50일선",
    }
    if has_stock and "Close" in price_merged.columns and "Volume" in price_merged.columns:
        s_close_idx = pd.Series(
            price_merged["Close"].to_numpy(dtype=float),
            index=price_merged["DateNum"].tolist(),
        )
        s_vol_idx = pd.Series(
            price_merged["Volume"].to_numpy(dtype=float),
            index=price_merged["DateNum"].tolist(),
        )
        for ma_col, ma_lbl in [("MA50", "50일선"), ("MA200", "200일선")]:
            if ma_col in price_merged.columns:
                s_ma_idx = pd.Series(
                    price_merged[ma_col].to_numpy(dtype=float),
                    index=price_merged["DateNum"].tolist(),
                )
                found = _find_most_recent_breakout(
                    s_close_idx, s_ma_idx, s_vol_idx, vol_lookback=4, vol_mult=2.0
                )
                if found["has_recent_breakout"]:
                    brk_info = {**found, "ref_ma_label": ma_lbl}
                    break
                brk_info["vol_ratio_4p"] = found["vol_ratio_4p"]
                brk_info["ref_ma_label"] = ma_lbl

    top_title = (
        f"주가·이평선·거래량 ({ticker})"
        if (has_stock and ticker)
        else "주가·이평선·거래량 (최근 1년)"
    )

    fig = make_subplots(
        rows=2,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.14,
        row_heights=[0.67, 0.33],
        specs=[[{"secondary_y": True}], [{"secondary_y": False}]],
        subplot_titles=(top_title, "블로그 검색량 (건)"),
    )

    if has_stock:
        if "Volume" in price_merged.columns:
            fig.add_trace(
                go.Bar(
                    x=price_merged["DateNum"],
                    y=price_merged["Volume"],
                    name="거래량",
                    marker=dict(color="rgba(148, 163, 184, 0.28)"),
                    hovertemplate="날짜: %{x}<br>거래량: %{y:,.0f}주<extra></extra>",
                ),
                row=1,
                col=1,
                secondary_y=True,
            )

        label_name = f"{keyword} 종가"
        fig.add_trace(
            go.Scatter(
                x=price_merged["DateNum"],
                y=price_merged["Close"],
                name=label_name,
                mode="lines",
                line=dict(color="#38bdf8", width=2.3),
                hovertemplate="날짜: %{x}<br>종가: %{y:,.0f}원<extra></extra>",
            ),
            row=1,
            col=1,
            secondary_y=False,
        )
        if "MA50" in price_merged.columns:
            fig.add_trace(
                go.Scatter(
                    x=price_merged["DateNum"],
                    y=price_merged["MA50"],
                    name="50일선",
                    mode="lines",
                    line=dict(color="#f59e0b", width=1.6),
                    hovertemplate="날짜: %{x}<br>50일선: %{y:,.0f}원<extra></extra>",
                ),
                row=1,
                col=1,
                secondary_y=False,
            )
        if "MA200" in price_merged.columns:
            fig.add_trace(
                go.Scatter(
                    x=price_merged["DateNum"],
                    y=price_merged["MA200"],
                    name="200일선",
                    mode="lines",
                    line=dict(color="#ef4444", width=1.6),
                    hovertemplate="날짜: %{x}<br>200일선: %{y:,.0f}원<extra></extra>",
                ),
                row=1,
                col=1,
                secondary_y=False,
            )

        if brk_info["has_recent_breakout"] and brk_info["latest_breakout_date_str"]:
            brk_x_str = str(brk_info["latest_breakout_date_str"])
            brk_y_val = float(brk_info["latest_breakout_price"])
            brk_disp_date = f"{brk_x_str[:4]}-{brk_x_str[4:6]}-{brk_x_str[6:8]}"

            fig.add_trace(
                go.Scatter(
                    x=[brk_x_str],
                    y=[brk_y_val],
                    mode="markers",
                    name=f"최근돌파 ({brk_disp_date})",
                    marker=dict(
                        symbol="triangle-up",
                        size=13,
                        color="#facc15",
                        line=dict(color="#0f172a", width=1.2),
                    ),
                    hovertemplate=(
                        f"최근 돌파: {brk_disp_date}<br>"
                        "돌파 종가: %{y:,.0f}원<br>"
                        f"거래량 비율: {brk_info['vol_ratio_4p']:.2f}배 "
                        f"({brk_info['ref_ma_label']} 돌파)<extra></extra>"
                    ),
                ),
                row=1,
                col=1,
                secondary_y=False,
            )

            for xref_name, yref_name in [("x", "y domain"), ("x2", "y2 domain")]:
                fig.add_shape(
                    type="line",
                    x0=brk_x_str,
                    x1=brk_x_str,
                    y0=0,
                    y1=1,
                    xref=xref_name,
                    yref=yref_name,
                    line=dict(color="#facc15", width=1.2, dash="dot"),
                    opacity=0.8,
                    layer="above",
                )

            fig.add_annotation(
                x=0.015,
                y=0.95,
                xref="x domain",
                yref="y domain",
                text=f"<b>최근돌파 · {brk_disp_date}</b>",
                showarrow=False,
                xanchor="left",
                yanchor="top",
                bgcolor="#f59e0b",
                bordercolor="#fef08a",
                borderwidth=1,
                borderpad=3,
                font=dict(size=10.5, color="#0f172a"),
            )

    fig.add_trace(
        go.Bar(
            x=blog_merged["DateNum"],
            y=blog_merged["블로그건수"],
            name="블로그 검색량",
            marker=dict(color="#22c55e"),
            hovertemplate="날짜: %{x}<br>블로그 검색량: %{y}건<extra></extra>",
        ),
        row=2,
        col=1,
        secondary_y=False,
    )

    # 서브플롯 타이틀 폰트 크기/위치 조정으로 겹침 방지
    for ann in fig.layout.annotations:
        ann.font.size = 12
        ann.font.color = "#e2e8f0"

    fig.update_layout(
        title=dict(
            text=f"<b>📈 {keyword} — 주가·돌파 & 블로그 검색량</b>",
            font=dict(size=15, color="#f8fafc"),
            x=0.01,
            y=0.98,
        ),
        template="plotly_dark",
        paper_bgcolor="#0b1120",
        plot_bgcolor="#0f172a",
        height=690,
        margin=dict(l=55, r=20, t=105, b=55),
        hovermode="x unified",
        legend=dict(
            orientation="h",
            yanchor="bottom",
            y=1.07,
            xanchor="left",
            x=0.0,
            font=dict(size=10.5),
            bgcolor="rgba(15, 23, 42, 0.75)",
        ),
    )

    fig.update_xaxes(
        type="category",
        tickmode="auto",
        nticks=7,
        showgrid=True,
        gridcolor="rgba(148, 163, 184, 0.12)",
        tickfont=dict(size=10),
        row=1,
        col=1,
    )
    fig.update_xaxes(
        type="category",
        title=dict(text="날짜 (YYYYMMDD)", font=dict(size=11)),
        tickmode="auto",
        nticks=7,
        tickangle=-25,
        showgrid=True,
        gridcolor="rgba(148, 163, 184, 0.12)",
        tickfont=dict(size=10),
        row=2,
        col=1,
    )

    fig.update_yaxes(
        title=dict(
            text="주가 (원)" if has_stock else "주가 (없음)",
            font=dict(size=11),
        ),
        tickformat=",",
        tickfont=dict(size=10),
        showgrid=True,
        gridcolor="rgba(148, 163, 184, 0.14)",
        row=1,
        col=1,
        secondary_y=False,
    )

    max_vol = (
        float(price_merged["Volume"].max())
        if (has_stock and "Volume" in price_merged.columns)
        else 1.0
    )
    fig.update_yaxes(
        title_text="",
        range=[0, max(max_vol, 1.0) * 4.2],
        showgrid=False,
        showticklabels=False,
        row=1,
        col=1,
        secondary_y=True,
    )

    max_cnt = max(int(blog_merged["블로그건수"].max()), 1)
    fig.update_yaxes(
        title=dict(text="검색량 (건)", font=dict(size=11)),
        tickfont=dict(size=10),
        range=[0, max_cnt * 1.25],
        dtick=max(1, max_cnt // 4),
        showgrid=True,
        gridcolor="rgba(148, 163, 184, 0.14)",
        row=2,
        col=1,
        secondary_y=False,
    )

    return fig, brk_info


# ==============================================================================
# 7. Streamlit 화면 렌더링
# ==============================================================================
def render():
    st.title("🔍 네이버 블로그 제목 키워드 검색기")
    st.markdown(
        "네이버 블로그에서 검색 키워드가 **제목에 포함된 글**만 필터링해 최근 작성일 순으로 확인하고, "
        "**최근 1년 주가·50일/200일 이평선·최근 돌파 시점·거래량과 하단 블로그 검색량**을 함께 비교합니다."
    )

    with st.expander("🔑 네이버 API 키 설정", expanded=False):
        col_api1, col_api2 = st.columns(2)
        with col_api1:
            client_id = st.text_input(
                "Client ID", value=DEFAULT_CLIENT_ID, type="password"
            )
        with col_api2:
            client_secret = st.text_input(
                "Client Secret", value=DEFAULT_CLIENT_SECRET, type="password"
            )

    st.subheader("📌 검색 옵션")

    sample_keywords = [
        "인바디",
        "아이센스",
        "넥스트바이오메디컬",
        "세나테크놀로지",
        "티앤엘",
        "크래프톤",
        "에프앤가이드",
        "씨어스",
        "NI스틸",
        "에스티팜",
        "HK이노엔",
        "글로벌텍스프리",
        "인텔리안테크",
        "디케이티",
        "파마리서치",
    ]
    st.markdown(
        "**💡 추천 예시 키워드:** "
        + ", ".join([f"`{k}`" for k in sample_keywords[:8]])
    )

    col_input1, col_input2, col_input3 = st.columns([2.4, 1.0, 1.2])

    with col_input1:
        keyword = st.text_input(
            "검색 키워드 (기업명) 입력",
            placeholder="예: 티앤엘, 크래프톤, 파마리서치",
        )

    with col_input2:
        months_filter = st.selectbox(
            "검색 기간",
            options=[3, 6, 12, 24],
            index=1,
            format_func=lambda x: f"최근 {x}개월",
        )

    with col_input3:
        max_fetch = int(
            st.number_input(
                "최대 수집 건수",
                min_value=100,
                max_value=1000,
                value=1000,
                step=100,
                help="기본값은 1,000건이며 100~1,000건 범위에서 직접 수정할 수 있습니다.",
            )
        )

    col_opt1, col_opt2, col_opt3 = st.columns([1.8, 1.8, 1.2])
    with col_opt1:
        include_words_input = st.text_input(
            "✅ 포함할 단어 (쉼표로 구분, 입력 시 해당 단어 포함 글만 추출)",
            placeholder="예: 실적, 수주, 수출, 공시, 리포트",
            help="입력한 단어 중 하나라도 포함된 글만 필터링합니다. 비워두면 모든 글을 대상으로 합니다.",
        )
    with col_opt2:
        exclude_words_input = st.text_input(
            "🚫 제외할 단어 (쉼표로 구분하여 여러 개 입력 가능)",
            placeholder="예: 채용, 후기, 이벤트, 할인, 부고",
        )
    with col_opt3:
        manual_ticker = st.text_input(
            "📈 종목코드 직접 지정 (선택)",
            placeholder="예: 259960 또는 259960.KS",
            help="기업명 자동 검색이 안 될 때 6자리 종목코드나 .KS/.KQ 티커를 직접 입력하세요.",
        )

    col_chk1, col_chk2, col_chk3, col_chk4 = st.columns([1.1, 1.1, 1.2, 1.2])
    with col_chk1:
        include_in_desc = st.checkbox(
            "본문 요약에도 포함 단어 적용",
            value=False,
            help="체크 시 제목뿐 아니라 본문 요약(description)에 포함 단어가 들어간 글도 함께 추출합니다.",
        )
    with col_chk2:
        exclude_in_desc = st.checkbox(
            "본문 요약에도 제외 단어 적용",
            value=False,
            help="체크 시 제목뿐 아니라 네이버 검색 결과의 본문 요약(description)에 제외 단어가 포함된 글도 제외합니다.",
        )
    with col_chk3:
        only_latest_per_blog = st.checkbox(
            "동일 블로그 최신글 1건만 표시",
            value=True,
            help="기본값으로 활성화되어 있으며, 같은 블로그에서 작성된 글 중 가장 최신 글 1건만 수집 결과 목록에 남깁니다.",
        )
    with col_chk4:
        only_single_mention = st.checkbox(
            "복수 종목 나열 제목 일부 제외",
            value=False,
            help="체크 시 파이프(|) 등으로 여러 종목이 나열된 일부 제목을 제외합니다.",
        )

    if st.button("🚀 블로그 검색 시작", use_container_width=True, type="primary"):
        clean_kw = keyword.strip()
        if not clean_kw:
            st.warning("⚠️ 검색할 키워드를 입력해 주세요.")
            return

        if not client_id or not client_secret:
            st.error("⚠️ 네이버 API Client ID와 Client Secret을 입력해 주세요.")
            return

        now_kst = datetime.now(KST).replace(tzinfo=None)
        cutoff_ts = pd.Timestamp(now_kst) - pd.DateOffset(months=months_filter)
        cutoff_dt = cutoff_ts.to_pydatetime()

        start_str = cutoff_ts.strftime("%Y-%m-%d")
        end_str = now_kst.strftime("%Y-%m-%d")

        st.info(
            f"📅 **조회 기간:** `{start_str}` ~ `{end_str}` (최근 {months_filter}개월, KST 기준)"
        )

        status_text = st.empty()
        progress_bar = st.progress(0)

        blog_items = fetch_blog_items_across_months(
            query=clean_kw,
            client_id=client_id,
            client_secret=client_secret,
            max_fetch=max_fetch,
            start_dt=cutoff_dt,
            end_dt=now_kst,
            status_placeholder=status_text,
            progress_bar=progress_bar,
        )

        status_text.empty()
        progress_bar.empty()

        if not blog_items:
            st.warning(
                f"조회 기간(`{start_str}` ~ `{end_str}`) 내에 검색된 블로그 글이 없습니다."
            )
            return

        df = pd.DataFrame(blog_items)

        if "link" in df.columns:
            df = df.drop_duplicates(subset=["link"], keep="first")

        df["postDate"] = pd.to_datetime(
            df["postdate"], format="%Y%m%d", errors="coerce"
        )
        df = df.dropna(subset=["postDate"])

        if df.empty:
            st.warning("날짜 파싱이 가능한 글이 없습니다.")
            return

        end_cutoff_ts = pd.Timestamp(now_kst.strftime("%Y-%m-%d"))
        df = df[(df["postDate"] >= cutoff_ts) & (df["postDate"] <= end_cutoff_ts)]

        if df.empty:
            st.warning(
                f"조회 기간(`{start_str}` ~ `{end_str}`) 내 작성된 블로그 글이 없습니다."
            )
            return

        df["clean_title"] = df["title"].apply(_clean_html_text)
        df["clean_desc"] = df.get(
            "description", pd.Series("", index=df.index)
        ).apply(_clean_html_text)

        df = df[
            df["clean_title"].apply(lambda t: _title_contains_keyword(t, clean_kw))
        ]

        include_list = [
            w.strip() for w in include_words_input.split(",") if w.strip()
        ]
        if include_list:
            include_pattern = "|".join(re.escape(w) for w in include_list)
            title_match = df["clean_title"].str.contains(
                include_pattern, case=False, na=False, regex=True
            )
            if include_in_desc:
                desc_match = df["clean_desc"].str.contains(
                    include_pattern, case=False, na=False, regex=True
                )
                df = df[title_match | desc_match]
            else:
                df = df[title_match]

        exclude_list = [
            w.strip() for w in exclude_words_input.split(",") if w.strip()
        ]
        if exclude_list:
            exclude_pattern = "|".join(re.escape(w) for w in exclude_list)
            df = df[
                ~df["clean_title"].str.contains(
                    exclude_pattern, case=False, na=False, regex=True
                )
            ]
            if exclude_in_desc:
                df = df[
                    ~df["clean_desc"].str.contains(
                        exclude_pattern, case=False, na=False, regex=True
                    )
                ]

        if only_single_mention:
            multi_list_pattern = re.compile(r"\s*[|]\s*")
            df = df[
                ~df["clean_title"].str.contains(multi_list_pattern, na=False)
            ]

        if df.empty:
            st.warning(
                f"조회 기간(`{start_str}` ~ `{end_str}`) 내 검색 조건에 일치하는 결과가 없습니다."
            )
            return

        df = df.sort_values("postDate", ascending=False)
        if only_latest_per_blog:
            df["_blog_key"] = df.apply(_extract_blog_key, axis=1)
            df = df.drop_duplicates(subset=["_blog_key"], keep="first")

        result_df = df[["postDate", "clean_title", "link"]].copy()
        result_df["postDate"] = result_df["postDate"].dt.strftime("%Y-%m-%d")
        result_df.rename(
            columns={
                "postDate": "날짜",
                "clean_title": "제목",
                "link": "블로그링크",
            },
            inplace=True,
        )

        with st.spinner(f"'{clean_kw}' 주가 데이터를 조회하는 중입니다..."):
            df_stock, ticker, resolved_name, code_6 = fetch_stock_history(
                clean_kw, cutoff_dt, now_kst, manual_ticker=manual_ticker
            )

        filter_notes = [f"기간: {start_str}~{end_str}", "제목 키워드 일치"]
        if include_list:
            filter_notes.append(f"포함 단어: {', '.join(include_list)}")
        if exclude_list:
            filter_notes.append(f"제외 단어: {', '.join(exclude_list)}")
        if only_latest_per_blog:
            filter_notes.append("블로그별 최신 1건")
        filter_info = f" ({' · '.join(filter_notes)})"

        st.success(
            f"🎉 총 **{len(result_df)}건**의 블로그 글을 수집했습니다!{filter_info}"
        )

        google_url, fnguide_url = build_external_links(clean_kw, resolved_name, code_6)

        act_col1, act_col2, act_col3 = st.columns([1.4, 1.0, 1.0])
        excel_bytes = create_excel_with_hyperlinks(result_df)
        today_str = now_kst.strftime("%Y%m%d")
        safe_kw = re.sub(r'[\/\\:*?"<>|]', "_", clean_kw)
        download_filename = f"{safe_kw}_블로그글_{today_str}.xlsx"

        with act_col1:
            st.download_button(
                label="📥 클릭 가능한 엑셀 파일 다운로드 (.xlsx)",
                data=excel_bytes,
                file_name=download_filename,
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                type="primary",
                use_container_width=True,
            )
        with act_col2:
            st.link_button(
                label="🌐 Google 뉴스 (1주)",
                url=google_url,
                use_container_width=True,
            )
        with act_col3:
            st.link_button(
                label="📑 FnGuide 기업정보",
                url=fnguide_url,
                use_container_width=True,
            )

        st.markdown("---")

        left_col, right_col = st.columns([1.05, 1.15], gap="medium")

        with left_col:
            st.subheader(f"📋 수집 결과 목록 ({len(result_df)}건)")
            st.caption(f"조회 기간: {start_str} ~ {end_str}")
            st.dataframe(
                result_df,
                height=560,
                column_config={
                    "날짜": st.column_config.TextColumn("날짜", width="small"),
                    "제목": st.column_config.TextColumn("제목", width="large"),
                    "블로그링크": st.column_config.LinkColumn(
                        "블로그링크", display_text="링크 이동"
                    ),
                },
                hide_index=True,
                use_container_width=True,
            )

        with right_col:
            st.subheader("📊 주가 및 블로그 검색량 추이")
            fig, brk_info = build_price_and_blog_chart(
                result_df=result_df,
                df_stock=df_stock,
                keyword=clean_kw,
                ticker=ticker,
                start_date=cutoff_dt,
                end_date=now_kst,
            )

            if df_stock.empty:
                st.warning(
                    f"'{clean_kw}'의 주가 시세를 가져오지 못해 블로그 검색량만 표시합니다. "
                    "상단 '종목코드 직접 지정'에 6자리 종목코드(예: 259960)를 입력해 다시 검색해 보세요."
                )
            else:
                one_yr_start_str = (now_kst - timedelta(days=365)).strftime(
                    "%Y-%m-%d"
                )
                code_badge = f" · 코드 `{code_6}`" if code_6 else ""
                brk_summary = ""
                if brk_info.get("has_recent_breakout") and brk_info.get("latest_breakout_date_str"):
                    raw_d = str(brk_info["latest_breakout_date_str"])
                    fmt_d = f"{raw_d[:4]}-{raw_d[4:6]}-{raw_d[6:8]}"
                    brk_summary = (
                        f" | 최근 돌파: {fmt_d} ({brk_info.get('ref_ma_label', '이평선')}, "
                        f"거래량 {brk_info.get('vol_ratio_4p', 0.0):.2f}배)"
                    )
                st.caption(
                    f"{resolved_name} ({ticker}){code_badge} · {one_yr_start_str}~{end_str}{brk_summary}"
                )

            st.plotly_chart(fig, use_container_width=True)
