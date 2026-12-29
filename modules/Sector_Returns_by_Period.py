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
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Referer": "https://finance.naver.com/sise/sise_group.naver?type=upjong",
}


def _create_session() -> requests.Session:
    s = requests.Session()
    s.headers.update(HEADERS)
    return s


# ==============================================================================
# 1. 네이버증권 업종 목록 (약 79개) 크롤링 (다중 선택자 + 폴백)
# ==============================================================================
@st.cache_data(ttl=3600 * 6, show_spinner=False)
def fetch_naver_upjong_list() -> tuple[list[dict], str]:
    urls = [
        "https://finance.naver.com/sise/sise_group.naver?type=upjong",
        "https://finance.naver.com/sise/sise_group.naver",
    ]
    last_err = ""
    session = _create_session()

    for url in urls:
        try:
            resp = session.get(url, timeout=15)
            resp.raise_for_status()
            raw = resp.content
            html = ""
            for enc in ("euc-kr", "cp949", "utf-8"):
                try:
                    html = raw.decode(enc)
                    break
                except UnicodeDecodeError:
                    continue
            if not html:
                html = raw.decode("utf-8", errors="replace")

            soup = BeautifulSoup(html, "html.parser")
            seen: set[str] = set()
            upjong_list: list[dict] = []

            selectors = [
                "table.type_1 a[href*='type=upjong']",
                "table a[href*='sise_group_detail.naver']",
                "a[href*='type=upjong']",
            ]
            for sel in selectors:
                for a in soup.select(sel):
                    href = a.get("href", "")
                    name = a.get_text(" ", strip=True)
                    if not name or "no=" not in href:
                        continue
                    qs = parse_qs(urlparse(href).query)
                    no_list = qs.get("no", [])
                    if not no_list:
                        continue
                    upjong_no = no_list[0].strip()
                    if not upjong_no.isdigit() or upjong_no in seen:
                        continue
                    seen.add(upjong_no)
                    upjong_list.append({"업종번호": upjong_no, "업종명": name})
                if upjong_list:
                    return upjong_list, ""
            last_err = f"업종 링크 0건 ({url})"
        except Exception as e:
            last_err = f"{url} -> {e}"

    return [], last_err


# ==============================================================================
# 2. 네이버증권 업종별 월별 수익률 조회 (다중 소스 + 일봉 리샘플 폴백)
# ==============================================================================
def _parse_fchart_closes(html_text: str) -> dict[str, float]:
    closes: dict[str, float] = {}
    for item in re.findall(r'<item data="([^"]+)"', html_text or ""):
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


def _fetch_naver_mobile_upjong_closes(session: requests.Session, upjong_no: str, months_back: int) -> dict[str, float]:
    """
    네이버 모바일 증권 API에서 업종 일별/월별 시세를 조회합니다.
    """
    endpoints = [
        f"https://m.stock.naver.com/api/domestic/upjong/{upjong_no}/price?page=1&pageSize=120",
        f"https://api.stock.naver.com/chart/domestic/upjong/{upjong_no}?periodType=month&range={max(12, months_back + 4)}M",
    ]
    closes: dict[str, float] = {}
    for url in endpoints:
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
def fetch_upjong_monthly_returns(upjong_no: str, upjong_name: str, months_back: int = 3) -> dict[str, float]:
    session = _create_session()
    closes_by_ym: dict[str, float] = {}

    # 1순위: fchart 월봉 -> 안 되면 일봉으로 월말 종가 추출
    for timeframe, cnt in (("month", max(12, months_back + 4)), ("day", 420)):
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

    # 2순위: 모바일/차트 JSON API
    if len(closes_by_ym) < 2:
        closes_by_ym = _fetch_naver_mobile_upjong_closes(session, upjong_no, months_back)

    # 3순위: 상세 페이지 구성종목 등락률 평균 폴백
    if len(closes_by_ym) < 2:
        detail_url = f"https://finance.naver.com/sise/sise_group_detail.naver?type=upjong&no={upjong_no}"
        try:
            r2 = session.get(detail_url, timeout=10)
            if r2.status_code == 200:
                html = r2.content.decode("euc-kr", errors="replace")
                soup = BeautifulSoup(html, "html.parser")
                pct_vals = []
                for tr in soup.select("table.type_5 tr"):
                    tds = tr.find_all("td")
                    if len(tds) >= 4:
                        txt = tds[3].get_text(" ", strip=True).replace("%", "").replace("+", "").replace(",", "")
                        try:
                            pct_vals.append(float(txt))
                        except ValueError:
                            continue
                if pct_vals:
                    ym_now = datetime.now(KST).strftime("%Y-%m")
                    return {ym_now: round(sum(pct_vals) / len(pct_vals), 2)}
        except Exception:
            pass
        return {}

    ordered_yms = sorted(closes_by_ym.keys())
    returns: dict[str, float] = {}
    for i in range(1, len(ordered_yms)):
        prev_ym, cur_ym = ordered_yms[i - 1], ordered_yms[i]
        prev_px, cur_px = closes_by_ym[prev_ym], closes_by_ym[cur_ym]
        if prev_px > 0:
            returns[cur_ym] = round((cur_px / prev_px - 1.0) * 100.0, 2)
    return returns


def collect_all_upjong_returns(months_back: int = 3, max_workers: int = 8) -> tuple[pd.DataFrame, pd.DataFrame, list[str], str]:
    upjong_list, list_err = fetch_naver_upjong_list()
    if not upjong_list:
        return pd.DataFrame(), pd.DataFrame(), [], f"업종 목록 수집 실패: {list_err}"

    all_records: list[dict] = []
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {
            executor.submit(fetch_upjong_monthly_returns, u["업종번호"], u["업종명"], months_back): u
            for u in upjong_list
        }
        for fut in as_completed(futures):
            u = futures[fut]
            try:
                m_rets = fut.result()
                for ym, val in m_rets.items():
                    all_records.append(
                        {
                            "업종번호": u["업종번호"],
                            "업종명": u["업종명"],
                            "월": ym,
                            "수익률(%)": val,
                        }
                    )
            except Exception:
                continue

    if not all_records:
        return (
            pd.DataFrame(),
            pd.DataFrame(),
            [],
            f"업종 목록 {len(upjong_list)}개는 확인되었으나 월별 시세 응답이 비어 있습니다.",
        )

    df_long = pd.DataFrame(all_records)
    available_yms = sorted(df_long["월"].unique().tolist())
    target_yms = available_yms[-months_back:] if len(available_yms) >= months_back else available_yms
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

    return df_wide, df_long, target_yms, ""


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
    df_top5_detail = pd.DataFrame(detail_rows)

    pivot_rows = []
    for rank in range(1, top_n + 1):
        rec = {"순위": f"{rank}위"}
        for ym in target_yms:
            m = df_top5_detail[(df_top5_detail["월"] == ym) & (df_top5_detail["순위"] == rank)]
            if not m.empty:
                r = m.iloc[0]
                rec[ym] = f"{r['업종명']} ({r['수익률(%)']:+.2f}%)"
            else:
                rec[ym] = "-"
        pivot_rows.append(rec)
    df_top5_pivot = pd.DataFrame(pivot_rows)
    return df_top5_pivot, df_top5_detail


def to_excel_bytes(
    df_wide: pd.DataFrame,
    df_top5_pivot: pd.DataFrame,
    df_top5_detail: pd.DataFrame,
) -> io.BytesIO:
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        df_top5_pivot.to_excel(writer, index=False, sheet_name="월별_TOP5_요약")
        df_top5_detail.to_excel(writer, index=False, sheet_name="월별_TOP5_상세")
        df_wide.to_excel(writer, index=False, sheet_name="전체업종_월별수익률")

        from openpyxl.styles import Alignment, Font, PatternFill

        header_fill = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
        header_font = Font(color="FFFFFF", bold=True)
        for ws in writer.sheets.values():
            for cell in ws[1]:
                cell.fill = header_fill
                cell.font = header_font
                cell.alignment = Alignment(horizontal="center", vertical="center")
            ws.freeze_panes = "A2"
            ws.auto_filter.ref = ws.dimensions
            for col in ws.columns:
                col_letter = col[0].column_letter
                ws.column_dimensions[col_letter].width = max(13, min(30, max(len(str(c.value or "")) for c in col) + 4))

    output.seek(0)
    return output


def render():
    st.title(f"📊 {MENU_NAME}")
    st.caption(
        "전종목 업로드 없이 **네이버증권 업종별 시세(약 79개)**를 크롤링하여 "
        "**전체 업종의 월별 수익률 변화**와 **월별 TOP 5 업종 요약표**를 한 번에 확인합니다."
    )

    c1, c2, c3 = st.columns([1.4, 1.4, 1.2])
    with c1:
        months_back = st.selectbox("분석 기간(개월)", options=[3, 6, 12], index=0, format_func=lambda x: f"최근 {x}개월")
    with c2:
        top_n = st.number_input("월별 상위 업종 수", min_value=1, max_value=20, value=5, step=1)
    with c3:
        st.write("")
        st.write("")
        run_btn = st.button("🔄 네이버증권 업종 수익률 조회", type="primary", use_container_width=True)

    sig = f"{months_back}"
    if run_btn or st.session_state.get("naver_upjong_sig") != sig:
        with st.spinner("네이버증권 전체 업종(약 79개) 월별 수익률을 수집 중입니다..."):
            df_wide, df_long, target_yms, err_msg = collect_all_upjong_returns(months_back=int(months_back))
            st.session_state["naver_upjong_wide"] = df_wide
            st.session_state["naver_upjong_long"] = df_long
            st.session_state["naver_upjong_yms"] = target_yms
            st.session_state["naver_upjong_err"] = err_msg
            st.session_state["naver_upjong_sig"] = sig
    else:
        df_wide = st.session_state.get("naver_upjong_wide", pd.DataFrame())
        df_long = st.session_state.get("naver_upjong_long", pd.DataFrame())
        target_yms = st.session_state.get("naver_upjong_yms", [])
        err_msg = st.session_state.get("naver_upjong_err", "")

    if df_wide.empty or df_long.empty:
        st.error(f"네이버증권 업종 시세 데이터를 수집하지 못했습니다. {err_msg}".strip())
        if st.button("캐시 초기화 후 재시도"):
            st.cache_data.clear()
            st.session_state.pop("naver_upjong_sig", None)
            st.rerun()
        return

    df_top5_pivot, df_top5_detail = build_monthly_top5_tables(df_long, target_yms, top_n=int(top_n))

    today_str = datetime.now(KST).strftime("%Y%m%d")
    out_filename = f"네이버업종_월별수익률_전체및TOP{int(top_n)}_{today_str}.xlsx"
    st.download_button(
        label=f"📥 엑셀 다운로드 ({out_filename})",
        data=to_excel_bytes(df_wide, df_top5_pivot, df_top5_detail),
        file_name=out_filename,
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        type="primary",
    )

    m1, m2, m3 = st.columns(3)
    m1.metric("수집 업종 수", f"{len(df_wide):,}개")
    m2.metric("분석 월 수", f"{len(target_yms):,}개월")
    m3.metric("기간 평균 1위 업종", f"{df_wide.iloc[0]['업종명']} ({df_wide.iloc[0]['기간평균(%)']:+.2f}%)")

    st.subheader(f"🏆 월별 수익률 TOP {int(top_n)} 업종 요약표")
    st.dataframe(df_top5_pivot, use_container_width=True)

    st.subheader("📈 전체 업종 월별 수익률 변화표 (전체 약 79개)")
    kw = st.text_input("업종명 검색", placeholder="예: 반도체, 화학, 조선, 은행")
    view_wide = df_wide.copy()
    if kw.strip():
        view_wide = view_wide[view_wide["업종명"].str.contains(kw.strip(), case=False, na=False)]
    st.dataframe(view_wide, use_container_width=True, height=580)

    with st.expander(f"📋 월별 TOP {int(top_n)} 상세 내역 보기"):
        st.dataframe(df_top5_detail, use_container_width=True, height=360)


if __name__ == "__main__":
    st.set_page_config(page_title=MENU_NAME, layout="wide")
    render()
