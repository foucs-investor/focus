# modules/today_news.py
from __future__ import annotations

from datetime import date, datetime, timedelta
import html
import re
import urllib.error
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

MENU_NAME = "오늘의 뉴스"
KST = ZoneInfo("Asia/Seoul")

# 주요 경제신문사 목록 (네이버 언론사 코드 및 검색 키워드 병행 활용)
ECONOMIC_PAPERS: list[dict[str, str]] = [
    {"name": "한국경제", "oid": "015", "query": "한국경제 경제"},
    {"name": "매일경제", "oid": "009", "query": "매일경제 경제"},
    {"name": "서울경제", "oid": "011", "query": "서울경제 경제"},
    {"name": "머니투데이", "oid": "008", "query": "머니투데이 경제"},
    {"name": "파이낸셜뉴스", "oid": "014", "query": "파이낸셜뉴스 경제"},
    {"name": "이데일리", "oid": "018", "query": "이데일리 경제"},
    {"name": "헤럴드경제", "oid": "016", "query": "헤럴드경제 경제"},
    {"name": "아시아경제", "oid": "277", "query": "아시아경제 경제"},
]

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def _clean_html(text: str) -> str:
    txt = re.sub(r"<[^>]+>", "", text or "")
    txt = html.unescape(txt)
    txt = re.sub(r"\s+", " ", txt).strip()
    return txt


def _fetch_html(url: str, timeout: int = 10) -> str:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8",
            "Referer": "https://news.naver.com/",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
    for enc in ("utf-8", "euc-kr", "cp949"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="ignore")


_NOISE_TITLES = {
    "네이버뉴스새 창 열림",
    "네이버뉴스 새 창 열림",
    "새 창 열림",
    "기사보기",
    "원문보기",
    "자세히보기",
}


def _extract_title_from_anchor(tag_html: str, inner_html: str) -> str:
    """앵커 태그의 aria-label/title/data-title 또는 내부 텍스트에서 실제 헤드라인을 추출합니다."""
    candidates: list[str] = []
    for attr in ("aria-label", "title", "data-title"):
        m_attr = re.search(rf'\b{attr}="([^"]+)"', tag_html, re.IGNORECASE)
        if m_attr:
            candidates.append(_clean_html(m_attr.group(1)))

    # 내부에 숨김 텍스트(blind/sr-only 등)가 섞인 경우 제거 후 후보 추가
    cleaned_inner = re.sub(
        r'<(?:span|em|i|blind)[^>]*class="[^"]*(?:blind|sr-only|hidden|ico|icon)[^"]*"[^>]*>.*?</(?:span|em|i|blind)>',
        " ",
        inner_html or "",
        flags=re.DOTALL | re.IGNORECASE,
    )
    inner_txt = _clean_html(cleaned_inner)
    if inner_txt:
        candidates.append(inner_txt)

    raw_txt = _clean_html(inner_html or "")
    if raw_txt:
        candidates.append(raw_txt)

    for cand in candidates:
        c = re.sub(r"네이버뉴스\s*새\s*창\s*열림", "", cand).strip()
        c = re.sub(r"\s+", " ", c).strip()
        if not c or c in _NOISE_TITLES or len(c) < 8:
            continue
        return c
    return ""

def _parse_naver_press_office_headlines(oid: str, target_date: date, limit: int) -> list[dict[str, str]]:
    """네이버 언론사 홈(press/{oid})에서 헤드라인을 추출합니다."""
    url = f"https://media.naver.com/press/{oid}"
    html_text = _fetch_html(url)
    target_str = target_date.strftime("%Y%m%d")

    articles: list[dict[str, str]] = []
    seen_links: set[str] = set()

    # 기사 링크 + 제목 패턴 추출 (aria-label/title 우선, 노이즈 문구 제외)
    pattern = re.compile(
        r'(<a[^>]+href="(https?://n\.news\.naver\.com/mnews/article/\d+/\d+[^"]*)"[^>]*>)(.*?)</a>',
        re.DOTALL,
    )
    for m in pattern.finditer(html_text):
        tag_html = m.group(1)
        href = html.unescape(m.group(2)).strip()
        title = _extract_title_from_anchor(tag_html, m.group(3))
        if not title:
            continue
        if href in seen_links:
            continue
        seen_links.add(href)
        articles.append(
            {
                "title": title,
                "url": href,
                "date_match": "Y" if target_str in href else "",
                "source": "press",
            }
        )
        if len(articles) >= limit * 2:
            break

    # 날짜 일치 항목 우선 정렬
    articles.sort(key=lambda x: (0 if x["date_match"] == "Y" else 1))
    return articles[:limit]


def _parse_naver_search_headlines(paper_name: str, target_date: date, limit: int, keyword: str = "") -> list[dict[str, str]]:
    """날짜별 검색 폴백: 네이버 뉴스 검색 결과에서 해당 일자 기준 헤드라인을 추출합니다."""
    ds_de = target_date.strftime("%Y.%m.%d")
    ds_from = target_date.strftime("%Y%m%d")
    kw = (keyword or "").strip()
    if kw:
        queries = [
            f"{paper_name} {kw}",
            f"{kw}",
        ]
    else:
        queries = [
            f"{paper_name} 경제",
            f"{paper_name}",
        ]
    articles: list[dict[str, str]] = []
    seen_links: set[str] = set()

    patterns = [
        re.compile(r'(<a[^>]+class="[^"]*news_tit[^"]*"[^>]+href="([^"]+)"[^>]*>)(.*?)</a>', re.DOTALL),
        re.compile(r'(<a[^>]+href="(https?://n\.news\.naver\.com/mnews/article/\d+/\d+[^"]*)"[^>]*>)(.*?)</a>', re.DOTALL),
        re.compile(r'(<a[^>]+data-testid="[^"]*news[^"]*"[^>]+href="([^"]+)"[^>]*>)(.*?)</a>', re.DOTALL),
    ]

    for q in queries:
        encoded_q = urllib.parse.quote(q)
        urls = [
            (
                f"https://search.naver.com/search.naver?where=news&query={encoded_q}"
                f"&sort=1&ds={ds_de}&de={ds_de}&nso=so%3Add%2Cp%3Afrom{ds_from}to{ds_from}"
            ),
            (
                f"https://m.search.naver.com/search.naver?where=news&query={encoded_q}"
                f"&sort=1&ds={ds_de}&de={ds_de}"
            ),
        ]
        for url in urls:
            try:
                html_text = _fetch_html(url)
            except Exception:
                continue
            for pat in patterns:
                for m in pat.finditer(html_text):
                    tag_html = m.group(1)
                    href = html.unescape(m.group(2)).strip()
                    title = _extract_title_from_anchor(tag_html, m.group(3))
                    if not title or len(title) < 6:
                        continue
                    if not href.startswith("http"):
                        continue
                    if href in seen_links:
                        continue
                    seen_links.add(href)
                    articles.append(
                        {
                            "title": title,
                            "url": href,
                            "date_match": ds_de,
                            "source": "search",
                        }
                    )
                    if len(articles) >= limit:
                        return articles
        if articles:
            break
    return articles


def _parse_naver_office_mobile_headlines(oid: str, target_date: date, limit: int) -> list[dict[str, str]]:
    """모바일 언론사 홈(m.media.naver.com/press/{oid}) 및 섹션에서 헤드라인을 추출합니다."""
    urls = [
        f"https://m.media.naver.com/press/{oid}",
        f"https://m.media.naver.com/press/{oid}/economy",
        f"https://media.naver.com/press/{oid}",
    ]
    target_str = target_date.strftime("%Y%m%d")
    articles: list[dict[str, str]] = []
    seen_links: set[str] = set()

    patterns = [
        re.compile(
            r'(<a[^>]+href="(https?://(?:n\.news\.naver\.com|m\.entertain\.naver\.com|m\.sports\.naver\.com)/[^"]+)"[^>]*>)(.*?)</a>',
            re.DOTALL,
        ),
        re.compile(
            r'(<a[^>]+href="(/mnews/article/\d+/\d+[^"]*)"[^>]*>)(.*?)</a>',
            re.DOTALL,
        ),
    ]

    for url in urls:
        try:
            html_text = _fetch_html(url)
        except Exception:
            continue

        for m_json in re.finditer(
            r'"title"\s*:\s*"([^"]{8,120})"[^}]*?"url"\s*:\s*"(https?://n\.news\.naver\.com/[^"]+)"',
            html_text,
        ):
            title = _clean_html(m_json.group(1))
            href = html.unescape(m_json.group(2)).replace("\/", "/").strip()
            if title and href not in seen_links and not any(n in title for n in _NOISE_TITLES):
                seen_links.add(href)
                articles.append(
                    {
                        "title": title,
                        "url": href,
                        "date_match": "Y" if target_str in href else "",
                        "source": "press_json",
                    }
                )
                if len(articles) >= limit * 2:
                    break

        for pat in patterns:
            for m in pat.finditer(html_text):
                tag_html = m.group(1)
                raw_href = html.unescape(m.group(2)).strip()
                href = f"https://n.news.naver.com{raw_href}" if raw_href.startswith("/") else raw_href
                title = _extract_title_from_anchor(tag_html, m.group(3))
                if not title or href in seen_links:
                    continue
                seen_links.add(href)
                articles.append(
                    {
                        "title": title,
                        "url": href,
                        "date_match": "Y" if target_str in href else "",
                        "source": "press_html",
                    }
                )
                if len(articles) >= limit * 2:
                    break

        if len(articles) >= limit:
            break

    articles.sort(key=lambda x: (0 if x["date_match"] == "Y" else 1))
    return articles[:limit]

@st.cache_data(ttl=600, show_spinner=False)
def _load_single_paper_headlines(
    paper_name: str,
    oid: str,
    target_date_iso: str,
    limit_per_paper: int,
    use_date_search: bool,
    keyword: str = "",
) -> list[dict[str, str]]:
    target_date = date.fromisoformat(target_date_iso)
    today_kst = datetime.now(KST).date()
    items: list[dict[str, str]] = []
    fetch_mode = "언론사 홈"
    err_msg = ""

    try:
        if use_date_search or target_date != today_kst:
            items = _parse_naver_search_headlines(paper_name, target_date, limit_per_paper, keyword=keyword)
            fetch_mode = "날짜별 검색"
        if not items:
            items = _parse_naver_press_office_headlines(oid, target_date, limit_per_paper)
            fetch_mode = "언론사 홈"
        if not items:
            items = _parse_naver_office_mobile_headlines(oid, target_date, limit_per_paper)
            fetch_mode = "모바일 언론사 홈"
        if not items and target_date != today_kst:
            fallback = _parse_naver_press_office_headlines(oid, target_date, limit_per_paper)
            if fallback:
                items = fallback
                fetch_mode = "최신 홈 폴백"
    except urllib.error.URLError as e:
        err_msg = f"네트워크 오류: {e.reason}"
    except Exception as e:
        err_msg = f"수집 오류: {e}"

    if not items:
        return [
            {
                "기준일": target_date_iso,
                "신문사": paper_name,
                "순위": 0,
                "헤드라인": err_msg or "해당 조건의 기사를 찾지 못했습니다.",
                "수집방식": fetch_mode,
                "링크": "",
            }
        ]

    out: list[dict[str, str]] = []
    for idx, item in enumerate(items[:limit_per_paper], start=1):
        out.append(
            {
                "기준일": target_date_iso,
                "신문사": paper_name,
                "순위": idx,
                "헤드라인": item["title"],
                "수집방식": fetch_mode,
                "링크": item["url"],
            }
        )
    return out


def load_economic_headlines(
    target_date_iso: str,
    selected_papers: tuple[str, ...],
    limit_per_paper: int,
    use_date_search: bool,
    keyword: str = "",
    progress_callback=None,
) -> pd.DataFrame:
    paper_map = {p["name"]: p for p in ECONOMIC_PAPERS}
    rows: list[dict[str, str]] = []
    total = max(len(selected_papers), 1)

    for idx, name in enumerate(selected_papers, start=1):
        info = paper_map.get(name)
        if not info:
            continue
        if progress_callback is not None:
            progress_callback(idx - 1, total, f"{name} 수집 중... ({idx}/{total})")
        paper_rows = _load_single_paper_headlines(
            name,
            info["oid"],
            target_date_iso,
            limit_per_paper,
            use_date_search,
            keyword=keyword,
        )
        rows.extend(paper_rows)
        if progress_callback is not None:
            progress_callback(idx, total, f"{name} 완료 ({idx}/{total})")

    return pd.DataFrame(rows)

def _build_markdown_digest(df: pd.DataFrame, target_date_iso: str) -> str:
    lines = [f"# {MENU_NAME} ({target_date_iso})", ""]
    if df.empty:
        lines.append("수집된 뉴스가 없습니다.")
        return "\n".join(lines)

    for paper, grp in df.groupby("신문사", sort=False):
        lines.append(f"## {paper}")
        for _, r in grp.iterrows():
            rank = int(r.get("순위", 0))
            title = str(r.get("헤드라인", "")).strip()
            url = str(r.get("링크", "")).strip()
            prefix = f"{rank}. " if rank > 0 else "- "
            if url:
                lines.append(f"{prefix}[{title}]({url})")
            else:
                lines.append(f"{prefix}{title}")
        lines.append("")
    return "\n".join(lines).strip()


def render() -> None:
    st.markdown(f"## 📰 {MENU_NAME}")
    st.caption("경제신문사별 네이버 뉴스 헤드라인을 최근 1달 범위에서 날짜별로 조회하고 요약·다운로드할 수 있습니다.")

    today_kst = datetime.now(KST).date()

    col_date, col_cnt, col_mode, col_btn = st.columns([2.2, 1.5, 2.3, 1.5])
    min_date_kst = today_kst - timedelta(days=30)
    with col_date:
        selected_date = st.date_input(
            "조회 날짜 (최근 1달 · 기본: 당일)",
            value=today_kst,
            min_value=min_date_kst,
            max_value=today_kst,
            key="today_news_date",
        )
    with col_cnt:
        limit_per_paper = st.selectbox(
            "신문사별 건수",
            options=[3, 5, 8, 10],
            index=1,
            key="today_news_limit",
        )
    with col_mode:
        use_date_search = st.checkbox(
            "선택 날짜 기준 검색 모드 강제",
            value=(selected_date != today_kst),
            help="과거 날짜를 선택하면 자동으로 날짜별 검색 모드를 사용합니다.",
            key="today_news_date_search",
        )
    with col_btn:
        st.markdown("<div style=\"height: 28px;\"></div>", unsafe_allow_html=True)
        if st.button("🔄 새로고침", use_container_width=True, key="today_news_refresh"):
            try:
                _load_single_paper_headlines.clear()
            except Exception:
                pass
            try:
                st.cache_data.clear()
            except Exception:
                pass
            st.session_state["today_news_query_nonce"] = st.session_state.get("today_news_query_nonce", 0) + 1
            st.rerun()

    all_paper_names = [p["name"] for p in ECONOMIC_PAPERS]
    selected_papers = st.multiselect(
        "경제신문사 선택",
        options=all_paper_names,
        default=all_paper_names,
        key="today_news_papers",
    )
    col_kw, col_search_btn = st.columns([8, 2])
    with col_kw:
        keyword_filter = st.text_input(
            "헤드라인 키워드 필터 (선택)",
            placeholder="예: 금리, 반도체, 환율, 코스피",
            key="today_news_keyword",
        )
    with col_search_btn:
        st.markdown("<div style=\"height: 28px;\"></div>", unsafe_allow_html=True)
        search_clicked = st.button("🔍 조회", type="primary", use_container_width=True, key="today_news_search_btn")

    if search_clicked:
        st.session_state["today_news_query_nonce"] = st.session_state.get("today_news_query_nonce", 0) + 1

    if not selected_papers:
        st.warning("최소 1개 이상의 경제신문사를 선택해 주세요.")
        return

    target_iso = selected_date.isoformat()
    progress_bar = st.progress(0.0, text=f"{target_iso} 뉴스 수집 준비 중...")
    status_box = st.empty()

    def _on_progress(done: int, total: int, msg: str) -> None:
        ratio = min(max(done / max(total, 1), 0.0), 1.0)
        progress_bar.progress(ratio, text=msg)
        status_box.caption(f"진행 상황: {msg}")

    kw_clean = keyword_filter.strip()
    df = load_economic_headlines(
        target_iso,
        tuple(selected_papers),
        int(limit_per_paper),
        bool(use_date_search),
        keyword=kw_clean,
        progress_callback=_on_progress,
    )
    progress_bar.progress(1.0, text=f"수집 완료 ({len(selected_papers)}/{len(selected_papers)}개 신문사)")
    status_box.empty()

    if kw_clean:
        kw = kw_clean.lower()
        df = df[
            (df["순위"] > 0) & (df["헤드라인"].str.lower().str.contains(kw, na=False))
        ].reset_index(drop=True)

    valid_cnt = int((df["순위"] > 0).sum()) if not df.empty else 0
    st.info(f"기준일: **{target_iso}** | 선택 신문사: **{len(selected_papers)}곳** | 수집 헤드라인: **{valid_cnt}건**")

    view_mode = st.radio(
        "보기 방식",
        options=["신문사별 카드", "표 보기"],
        horizontal=True,
        key="today_news_view_mode",
    )

    if view_mode == "신문사별 카드":
        cols = st.columns(2)
        for idx, paper in enumerate(selected_papers):
            grp = df[df["신문사"] == paper]
            with cols[idx % 2]:
                with st.container(border=True):
                    st.markdown(f"### {paper}")
                    if grp.empty:
                        st.caption("조건에 맞는 헤드라인이 없습니다.")
                        continue
                    for _, r in grp.iterrows():
                        rank = int(r.get("순위", 0))
                        title = str(r.get("헤드라인", "")).strip()
                        url = str(r.get("링크", "")).strip()
                        if rank > 0 and url:
                            st.markdown(f"{rank}. [{title}]({url})")
                        else:
                            st.caption(title)
    else:
        st.dataframe(
            df,
            use_container_width=True,
            hide_index=True,
            column_config={
                "링크": st.column_config.LinkColumn("원문 링크", display_text="열기"),
            },
        )

    md_text = _build_markdown_digest(df, target_iso)
    csv_bytes = df.to_csv(index=False).encode("utf-8-sig")

    col_dl_md, col_dl_csv = st.columns(2)
    with col_dl_md:
        st.download_button(
            label="📥 마크다운 요약 다운로드 (.md)",
            data=md_text.encode("utf-8"),
            file_name=f"today_news_{target_iso}.md",
            mime="text/markdown",
            use_container_width=True,
            key="today_news_dl_md",
        )
    with col_dl_csv:
        st.download_button(
            label="📥 CSV 다운로드 (.csv)",
            data=csv_bytes,
            file_name=f"today_news_{target_iso}.csv",
            mime="text/csv",
            use_container_width=True,
            key="today_news_dl_csv",
        )


if __name__ == "__main__":
    st.set_page_config(page_title=MENU_NAME, layout="wide")
    render()
