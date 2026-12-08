# modules/research_hub.py (GEMINI_API_KEY 불필요 버전)
from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
import re
import sqlite3
import streamlit as st

MENU_NAME = "리서치·우선순위 허브"

BASE_DIR = Path(__file__).resolve().parent.parent
DB_PATH = BASE_DIR / "data" / "research_hub.db"


def _get_conn() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with _get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS sources (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                source_type TEXT NOT NULL,
                title TEXT,
                url_or_ref TEXT,
                raw_text TEXT NOT NULL,
                summary_3lines TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS ideas (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                updated_at TEXT NOT NULL,
                sector TEXT NOT NULL,
                company_name TEXT NOT NULL,
                ticker TEXT DEFAULT '',
                thesis TEXT NOT NULL,
                conviction INTEGER DEFAULT 3,
                impact INTEGER DEFAULT 3,
                stage TEXT DEFAULT '검토'
            );

            CREATE TABLE IF NOT EXISTS schedules (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                idea_id INTEGER,
                company_name TEXT NOT NULL,
                event_date TEXT NOT NULL,
                event_title TEXT NOT NULL,
                note TEXT DEFAULT '',
                FOREIGN KEY (idea_id) REFERENCES ideas(id) ON DELETE SET NULL
            );

            CREATE TABLE IF NOT EXISTS monitors (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                idea_id INTEGER,
                company_name TEXT NOT NULL,
                category TEXT NOT NULL,
                target_point TEXT NOT NULL,
                cycle TEXT DEFAULT '주간',
                last_checked TEXT DEFAULT '',
                status_note TEXT DEFAULT '',
                FOREIGN KEY (idea_id) REFERENCES ideas(id) ON DELETE SET NULL
            );
            """
        )


def _known_companies_and_sectors() -> tuple[list[dict], list[str]]:
    with _get_conn() as conn:
        comp_rows = conn.execute(
            "SELECT DISTINCT company_name, ticker, sector FROM ideas WHERE company_name != ''"
        ).fetchall()
        sec_rows = conn.execute(
            "SELECT DISTINCT sector FROM ideas WHERE sector != ''"
        ).fetchall()
    companies = [dict(r) for r in comp_rows]
    sectors = [r["sector"] for r in sec_rows]
    return companies, sectors


def build_rule_based_draft(source_type: str, title: str, raw_text: str) -> dict:
    """API 없이 본문에서 날짜/기존 종목을 탐지해 검수용 초안을 만듭니다."""
    cleaned = re.sub(r"\s+", " ", raw_text).strip()
    sentences = [s.strip() for s in re.split(r"(?<=[.!?다요])\s+", cleaned) if s.strip()]
    summary_seed = "\n".join(sentences[:3]) if sentences else cleaned[:300]

    companies, sectors = _known_companies_and_sectors()
    matched_company = ""
    matched_ticker = ""
    matched_sector = ""

    for c in companies:
        if c["company_name"] and c["company_name"] in raw_text:
            matched_company = c["company_name"]
            matched_ticker = c.get("ticker") or ""
            matched_sector = c.get("sector") or ""
            break

    if not matched_sector:
        for s in sectors:
            if s and s in raw_text:
                matched_sector = s
                break

    found_dates: list[str] = []
    for m in re.findall(r"\b(20\d{2}-\d{2}-\d{2})\b", raw_text):
        if m not in found_dates:
            found_dates.append(m)

    for m_month, m_day in re.findall(r"(\d{1,2})\s*월\s*(\d{1,2})\s*일", raw_text):
        yr = date.today().year
        cand = f"{yr:04d}-{int(m_month):02d}-{int(m_day):02d}"
        if cand not in found_dates:
            found_dates.append(cand)

    default_event_date = found_dates[0] if found_dates else ""
    default_event_title = title.strip() if title.strip() else f"{source_type} 관련 주요 일정 확인"

    return {
        "summary_3lines": summary_seed,
        "sector": matched_sector,
        "company_name": matched_company,
        "ticker": matched_ticker,
        "thesis": sentences[0] if sentences else "",
        "conviction": 3,
        "impact": 3,
        "event_date": default_event_date,
        "event_title": default_event_title if default_event_date else "",
        "monitor_category": "뉴스·키워드",
        "monitor_target": f"{matched_company or '대상 기업/산업'} 후속 공시·수주·실적 변화 점검",
        "monitor_cycle": "주간",
    }


def save_research_bundle(
    source_type: str,
    title: str,
    url_or_ref: str,
    raw_text: str,
    summary_3lines: str,
    sector: str,
    company_name: str,
    ticker: str,
    thesis: str,
    conviction: int,
    impact: int,
    stage: str,
    event_date: str,
    event_title: str,
    event_note: str,
    monitor_category: str,
    monitor_target: str,
    monitor_cycle: str,
) -> None:
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    sec_clean = (sector or "기타").strip()
    comp_clean = (company_name or "미지정").strip()
    tick_clean = (ticker or "").strip()
    thesis_clean = (thesis or summary_3lines or "").strip()
    sum_clean = (summary_3lines or "").strip()

    with _get_conn() as conn:
        conn.execute(
            """
            INSERT INTO sources (created_at, source_type, title, url_or_ref, raw_text, summary_3lines)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (now_str, source_type, title.strip(), url_or_ref.strip(), raw_text.strip(), sum_clean),
        )

        existing = conn.execute(
            "SELECT id, thesis FROM ideas WHERE company_name = ? AND sector = ?",
            (comp_clean, sec_clean),
        ).fetchone()

        if existing:
            idea_id = existing["id"]
            merged_thesis = existing["thesis"]
            if thesis_clean and thesis_clean not in merged_thesis:
                merged_thesis = f"{merged_thesis} / {thesis_clean}"
            conn.execute(
                """
                UPDATE ideas
                SET updated_at = ?, ticker = COALESCE(NULLIF(?, ''), ticker),
                    thesis = ?, conviction = ?, impact = ?, stage = ?
                WHERE id = ?
                """,
                (now_str, tick_clean, merged_thesis, conviction, impact, stage, idea_id),
            )
        else:
            cur = conn.execute(
                """
                INSERT INTO ideas (updated_at, sector, company_name, ticker, thesis, conviction, impact, stage)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (now_str, sec_clean, comp_clean, tick_clean, thesis_clean, conviction, impact, stage),
            )
            idea_id = cur.lastrowid

        if (event_title or "").strip():
            conn.execute(
                """
                INSERT INTO schedules (idea_id, company_name, event_date, event_title, note)
                VALUES (?, ?, ?, ?, ?)
                """,
                (idea_id, comp_clean, (event_date or "미정").strip(), event_title.strip(), (event_note or "").strip()),
            )

        if (monitor_target or "").strip():
            conn.execute(
                """
                INSERT INTO monitors (idea_id, company_name, category, target_point, cycle)
                VALUES (?, ?, ?, ?, ?)
                """,
                (idea_id, comp_clean, monitor_category, monitor_target.strip(), monitor_cycle),
            )


def _calc_dday_info(event_date_str: str) -> tuple[int | None, int, str]:
    try:
        ev_d = date.fromisoformat(event_date_str[:10])
        diff = (ev_d - date.today()).days
        if diff < 0:
            return diff, 0, f"D+{abs(diff)} (경과)"
        if diff == 0:
            return 0, 5, "D-Day"
        if diff <= 14:
            return diff, 4, f"D-{diff}"
        if diff <= 30:
            return diff, 2, f"D-{diff}"
        return diff, 0, f"D-{diff}"
    except Exception:
        return None, 0, event_date_str or "일정미정"


def get_prioritized_rows() -> list[dict]:
    with _get_conn() as conn:
        rows = conn.execute(
            """
            SELECT
                s.company_name,
                s.event_date,
                s.event_title,
                s.note,
                i.sector,
                i.ticker,
                i.stage,
                i.conviction,
                i.impact,
                i.thesis
            FROM schedules s
            LEFT JOIN ideas i ON s.idea_id = i.id
            """
        ).fetchall()

    result = []
    for r in rows:
        conv = int(r["conviction"] or 3)
        imp = int(r["impact"] or 3)
        diff_days, bonus, dday_label = _calc_dday_info(r["event_date"] or "")
        priority_score = conv + imp + bonus
        result.append(
            {
                "우선순위점수": priority_score,
                "D-Day": dday_label,
                "일정일": r["event_date"] or "",
                "섹터": r["sector"] or "",
                "기업명": r["company_name"],
                "종목코드": r["ticker"] or "",
                "단계": r["stage"] or "",
                "이벤트": r["event_title"],
                "아이디어": r["thesis"] or "",
                "_diff_days": diff_days if diff_days is not None else 99999,
            }
        )

    result.sort(key=lambda x: (-x["우선순위점수"], x["_diff_days"]))
    for item in result:
        item.pop("_diff_days", None)
    return result


def get_ideas_list() -> list[dict]:
    with _get_conn() as conn:
        rows = conn.execute(
            """
            SELECT id, updated_at, sector, company_name, ticker, thesis, conviction, impact, stage
            FROM ideas
            ORDER BY (conviction + impact) DESC, updated_at DESC
            """
        ).fetchall()
    return [dict(r) for r in rows]


def get_monitors_list() -> list[dict]:
    with _get_conn() as conn:
        rows = conn.execute(
            """
            SELECT m.id, m.company_name, m.category, m.target_point, m.cycle,
                   m.last_checked, m.status_note, i.sector
            FROM monitors m
            LEFT JOIN ideas i ON m.idea_id = i.id
            ORDER BY m.id DESC
            """
        ).fetchall()
    return [dict(r) for r in rows]


def update_monitor_check(monitor_id: int, last_checked: str, status_note: str) -> None:
    with _get_conn() as conn:
        conn.execute(
            "UPDATE monitors SET last_checked = ?, status_note = ? WHERE id = ?",
            (last_checked, status_note, monitor_id),
        )


def render() -> None:
    init_db()
    st.markdown("## 🧠 오늘 본 인풋 정리 · 투자 우선순위 · 집중 모니터링")
    st.caption("API 키 없이 동작하는 로컬 초안 추출 + 직접 검수 저장 모드입니다.")

    tab_input, tab_priority, tab_monitor = st.tabs(
        [
            "1️⃣ 오늘 본 것 정리 & 등록",
            "2️⃣ 아이디어 & 스케줄 우선순위",
            "3️⃣ 집중 모니터링 체크리스트",
        ]
    )

    with tab_input:
        col_left, col_right = st.columns([1.0, 1.2], gap="large")

        with col_left:
            st.markdown("#### 오늘 본 자료 입력")
            source_type = st.selectbox(
                "자료 유형",
                ["뉴스", "증권사 리포트", "유튜브 영상", "블로그", "구글 검색/메모"],
                key="rh_noapi_source_type",
            )
            title = st.text_input("제목(선택)", key="rh_noapi_title")
            url_or_ref = st.text_input("링크 또는 출처(선택)", key="rh_noapi_url")
            stage = st.selectbox("아이디어 단계", ["관심", "검토", "매수대기", "보유"], index=1, key="rh_noapi_stage")
            raw_text = st.text_area("본문 / 발췌 / 메모", height=220, key="rh_noapi_raw")

            if st.button("📝 날짜·종목 초안 추출", type="primary", use_container_width=True, key="rh_noapi_draft_btn"):
                if not raw_text.strip():
                    st.error("정리할 내용을 먼저 입력해주세요.")
                else:
                    st.session_state["rh_noapi_draft"] = build_rule_based_draft(source_type, title, raw_text)
                    st.session_state["rh_noapi_meta"] = {
                        "source_type": source_type,
                        "title": title,
                        "url_or_ref": url_or_ref,
                        "raw_text": raw_text,
                        "stage": stage,
                    }

        with col_right:
            st.markdown("#### 아이디어 · 일정 · 모니터링 정리 및 저장")
            draft = st.session_state.get("rh_noapi_draft")
            meta = st.session_state.get("rh_noapi_meta")

            if not draft or not meta:
                st.info("좌측에서 내용을 입력하고 **[날짜·종목 초안 추출]**을 누르면 입력 초안이 생성됩니다.")
            else:
                summary_val = st.text_area("핵심 요약", value=draft["summary_3lines"], height=80, key="rh_noapi_ed_sum")
                c1, c2, c3 = st.columns(3)
                sector_val = c1.text_input("산업/섹터", value=draft["sector"], key="rh_noapi_ed_sec")
                comp_val = c2.text_input("기업명", value=draft["company_name"], key="rh_noapi_ed_comp")
                ticker_val = c3.text_input("종목코드", value=draft["ticker"], key="rh_noapi_ed_tick")

                thesis_val = st.text_area("핵심 투자 아이디어", value=draft["thesis"], height=70, key="rh_noapi_ed_thesis")

                c4, c5, c6 = st.columns(3)
                conv_val = c4.slider("확신도(1~5)", 1, 5, int(draft["conviction"]), key="rh_noapi_ed_conv")
                imp_val = c5.slider("임팩트(1~5)", 1, 5, int(draft["impact"]), key="rh_noapi_ed_imp")
                stage_val = c6.selectbox(
                    "단계",
                    ["관심", "검토", "매수대기", "보유"],
                    index=["관심", "검토", "매수대기", "보유"].index(meta["stage"]),
                    key="rh_noapi_ed_stage",
                )

                st.markdown("**연결 스케줄(선택 — 비워두면 미등록)**")
                s1, s2 = st.columns([1.0, 2.0])
                ev_date_val = s1.text_input("일정일(YYYY-MM-DD)", value=draft["event_date"], key="rh_noapi_ev_date")
                ev_title_val = s2.text_input("이벤트명", value=draft["event_title"], key="rh_noapi_ev_title")
                ev_note_val = st.text_input("일정 메모", value="", key="rh_noapi_ev_note")

                st.markdown("**집중 모니터링 포인트(선택 — 비워두면 미등록)**")
                m1, m2, m3 = st.columns([1.2, 2.2, 1.0])
                mon_cat_val = m1.selectbox(
                    "모니터링 구분",
                    ["수출입/관세청", "수주잔고/공시", "원자재·가격", "뉴스·키워드", "실적·가이던스"],
                    index=3,
                    key="rh_noapi_mon_cat",
                )
                mon_target_val = m2.text_input("확인할 지표/트리거", value=draft["monitor_target"], key="rh_noapi_mon_target")
                mon_cycle_val = m3.selectbox("점검 주기", ["일간", "주간", "이벤트전후"], index=1, key="rh_noapi_mon_cycle")

                if st.button("💾 DB에 저장", type="primary", use_container_width=True, key="rh_noapi_save_btn"):
                    save_research_bundle(
                        source_type=meta["source_type"],
                        title=meta["title"],
                        url_or_ref=meta["url_or_ref"],
                        raw_text=meta["raw_text"],
                        summary_3lines=summary_val,
                        sector=sector_val,
                        company_name=comp_val,
                        ticker=ticker_val,
                        thesis=thesis_val,
                        conviction=conv_val,
                        impact=imp_val,
                        stage=stage_val,
                        event_date=ev_date_val,
                        event_title=ev_title_val,
                        event_note=ev_note_val,
                        monitor_category=mon_cat_val,
                        monitor_target=mon_target_val,
                        monitor_cycle=mon_cycle_val,
                    )
                    st.session_state.pop("rh_noapi_draft", None)
                    st.session_state.pop("rh_noapi_meta", None)
                    st.success("저장 완료되었습니다.")
                    st.rerun()

    with tab_priority:
        st.markdown("#### 스케줄 임박도 + 아이디어 강도 기반 우선순위")
        prio_rows = get_prioritized_rows()
        if prio_rows:
            st.dataframe(prio_rows, use_container_width=True, hide_index=True)
        else:
            st.caption("등록된 일정이 아직 없습니다.")

        st.divider()
        st.markdown("#### 누적된 산업·기업 아이디어")
        ideas = get_ideas_list()
        if ideas:
            for item in ideas:
                score = int(item["conviction"] or 3) + int(item["impact"] or 3)
                header = f"[{item['stage']}] {item['company_name']} ({item['sector']}) — 기본강도 {score}/10"
                with st.expander(header, expanded=False):
                    st.write(f"**종목코드:** {item['ticker'] or '-'} | **최종업데이트:** {item['updated_at']}")
                    st.write(f"**투자 아이디어:** {item['thesis']}")
        else:
            st.caption("저장된 아이디어가 아직 없습니다.")

    with tab_monitor:
        st.markdown("#### 집중 모니터링 체크리스트")
        monitors = get_monitors_list()
        if not monitors:
            st.caption("등록된 모니터링 항목이 아직 없습니다.")
        else:
            for m in monitors:
                col_m1, col_m2, col_m3 = st.columns([2.4, 1.3, 1.0])
                with col_m1:
                    st.markdown(f"**{m['company_name']}** · `{m['category']}` ({m['cycle']})")
                    st.write(m["target_point"])
                with col_m2:
                    new_note = st.text_input(
                        "확인 메모",
                        value=m["status_note"] or "",
                        key=f"rh_noapi_mon_note_{m['id']}",
                        label_visibility="collapsed",
                        placeholder="최근 확인 수치/내용 메모",
                    )
                with col_m3:
                    st.caption(f"최근점검: {m['last_checked'] or '미점검'}")
                    if st.button("점검완료 반영", key=f"rh_noapi_mon_btn_{m['id']}", use_container_width=True):
                        update_monitor_check(m["id"], date.today().isoformat(), new_note)
                        st.rerun()