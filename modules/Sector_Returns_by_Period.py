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

# HTML에서 업종별 시세(현재 등락률 + 대표종목 코드)를 가져오고,
# 대표종목(또는 ETF)의 월봉 시세로 월별 수익률을 계산합니다.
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
# 1. 네이버증권 업종 목록 (약 79개) HTML 파싱 (정규식 + BeautifulSoup 이중 파싱)
# ==============================================================================
@st.cache_data(ttl=3600 * 6, show_spinner=False)
def fetch_naver_upjong_list() -> tuple[list[dict], list[str]]:
    url = "https://finance.naver.com/sise/sise_group.naver?type=upjong"
    diagnostics: list[str] = []
    session = _create_session()

    try:
        resp = session.get(url, timeout=15)
        html = _decode_html(resp.content)
        diagnostics.append(f"HTML {url} -> status={resp.status_code}, len={len(html)}")
        if resp.status_code != 200 or not html:
            return [], diagnostics

        soup = BeautifulSoup(html, "html.parser")
        seen: set[str] = set()
        upjong_list: list[dict] = []

        # 1차: BeautifulSoup으로 href에 no= 와 upjong/sise_group_detail 이 포함된 모든 링크 탐색
        for a in soup.find_all("a", href=True):
            href = a["href"]
            if "no=" not in href:
                continue
            if ("upjong" not in href) and ("sise_group_detail" not in href):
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

        # 2차: 정규식으로 HTML 원문에서 직접 추출 (soup이 비어 있을 때 대비)
        if len(upjong_list) < 10:
            pattern = re.compile(
                r'href="[^"]*(?:sise_group_detail\.naver|type=upjong)[^"]*no=(\d+)[^"]*"[^>]*>\s*([^<]+?)\s*</a>',
                re.IGNORECASE,
            )
            for upjong_no, raw_name in pattern.findall(html):
                name = re.sub(r"\s+", " ", raw_name).strip()
                if upjong_no.isdigit() and name and upjong_no not in seen:
                    seen.add(upjong_no)
                    upjong_list.append({"업종번호": upjong_no, "업종명": name})

        diagnostics.append(f"파싱된 업종 수: {len(upjong_list)}개")
        return upjong_list, diagnostics
    except Exception as e:
        diagnostics.append(f"HTML 요청 오류: {e}")
        return [], diagnostics


# ==============================================================================
# 2. 업종 상세 페이지에서 구성 종목코드(상위 N개) 추출 -> fchart 월봉 평균수익률 계산
# ==============================================================================
@st.cache_data(ttl=3600 * 6, show_spinner=False)
def fetch_upjong_top_codes(upjong_no: str, max_codes: int = 10) -> tuple[list[str], float | None]:
    """
    업종 상세 페이지(sise_group_detail.naver?type=upjong&no=...)에서
    1) 구성 종목코드 상위 max_codes개
    2) 페이지에 표시된 업종 당일 등락률(%)
    을 추출합니다.
    """
    url = f"https://finance.naver.com/sise/sise_group_detail.naver?type=upjong&no={upjong_no}"
    session = _create_session()
    try:
        r = session.get(url, timeout=12)
        if r.status_code != 200:
            return [], None
        html = _decode_html(r.content)

        # 구성 종목코드 추출 (code=XXXXXX)
        codes: list[str] = []
        seen: set[str] = set()
        for m in re.findall(r'href="/item/main\.naver\?code=([0-9]{6})"', html):
            if m not in seen:
                seen.add(m)
                codes.append(m)
            if len(codes) >= max_codes:
                break

        # 당일 업종 등락률 추출 (폴백용)
        today_rate = None
        soup = BeautifulSoup(html, "html.parser")
        for td in soup.select("table.type_1 td"):
            txt = td.get_text(" ", strip=True)
            if "%" in txt:
                m_pct = re.search(r"([+-]?\d+(?:\.\d+)?)\s*%", txt)
                if m_pct:
                    try:
                        today_rate = float(m_pct.group(1))
                        break
                    except ValueError:
                        continue

        return codes, today_rate
    except Exception:
        return [], None


@st.cache_data(ttl=3600 * 6, show_spinner=False)
def fetch_stock_monthly_returns(code: str, months_back: int = 3) -> dict[str, float]:
    """
    실제 종목코드(6자리)는 fchart.stock.naver.com 에서 100% 월봉 데이터를 제공합니다.
    """
    url = (
        f"https://fchart.stock.naver.com/sise.nhn"
        f"?symbol={code}&timeframe=month&count={max(12, months_back + 4)}&requestType=0"
    )
    session = _create_session()
    closes: dict[str, float] = {}
    try:
        r = session.get(url, timeout=10)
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

    ordered_yms = sorted(closes.keys())
    rets: dict[str, float] = {}
    for i in range(1, len(ordered_yms)):
        prev_ym, cur_ym = ordered_yms[i - 1], ordered_yms[i]
        prev_px, cur_px = closes[prev_ym], closes[cur_ym]
        if prev_px > 0:
            rets[cur_ym] = (cur_px / prev_px - 1.0) * 100.0
    return rets


def compute_one_upjong_monthly_returns(upjong_no: str, months_back: int, sample_stocks: int = 8) -> dict[str, float]:
    codes, today_rate = fetch_upjong_top_codes(upjong_no, max_codes=sample_stocks)
    if not codes:
        return {}

    monthly_buckets: dict[str, list[float]] = {}
    for code in codes:
        s_rets = fetch_stock_monthly_returns(code, months_back=months_back)
        for ym, val in s_rets.items():
            monthly_buckets.setdefault(ym, []).append(val)

    if monthly_buckets:
        return {ym: round(sum(vals) / len(vals), 2) for ym, vals in monthly_buckets.items() if vals}

    if today_rate is not None:
        return {datetime.now(KST).strftime("%Y-%m"): round(today_rate, 2)}
    return {}


def collect_all_upjong_returns(
    months_back: int = 3,
    sample_stocks: int = 8,
    max_workers: int = 10,
) -> tuple[pd.DataFrame, pd.DataFrame, list[str], list[str]]:
    upjong_list, diagnostics = fetch_naver_upjong_list()
    if not upjong_list:
        return pd.DataFrame(), pd.DataFrame(), [], diagnostics

    records: list[dict] = []
    progress = st.progress(0, text=f"네이버 업종 {len(upjong_list)}개 월별 수익률 계산 중...")
    total = len(upjong_list)
    done = 0

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {
            executor.submit(compute_one_upjong_monthly_returns, u["업종번호"], months_back, sample_stocks): u
            for u in upjong_list
        }
        for fut in as_completed(futures):
            u = futures[fut]
            done += 1
            try:
                m_rets = fut.result()
                for ym, val in m_rets.items():
                    records.append(
                        {
                            "업종번호": u["업종번호"],
                            "업종명": u["업종명"],
                            "월": ym,
                            "수익률(%)": val,
                        }
                    )
            except Exception:
                pass
            if total > 0 and (done % 5 == 0 or done == total):
                progress.progress(min(1.0, done / total), text=f"업종 월별 수익률 계산 중... ({done}/{total})")

    progress.empty()
    diagnostics.append(f"수집된 월별 데이터 행 수: {len(records):,}건")

    if not records:
        return pd.DataFrame(), pd.DataFrame(), [], diagnostics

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
    return df_wide, df_long, target_yms, diagnostics


def build_monthly_top5_tables(df_long: pd.DataFrame, target_yms: list[str], top_n: int = 5) -> tuple[pd.DataFrame, pd.DataFrame]:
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
    st.caption(
        "네이버증권 **업종별 시세(약 79개)** 목록에서 각 업종의 구성 종목 월봉(`fchart`)을 병렬 조회해 "
        "**전체 업종의 월별 평균수익률 변화**와 **월별 TOP 5 업종 요약표**를 산출합니다."
    )

    c1, c2, c3, c4 = st.columns([1.2, 1.0, 1.2, 1.2])
    with c1:
        months_back = st.selectbox("분석 기간(개월)", options=[3, 6, 12], index=0, format_func=lambda x: f"최근 {x}개월")
    with c2:
        top_n = st.number_input("월별 상위 업종 수", min_value=1, max_value=20, value=5, step=1)
    with c3:
        sample_stocks = st.selectbox(
            "업종당 평균 종목 수",
            options=[5, 8, 12, 20],
            index=1,
            help="업종 상세 페이지 상단 구성종목 중 몇 개 종목의 월봉 평균을 낼지 선택합니다.",
        )
    with c4:
        st.write("")
        st.write("")
        run_btn = st.button("🔄 업종 수익률 조회", type="primary", use_container_width=True)

    sig = f"{months_back}|{sample_stocks}"
    if run_btn or st.session_state.get("upjong_sig_v5") != sig:
        df_wide, df_long, target_yms, diagnostics = collect_all_upjong_returns(
            months_back=int(months_back),
            sample_stocks=int(sample_stocks),
        )
        st.session_state["upjong_wide_v5"] = df_wide
        st.session_state["upjong_long_v5"] = df_long
        st.session_state["upjong_yms_v5"] = target_yms
        st.session_state["upjong_diag_v5"] = diagnostics
        st.session_state["upjong_sig_v5"] = sig
    else:
        df_wide = st.session_state.get("upjong_wide_v5", pd.DataFrame())
        df_long = st.session_state.get("upjong_long_v5", pd.DataFrame())
        target_yms = st.session_state.get("upjong_yms_v5", [])
        diagnostics = st.session_state.get("upjong_diag_v5", [])

    if df_wide.empty or df_long.empty:
        st.error("네이버증권 업종별 월별 수익률 데이터를 수집하지 못했습니다.")
        with st.expander("진단 로그 보기", expanded=True):
            for d in diagnostics:
                st.text(d)
        if st.button("캐시 초기화 후 재시도"):
            st.cache_data.clear()
            st.session_state.pop("upjong_sig_v5", None)
            st.rerun()
        return

    df_pivot, df_detail = build_monthly_top5_tables(df_long, target_yms, top_n=int(top_n))
    today_str = datetime.now(KST).strftime("%Y%m%d")
    out_filename = f"네이버업종_월별수익률_전체및TOP{int(top_n)}_{today_str}.xlsx"

    st.download_button(
        label=f"📥 엑셀 다운로드 ({out_filename})",
        data=to_excel_bytes(df_wide, df_pivot, df_detail),
        file_name=out_filename,
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        type="primary",
    )

    m1, m2, m3 = st.columns(3)
    m1.metric("수집 업종 수", f"{len(df_wide):,}개")
    m2.metric("분석 월 수", f"{len(target_yms):,}개월")
    m3.metric("기간 평균 1위 업종", f"{df_wide.iloc[0]['업종명']} ({df_wide.iloc[0]['기간평균(%)']:+.2f}%)")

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
