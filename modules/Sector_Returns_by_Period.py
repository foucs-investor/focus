from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
import io
import re
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup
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
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
    "Referer": "https://finance.naver.com/sise/sise_group.naver?type=upjong",
}

# HTML 파싱이 차단되거나 마크업이 바뀐 경우를 대비한 주요 네이버 업종 번호 백업 목록
FALLBACK_UPJONG_LIST = [
    {"업종번호": "261", "업종명": "반도체와반도체장비"},
    {"업종번호": "262", "업종명": "IT부품"},
    {"업종번호": "263", "업종명": "디스플레이패널"},
    {"업종번호": "264", "업종명": "전기장비"},
    {"업종번호": "265", "업종명": "전자장비와기기"},
    {"업종번호": "266", "업종명": "컴퓨터와주변기기"},
    {"업종번호": "267", "업종명": "소프트웨어"},
    {"업종번호": "268", "업종명": "IT서비스"},
    {"업종번호": "269", "업종명": "통신장비"},
    {"업종번호": "270", "업종명": "무선통신서비스"},
    {"업종번호": "271", "업종명": "화학"},
    {"업종번호": "272", "업종명": "제약"},
    {"업종번호": "273", "업종명": "생물공학"},
    {"업종번호": "274", "업종명": "의료장비와서비스"},
    {"업종번호": "275", "업종명": "자동차"},
    {"업종번호": "276", "업종명": "자동차부품"},
    {"업종번호": "277", "업종명": "조선"},
    {"업종번호": "278", "업종명": "기계"},
    {"업종번호": "279", "업종명": "항공화물운송과물류"},
    {"업종번호": "280", "업종명": "해운사"},
    {"업종번호": "281", "업종명": "철강"},
    {"업종번호": "282", "업종명": "비철금속"},
    {"업종번호": "283", "업종명": "건설"},
    {"업종번호": "284", "업종명": "에너지장비및서비스"},
    {"업종번호": "285", "업종명": "가스유틸리티"},
    {"업종번호": "286", "업종명": "전기유틸리티"},
    {"업종번호": "287", "업종명": "은행"},
    {"업종번호": "288", "업종명": "증권"},
    {"업종번호": "289", "업종명": "보험"},
    {"업종번호": "290", "업종명": "기타금융"},
    {"업종번호": "291", "업종명": "식품"},
    {"업종번호": "292", "업종명": "음료"},
    {"업종번호": "293", "업종명": "화장품"},
    {"업종번호": "294", "업종명": "섬유,의류,신발,호화품"},
    {"업종번호": "295", "업종명": "호텔,레스토랑,레저"},
    {"업종번호": "296", "업종명": "엔터테인먼트"},
    {"업종번호": "297", "업종명": "방송과엔터테인먼트"},
    {"업종번호": "298", "업종명": "백화점과일반상점"},
    {"업종번호": "299", "업종명": "인터넷과카탈로그소매"},
]


def _create_session() -> requests.Session:
    s = requests.Session()
    s.headers.update(HEADERS)
    return s


def _decode_html(raw: bytes) -> str:
    for enc in ("euc-kr", "cp949", "utf-8"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


# ==============================================================================
# 1. 업종 목록 수집 (HTML 크롤링 -> 모바일 API -> 내장 백업 목록)
# ==============================================================================
@st.cache_data(ttl=3600 * 6, show_spinner=False)
def fetch_naver_upjong_list() -> tuple[list[dict], list[str], str]:
    diagnostics: list[str] = []
    session = _create_session()

    # 1차: 네이버 금융 HTML 업종 그룹 페이지
    urls = [
        "https://finance.naver.com/sise/sise_group.naver?type=upjong",
        "https://finance.naver.com/sise/sise_group.naver",
    ]
    for url in urls:
        try:
            resp = session.get(url, timeout=15)
            html = _decode_html(resp.content)
            diagnostics.append(f"HTML {url} -> status={resp.status_code}, len={len(html)}")
            if resp.status_code != 200 or not html:
                continue

            soup = BeautifulSoup(html, "html.parser")
            seen: set[str] = set()
            upjong_list: list[dict] = []

            for a in soup.find_all("a", href=True):
                href = a["href"]
                if "sise_group_detail.naver" not in href and "type=upjong" not in href:
                    continue
                qs = parse_qs(urlparse(href).query)
                no_vals = qs.get("no", [])
                if not no_vals:
                    continue
                upjong_no = no_vals[0].strip()
                name = re.sub(r"\s+", " ", a.get_text(" ", strip=True)).strip()
                if not upjong_no.isdigit() or not name or upjong_no in seen:
                    continue
                seen.add(upjong_no)
                upjong_list.append({"업종번호": upjong_no, "업종명": name})

            if len(upjong_list) >= 10:
                return upjong_list, diagnostics, "HTML_SCRAPE"
        except Exception as e:
            diagnostics.append(f"HTML {url} -> error={e}")

    # 2차: 네이버 모바일 증권 업종 그룹 API
    api_urls = [
        "https://m.stock.naver.com/api/stocks/upjong",
        "https://m.stock.naver.com/api/domestic/group/upjong",
    ]
    for api_url in api_urls:
        try:
            resp = session.get(api_url, timeout=12)
            diagnostics.append(f"API {api_url} -> status={resp.status_code}, len={len(resp.text)}")
            if resp.status_code != 200:
                continue
            data = resp.json()
            rows = data if isinstance(data, list) else (data.get("groups") or data.get("list") or [])
            upjong_list = []
            seen = set()
            for r in rows:
                if not isinstance(r, dict):
                    continue
                no = str(r.get("no") or r.get("categoryId") or r.get("code") or "").strip()
                name = str(r.get("name") or r.get("categoryName") or "").strip()
                if no.isdigit() and name and no not in seen:
                    seen.add(no)
                    upjong_list.append({"업종번호": no, "업종명": name})
            if len(upjong_list) >= 10:
                return upjong_list, diagnostics, "MOBILE_API"
        except Exception as e:
            diagnostics.append(f"API {api_url} -> error={e}")

    # 3차: 내장 백업 업종 목록 (차단/마크업 변경 시에도 동작 보장)
    diagnostics.append(f"FALLBACK -> 내장 업종 {len(FALLBACK_UPJONG_LIST)}개 사용")
    return list(FALLBACK_UPJONG_LIST), diagnostics, "BUILTIN_FALLBACK"


# ==============================================================================
# 2. 업종별 월별 수익률 조회 (fchart 월봉/일봉 -> 모바일 차트 API)
# ==============================================================================
def _parse_fchart_closes(xml_text: str) -> dict[str, float]:
    closes: dict[str, float] = {}
    for item in re.findall(r'<item data="([^"]+)"', xml_text or ""):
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
    return closes


def _fetch_mobile_closes(session: requests.Session, upjong_no: str, months_back: int) -> dict[str, float]:
    urls = [
        f"https://m.stock.naver.com/api/domestic/upjong/{upjong_no}/price?page=1&pageSize=120",
        f"https://api.stock.naver.com/chart/domestic/upjong/{upjong_no}?periodType=month&range={max(12, months_back + 6)}M",
    ]
    closes: dict[str, float] = {}
    for url in urls:
        try:
            r = session.get(url, timeout=10)
            if r.status_code != 200:
                continue
            data = r.json()
            rows = data if isinstance(data, list) else (data.get("priceInfos") or data.get("list") or [])
            if not isinstance(rows, list):
                continue
            for row in rows:
                if not isinstance(row, dict):
                    continue
                dt_raw = str(row.get("localTradedAt") or row.get("dt") or row.get("date") or "")
                ymd = re.sub(r"[^0-9]", "", dt_raw)
                if len(ymd) < 6:
                    continue
                ym = f"{ymd[:4]}-{ymd[4:6]}"
                px_raw = row.get("closePrice") or row.get("close") or row.get("nv")
                try:
                    px = float(str(px_raw).replace(",", "").strip())
                    if px > 0:
                        closes[ym] = px
                except (ValueError, TypeError):
                    continue
            if len(closes) >= 2:
                return closes
        except Exception:
            continue
    return closes


@st.cache_data(ttl=3600 * 3, show_spinner=False)
def fetch_upjong_monthly_returns(upjong_no: str, months_back: int = 3) -> dict[str, float]:
    session = _create_session()
    closes_by_ym: dict[str, float] = {}

    for timeframe, cnt in (("month", max(12, months_back + 6)), ("day", 450)):
        url = (
            f"https://fchart.stock.naver.com/sise.nhn"
            f"?symbol=UPJONG_{upjong_no}&timeframe={timeframe}&count={cnt}&requestType=0"
        )
        try:
            r = session.get(url, timeout=10)
            if r.status_code == 200 and "<item data=" in r.text:
                parsed = _parse_fchart_closes(r.text)
                if len(parsed) >= 2:
                    closes_by_ym = parsed
                    break
        except Exception:
            continue

    if len(closes_by_ym) < 2:
        closes_by_ym = _fetch_mobile_closes(session, upjong_no, months_back)

    ordered_yms = sorted(closes_by_ym.keys())
    returns: dict[str, float] = {}
    for i in range(1, len(ordered_yms)):
        prev_ym, cur_ym = ordered_yms[i - 1], ordered_yms[i]
        prev_px, cur_px = closes_by_ym[prev_ym], closes_by_ym[cur_ym]
        if prev_px > 0:
            returns[cur_ym] = round((cur_px / prev_px - 1.0) * 100.0, 2)
    return returns


def collect_all_upjong_returns(months_back: int = 3, max_workers: int = 8) -> tuple[pd.DataFrame, pd.DataFrame, list[str], list[str], str]:
    upjong_list, diagnostics, source_mode = fetch_naver_upjong_list()
    records: list[dict] = []

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {
            executor.submit(fetch_upjong_monthly_returns, u["업종번호"], months_back): u
            for u in upjong_list
        }
        for fut in as_completed(futures):
            u = futures[fut]
            try:
                m_rets = fut.result()
                for ym, val in m_rets.items():
                    records.append({"업종번호": u["업종번호"], "업종명": u["업종명"], "월": ym, "수익률(%)": val})
            except Exception:
                continue

    if not records:
        return pd.DataFrame(), pd.DataFrame(), [], diagnostics, source_mode

    df_long = pd.DataFrame(records)
    avail_yms = sorted(df_long["월"].unique().tolist())
    target_yms = avail_yms[-months_back:] if len(avail_yms) >= months_back else avail_yms
    df_long = df_long[df_long["월"].isin(target_yms)].copy()

    df_wide = df_long.pivot_table(index="업종명", columns="월", values="수익률(%)", aggfunc="mean").reset_index()
    for ym in target_yms:
        if ym not in df_wide.columns:
            df_wide[ym] = None

    df_wide["기간평균(%)"] = df_wide[target_yms].mean(axis=1).round(2)

    def _cum_ret(row):
        vals = [row[ym] for ym in target_yms if pd.notna(row[ym])]
        if not vals:
            return None
        acc = 1.0
        for v in vals:
            acc *= (1.0 + float(v) / 100.0)
        return round((acc - 1.0) * 100.0, 2)

    df_wide["기간누적(%)"] = df_wide.apply(_cum_ret, axis=1)
    df_wide = df_wide[["업종명"] + target_yms + ["기간평균(%)", "기간누적(%)"]]
    df_wide = df_wide.sort_values(by="기간평균(%)", ascending=False).reset_index(drop=True)
    return df_wide, df_long, target_yms, diagnostics, source_mode


def build_monthly_top5_tables(df_long: pd.DataFrame, target_yms: list[str], top_n: int = 5) -> tuple[pd.DataFrame, pd.DataFrame]:
    detail_rows = []
    for ym in target_yms:
        sub = df_long[df_long["월"] == ym].sort_values(by="수익률(%)", ascending=False).head(top_n).reset_index(drop=True)
        for rank_idx, r in sub.iterrows():
            detail_rows.append(
                {"월": ym, "순위": rank_idx + 1, "업종명": r["업종명"], "수익률(%)": round(float(r["수익률(%)"]), 2)}
            )
    df_detail = pd.DataFrame(detail_rows)

    pivot_rows = []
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


def to_excel_bytes(df_wide: pd.DataFrame, df_pivot: pd.DataFrame, df_detail: pd.DataFrame) -> io.BytesIO:
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        df_pivot.to_excel(writer, index=False, sheet_name="월별_TOP5_요약")
        df_detail.to_excel(writer, index=False, sheet_name="월별_TOP5_상세")
        df_wide.to_excel(writer, index=False, sheet_name="전체업종_월별수익률")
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


def render():
    st.title(f"📊 {MENU_NAME}")
    st.caption("네이버증권 업종별 시세(HTML → 모바일 API → 내장 백업 순)로 전체 월별 수익률 및 TOP 5를 조회합니다.")

    c1, c2, c3 = st.columns([1.4, 1.4, 1.2])
    with c1:
        months_back = st.selectbox("분석 기간(개월)", options=[3, 6, 12], index=0, format_func=lambda x: f"최근 {x}개월")
    with c2:
        top_n = st.number_input("월별 상위 업종 수", min_value=1, max_value=20, value=5, step=1)
    with c3:
        st.write("")
        st.write("")
        run_btn = st.button("🔄 업종 수익률 조회", type="primary", use_container_width=True)

    sig = f"{months_back}"
    if run_btn or st.session_state.get("upjong_sig_v4") != sig:
        with st.spinner("업종 목록 및 월별 수익률을 수집 중입니다..."):
            df_wide, df_long, target_yms, diagnostics, source_mode = collect_all_upjong_returns(int(months_back))
            st.session_state["upjong_wide_v4"] = df_wide
            st.session_state["upjong_long_v4"] = df_long
            st.session_state["upjong_yms_v4"] = target_yms
            st.session_state["upjong_diag_v4"] = diagnostics
            st.session_state["upjong_src_v4"] = source_mode
            st.session_state["upjong_sig_v4"] = sig
    else:
        df_wide = st.session_state.get("upjong_wide_v4", pd.DataFrame())
        df_long = st.session_state.get("upjong_long_v4", pd.DataFrame())
        target_yms = st.session_state.get("upjong_yms_v4", [])
        diagnostics = st.session_state.get("upjong_diag_v4", [])
        source_mode = st.session_state.get("upjong_src_v4", "")

    if df_wide.empty or df_long.empty:
        st.error("외부 네트워크/차단으로 인해 실시간 업종 시세를 가져오지 못했습니다.")
        with st.expander("진단 로그 보기"):
            for d in diagnostics:
                st.text(d)
        if st.button("캐시 초기화 후 재시도"):
            st.cache_data.clear()
            st.session_state.pop("upjong_sig_v4", None)
            st.rerun()
        return

    df_pivot, df_detail = build_monthly_top5_tables(df_long, target_yms, top_n=int(top_n))
    today_str = datetime.now(KST).strftime("%Y%m%d")
    out_filename = f"네이버업종_월별수익률_전체및TOP{int(top_n)}_{today_str}.xlsx"

    st.caption(f"• 목록 수집 경로: `{source_mode}` | 수집 업종: {len(df_wide):,}개 | 분석 월: {', '.join(target_yms)}")
    st.download_button(
        label=f"📥 엑셀 다운로드 ({out_filename})",
        data=to_excel_bytes(df_wide, df_pivot, df_detail),
        file_name=out_filename,
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        type="primary",
    )

    st.subheader(f"🏆 월별 수익률 TOP {int(top_n)} 업종 요약표")
    st.dataframe(df_pivot, use_container_width=True)

    st.subheader("📈 전체 업종 월별 수익률 변화표")
    kw = st.text_input("업종명 검색", placeholder="예: 반도체, 화학, 조선, 은행")
    view_wide = df_wide.copy()
    if kw.strip():
        view_wide = view_wide[view_wide["업종명"].str.contains(kw.strip(), case=False, na=False)]
    st.dataframe(view_wide, use_container_width=True, height=580)

    with st.expander(f"📋 월별 TOP {int(top_n)} 상세 내역 보기"):
        st.dataframe(df_detail, use_container_width=True, height=360)


if __name__ == "__main__":
    st.set_page_config(page_title=MENU_NAME, layout="wide")
    render()
