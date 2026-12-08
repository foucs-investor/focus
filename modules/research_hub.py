# modules/research_hub.py
from __future__ import annotations

from datetime import date, datetime
import json
from pathlib import Path
import re
import sqlite3
import streamlit as st

MENU_NAME = "리서치·우선순위 허브"

BASE_DIR = Path(__file__).resolve().parent.parent
DB_PATH = BASE_DIR / "data" / "research_hub.db"

DEFAULT_STOCK_JSON_CANDIDATES = [
    BASE_DIR / "stocks.json",
    BASE_DIR / "data" / "stocks.json",
]

COMMON_STOP_TOKENS = {
    "전자", "바이오", "홀딩스", "테크", "테크놀로지", "시스템", "시스템즈",
    "머티리얼즈", "솔루션", "솔루션즈", "에너지", "파워", "인더스트리",
    "로보틱스", "반도체", "부품", "장비", "통신", "건설", "화학", "제약",
}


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

            CREATE TABLE IF NOT EXISTS stock_master (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                company_name TEXT NOT NULL,
                ticker TEXT DEFAULT '',
                sector TEXT DEFAULT '',
                source_tag TEXT DEFAULT 'custom',
                UNIQUE(company_name, ticker)
            );
            """
        )


def _normalize_stock_entries(raw_obj: object, source_tag: str) -> list[dict]:
    """다양한 형태의 stocks.json 구조(list[dict], dict[str, dict/str])를 정규화합니다."""
    entries: list[dict] = []

    def _add(name: object, ticker: object = "", sector: object = "") -> None:
        n_str = str(name or "").strip()
        t_str = str(ticker or "").strip()
        s_str = str(sector or "").strip()
        if n_str:
            entries.append(
                {
                    "company_name": n_str,
                    "ticker": t_str,
                    "sector": s_str,
                    "source_tag": source_tag,
                }
            )

    if isinstance(raw_obj, list):
        for item in raw_obj:
            if isinstance(item, dict):
                name = (
                    item.get("company_name")
                    or item.get("name")
                    or item.get("종목명")
                    or item.get("기업명")
                    or ""
                )
                ticker = (
                    item.get("ticker")
                    or item.get("code")
                    or item.get("종목코드")
                    or item.get("symbol")
                    or ""
                )
                sector = (
                    item.get("sector")
                    or item.get("wics")
                    or item.get("업종")
                    or item.get("섹터")
                    or ""
                )
                _add(name, ticker, sector)
            elif isinstance(item, str):
                _add(item, "", "")
    elif isinstance(raw_obj, dict):
        for k, v in raw_obj.items():
            k_str = str(k).strip()
            if isinstance(v, dict):
                name = v.get("company_name") or v.get("name") or v.get("종목명") or k_str
                ticker = (
                    v.get("ticker")
                    or v.get("code")
                    or v.get("종목코드")
                    or (k_str if re.fullmatch(r"[0-9A-Za-z.]{4,10}", k_str) else "")
                )
                sector = v.get("sector") or v.get("wics") or v.get("업종") or v.get("섹터") or ""
                _add(name, ticker, sector)
            elif isinstance(v, str):
                if re.fullmatch(r"[0-9A-Za-z.]{4,10}", v.strip()):
                    _add(k_str, v.strip(), "")
                else:
                    _add(v.strip(), k_str, "")

    return entries


def load_stocks_json_into_db(custom_path: str = "") -> tuple[int, str]:
    """stocks.json 파일을 읽어 stock_master 테이블에 병합합니다."""
    candidates: list[Path] = []
    if custom_path.strip():
        p = Path(custom_path.strip())
        candidates.append(p if p.is_absolute() else BASE_DIR / p)
    candidates.extend(DEFAULT_STOCK_JSON_CANDIDATES)

    target_path: Path | None = None
    for p in candidates:
        if p.exists() and p.is_file():
            target_path = p
            break

    if target_path is None:
        return 0, "stocks.json 파일을 찾지 못했습니다. (루트 또는 data/stocks.json 또는 경로 직접 입력)"

    try:
        raw_data = json.loads(target_path.read_text(encoding="utf-8"))
    except Exception as e:
        return 0, f"JSON 파싱 실패 ({target_path.name}): {e}"

    entries = _normalize_stock_entries(raw_data, source_tag=target_path.name)
    if not entries:
        return 0, f"{target_path.name}에서 유효한 종목 항목을 찾지 못했습니다."

    inserted = 0
    with _get_conn() as conn:
        for ent in entries:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO stock_master (company_name, ticker, sector, source_tag)
                VALUES (?, ?, ?, ?)
                """,
                (ent["company_name"], ent["ticker"], ent["sector"], ent["source_tag"]),
            )
            if cur.rowcount > 0:
                inserted += 1
            elif ent["ticker"] or ent["sector"]:
                conn.execute(
                    """
                    UPDATE stock_master
                    SET ticker = CASE WHEN ticker = '' AND ? != '' THEN ? ELSE ticker END,
                        sector = CASE WHEN sector = '' AND ? != '' THEN ? ELSE sector END
                    WHERE company_name = ?
                    """,
                    (ent["ticker"], ent["ticker"], ent["sector"], ent["sector"], ent["company_name"]),
                )

    return inserted, f"{target_path.name} 에서 {len(entries)}건 확인 / 신규 {inserted}건 반영 완료"


def add_or_update_stock_master(company_name: str, ticker: str = "", sector: str = "") -> None:
    c_name = company_name.strip()
    t_code = ticker.strip()
    s_name = sector.strip()
    if not c_name:
        return
    with _get_conn() as conn:
        existing = conn.execute(
            "SELECT id, ticker, sector FROM stock_master WHERE company_name = ?",
            (c_name,),
        ).fetchone()
        if existing:
            conn.execute(
                """
                UPDATE stock_master
                SET ticker = CASE WHEN ? != '' THEN ? ELSE ticker END,
                    sector = CASE WHEN ? != '' THEN ? ELSE sector END
                WHERE id = ?
                """,
                (t_code, t_code, s_name, s_name, existing["id"]),
            )
        else:
            conn.execute(
                """
                INSERT INTO stock_master (company_name, ticker, sector, source_tag)
                VALUES (?, ?, ?, 'manual')
                """,
                (c_name, t_code, s_name),
            )


def get_stock_master_list() -> list[dict]:
    with _get_conn() as conn:
        rows = conn.execute(
            "SELECT id, company_name, ticker, sector, source_tag FROM stock_master ORDER BY company_name ASC"
        ).fetchall()
    return [dict(r) for r in rows]


def _get_combined_stock_pool() -> list[dict]:
    """stock_master와 기존 ideas 테이블의 종목을 합쳐 중복 제거된 매칭 풀을 반환합니다."""
    pool_map: dict[str, dict] = {}
    with _get_conn() as conn:
        m_rows = conn.execute(
            "SELECT company_name, ticker, sector FROM stock_master WHERE company_name != ''"
        ).fetchall()
        i_rows = conn.execute(
            "SELECT company_name, ticker, sector FROM ideas WHERE company_name != '' AND company_name != '미지정'"
        ).fetchall()

    for r in list(m_rows) + list(i_rows):
        c_name = (r["company_name"] or "").strip()
        if not c_name:
            continue
        key = c_name.lower()
        if key not in pool_map:
            pool_map[key] = {
                "company_name": c_name,
                "ticker": (r["ticker"] or "").strip(),
                "sector": (r["sector"] or "").strip(),
            }
        else:
            if not pool_map[key]["ticker"] and (r["ticker"] or "").strip():
                pool_map[key]["ticker"] = (r["ticker"] or "").strip()
            if not pool_map[key]["sector"] and (r["sector"] or "").strip():
                pool_map[key]["sector"] = (r["sector"] or "").strip()

    return sorted(pool_map.values(), key=lambda x: len(x["company_name"]), reverse=True)


def match_stocks_in_text(text: str) -> list[dict]:
    """API 없이 본문/제목에서 종목명 또는 종목코드를 자동 탐지합니다."""
    if not text.strip():
        return []

    matches: list[dict] = []
    seen_names: set[str] = set()
    pool = _get_combined_stock_pool()

    for item in pool:
        c_name = item["company_name"]
        t_code = item["ticker"]
        s_name = item["sector"]

        if len(c_name) <= 1 or c_name in COMMON_STOP_TOKENS:
            continue

        name_hit = c_name in text
        ticker_hit = bool(
            t_code and re.search(rf"(?<![0-9A-Za-z]){re.escape(t_code)}(?![0-9A-Za-z])", text)
        )

        if (name_hit or ticker_hit) and c_name not in seen_names:
            seen_names.add(c_name)
            matches.append(
                {
                    "company_name": c_name,
                    "ticker": t_code,
                    "sector": s_name,
                    "matched_by": (
                        "기업명+티커" if (name_hit and ticker_hit) else ("기업명" if name_hit else "티커")
                    ),
                }
            )

    code_candidates = re.findall(r"(?<!\d)(\d{6})(?!\d)", text)
    for code in code_candidates:
        has_context = bool(
            re.search(rf"[\(\[\s]{re.escape(code)}[\)\]]|\b{re.escape(code)}\.(?:KS|KQ)\b", text)
        )
        if has_context:
            already_covered = any(m["ticker"] == code for m in matches)
            if not already_covered:
                label = f"미등록종목({code})"
                if label not in seen_names:
                    seen_names.add(label)
                    matches.append(
                        {
                            "company_name": label,
                            "ticker": code,
                            "sector": "",
                            "matched_by": "코드패턴",
                        }
                    )

    return matches


def build_rule_based_draft(source_type: str, title: str, raw_text: str) -> dict:
    """API 없이 본문에서 종목명/티커/날짜를 자동 탐지해 검수용 초안을 생성합니다."""
    combined_search_text = f"{title}\n{raw_text}"
    cleaned = re.sub(r"\s+", " ", raw_text).strip()
    sentences = [s.strip() for s in re.split(r"(?<=[.!?다요])\s+", cleaned) if s.strip()]
    summary_seed = "\n".join(sentences[:3]) if sentences else cleaned[:300]

    matched_stocks = match_stocks_in_text(combined_search_text)
    primary = matched_stocks[0] if matched_stocks else {"company_name": "", "ticker": "", "sector": ""}

    matched_sector = primary.get("sector") or ""
    if not matched_sector:
        with _get_conn() as conn:
            sec_rows = conn.execute("SELECT DISTINCT sector FROM ideas WHERE sector != ''").fetchall()
        for r in sec_rows:
            s_val = r["sector"]
            if s_val and s_val in combined_search_text:
                matched_sector = s_val
                break

    found_dates: list[str] = []
    for m in re.findall(r"\b(20\d{2}-\d{2}-\d{2})\b", combined_search_text):
        if m not in found_dates:
            found_dates.append(m)

    for m_month, m_day in re.findall(r"(\d{1,2})\s*월\s*(\d{1,2})\s*일", combined_search_text):
        yr = date.today().year
        cand = f"{yr:04d}-{int(m_month):02d}-{int(m_day):02d}"
        if cand not in found_dates:
            found_dates.append(cand)

    default_event_date = found_dates[0] if found_dates else ""
    default_event_title = title.strip() if title.strip() else f"{source_type} 관련 일정 점검"
    comp_label = primary.get("company_name") or "대상 기업/산업"

    return {
        "summary_3lines": summary_seed,
        "sector": matched_sector,
        "company_name": primary.get("company_name") or "",
        "ticker": primary.get("ticker") or "",
        "matched_stocks": matched_stocks,
        "thesis": sentences[0] if sentences else "",
        "conviction": 3,
        "impact": 3,
        "event_date": default_event_date,
        "event_title": default_event_title if default_event_date else "",
        "monitor_category": "뉴스·키워드",
        "monitor_target": f"{comp_label} 후속 공시·수주·실적 변화 점검",
        "monitor_cycle": "주간",
    }


def _resolve_or_create_idea_id(
    conn: sqlite3.Connection,
    company_name: str,
    sector: str = "기타",
    ticker: str = "",
    thesis: str = "",
    conviction: int = 3,
    impact: int = 3,
    stage: str = "검토",
) -> int:
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    c_clean = (company_name or "미지정").strip()
    s_clean = (sector or "기타").strip()
    t_clean = (ticker or "").strip()
    th_clean = (thesis or f"{c_clean} 관련 추적 아이디어").strip()

    existing = conn.execute(
        "SELECT id, thesis, sector FROM ideas WHERE company_name = ?",
        (c_clean,),
    ).fetchone()

    if existing:
        idea_id = existing["id"]
        merged_thesis = existing["thesis"]
        if thesis and thesis.strip() and thesis.strip() not in merged_thesis:
            merged_thesis = f"{merged_thesis} / {thesis.strip()}"
        conn.execute(
            """
            UPDATE ideas
            SET updated_at = ?,
                sector = CASE WHEN ? != '' AND ? != '기타' THEN ? ELSE sector END,
                ticker = COALESCE(NULLIF(?, ''), ticker),
                thesis = ?,
                conviction = ?,
                impact = ?,
                stage = ?
            WHERE id = ?
            """,
            (now_str, s_clean, s_clean, s_clean, t_clean, merged_thesis, conviction, impact, stage, idea_id),
        )
        return int(idea_id)

    cur = conn.execute(
        """
        INSERT INTO ideas (updated_at, sector, company_name, ticker, thesis, conviction, impact, stage)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (now_str, s_clean, c_clean, t_clean, th_clean, conviction, impact, stage),
    )
    return int(cur.lastrowid)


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
    c_clean = (company_name or "미지정").strip()
    s_clean = (sector or "기타").strip()
    t_clean = (ticker or "").strip()

    with _get_conn() as conn:
        conn.execute(
            """
            INSERT INTO sources (created_at, source_type, title, url_or_ref, raw_text, summary_3lines)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (now_str, source_type, title.strip(), url_or_ref.strip(), raw_text.strip(), (summary_3lines or "").strip()),
        )

        idea_id = _resolve_or_create_idea_id(
            conn=conn,
            company_name=c_clean,
            sector=s_clean,
            ticker=t_clean,
            thesis=thesis or summary_3lines,
            conviction=conviction,
            impact=impact,
            stage=stage,
        )

        if c_clean != "미지정":
            conn.execute(
                """
                INSERT OR IGNORE INTO stock_master (company_name, ticker, sector, source_tag)
                VALUES (?, ?, ?, 'idea')
                """,
                (c_clean, t_clean, s_clean),
            )

        if (event_title or "").strip():
            conn.execute(
                """
                INSERT INTO schedules (idea_id, company_name, event_date, event_title, note)
                VALUES (?, ?, ?, ?, ?)
                """,
                (idea_id, c_clean, (event_date or "미정").strip(), event_title.strip(), (event_note or "").strip()),
            )

        if (monitor_target or "").strip():
            conn.execute(
                """
                INSERT INTO monitors (idea_id, company_name, category, target_point, cycle)
                VALUES (?, ?, ?, ?, ?)
                """,
                (idea_id, c_clean, monitor_category, monitor_target.strip(), monitor_cycle),
            )


def add_schedule_direct(company_name: str, event_date: str, event_title: str, note: str = "") -> None:
    c_clean = (company_name or "미지정").strip()
    title_clean = event_title.strip()
    if not title_clean:
        return
    with _get_conn() as conn:
        idea_id = _resolve_or_create_idea_id(conn=conn, company_name=c_clean)
        conn.execute(
            """
            INSERT INTO schedules (idea_id, company_name, event_date, event_title, note)
            VALUES (?, ?, ?, ?, ?)
            """,
            (idea_id, c_clean, (event_date or "미정").strip(), title_clean, (note or "").strip()),
        )


def delete_schedule(schedule_id: int) -> None:
    with _get_conn() as conn:
        conn.execute("DELETE FROM schedules WHERE id = ?", (schedule_id,))


def add_monitor_direct(
    company_name: str,
    category: str,
    target_point: str,
    cycle: str = "주간",
    status_note: str = "",
) -> None:
    c_clean = (company_name or "미지정").strip()
    target_clean = target_point.strip()
    if not target_clean:
        return
    with _get_conn() as conn:
        idea_id = _resolve_or_create_idea_id(conn=conn, company_name=c_clean)
        conn.execute(
            """
            INSERT INTO monitors (idea_id, company_name, category, target_point, cycle, status_note)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (idea_id, c_clean, category, target_clean, cycle, (status_note or "").strip()),
        )


def delete_monitor(monitor_id: int) -> None:
    with _get_conn() as conn:
        conn.execute("DELETE FROM monitors WHERE id = ?", (monitor_id,))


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
                s.id AS schedule_id,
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
                "ID": r["schedule_id"],
                "우선순위점수": priority_score,
                "D-Day": dday_label,
                "일정일": r["event_date"] or "",
                "섹터": r["sector"] or "",
                "기업명": r["company_name"],
                "종목코드": r["ticker"] or "",
                "단계": r["stage"] or "",
                "이벤트": r["event_title"],
                "메모": r["note"] or "",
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


def _get_known_company_options() -> list[str]:
    names: list[str] = []
    seen: set[str] = set()
    for item in _get_combined_stock_pool():
        n = item["company_name"]
        if n and n != "미지정" and n not in seen:
            seen.add(n)
            names.append(n)
    return sorted(names)


def render() -> None:
    init_db()
    st.markdown("## 🧠 오늘 본 인풋 정리 · 투자 우선순위 · 집중 모니터링")
    st.caption("API 키 없이 동작하는 종목 리스트 자동 매처 + 직접 검수/등록 + 우선순위·모니터링 허브입니다.")

    with st.expander("🗂️ 종목 리스트 매처 설정 (stocks.json 동기화 / 종목 추가)", expanded=False):
        st.caption(
            "프로젝트 루트 또는 data/stocks.json을 읽어 본문/제목에서 기업명과 종목코드를 API 없이 자동 탐지합니다. "
            "기존에 저장된 아이디어 종목도 자동으로 매칭 대상에 포함됩니다."
        )
        c_path, c_sync = st.columns([3.0, 1.2])
        custom_json_path = c_path.text_input(
            "stocks.json 경로(비워두면 자동 탐색)",
            value="",
            placeholder="예: stocks.json 또는 data/stocks.json",
            key="rh_stocks_json_path",
        )
        with c_sync:
            st.write("")
            st.write("")
            if st.button("🔄 stocks.json 불러오기", use_container_width=True, key="rh_sync_stocks_btn"):
                _, msg = load_stocks_json_into_db(custom_json_path)
                st.info(msg)
                st.rerun()

        a1, a2, a3, a4 = st.columns([1.8, 1.2, 1.5, 1.0])
        new_s_comp = a1.text_input("종목명 직접 추가", placeholder="예: 파마리서치", key="rh_add_stock_comp")
        new_s_tick = a2.text_input("종목코드", placeholder="예: 214450", key="rh_add_stock_tick")
        new_s_sec = a3.text_input("섹터/산업", placeholder="예: 에스테틱/바이오", key="rh_add_stock_sec")
        with a4:
            st.write("")
            st.write("")
            if st.button("➕ 종목 등록", use_container_width=True, key="rh_add_stock_btn"):
                if new_s_comp.strip():
                    add_or_update_stock_master(new_s_comp, new_s_tick, new_s_sec)
                    st.success(f"'{new_s_comp.strip()}' 종목 리스트에 반영되었습니다.")
                    st.rerun()
                else:
                    st.warning("종목명을 입력하세요.")

        master_list = get_stock_master_list()
        st.caption(f"현재 등록된 종목 마스터 수: {len(master_list)}개 (아이디어 DB 합산 매칭 활성)")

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

            if st.button("🔎 종목·날짜 자동 매칭 초안 생성", type="primary", use_container_width=True, key="rh_noapi_draft_btn"):
                if not raw_text.strip() and not title.strip():
                    st.error("제목 또는 본문 내용을 먼저 입력해주세요.")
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
                st.info("좌측에서 내용을 입력하고 **[종목·날짜 자동 매칭 초안 생성]**을 누르면 결과가 표시됩니다.")
            else:
                matched_list = draft.get("matched_stocks") or []
                if matched_list:
                    badge_text = ", ".join(
                        f"{m['company_name']}" + (f"({m['ticker']})" if m["ticker"] else "") + f" [{m['matched_by']}]"
                        for m in matched_list
                    )
                    st.success(f"자동 매칭된 종목: {badge_text}")
                else:
                    st.caption("자동 매칭된 등록 종목이 없습니다. 아래 기업명/종목코드를 직접 입력하면 함께 저장됩니다.")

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
        known_companies = _get_known_company_options()

        with st.expander("➕ 빠른 스케줄 직접 추가", expanded=True):
            with st.form("rh_quick_schedule_form", clear_on_submit=True):
                q1, q2, q3 = st.columns([1.3, 1.1, 2.2])
                if known_companies:
                    sel_comp = q1.selectbox("기존 종목 선택", [""] + known_companies, key="qs_sel_comp")
                else:
                    sel_comp = ""
                    q1.caption("등록 종목 없음")
                manual_comp = q1.text_input("또는 기업명 직접 입력", placeholder="예: 심텍", key="qs_man_comp")
                q_date = q2.text_input("일정일(YYYY-MM-DD)", value=date.today().isoformat(), key="qs_date")
                q_title = q3.text_input("이벤트명", placeholder="예: 4Q 잠정실적 발표 / 신제품 양산 개시", key="qs_title")
                q_note = st.text_input("일정 메모(선택)", placeholder="확인할 포인트나 예상 시나리오", key="qs_note")
                submitted_sch = st.form_submit_button("스케줄 추가", type="primary")
                if submitted_sch:
                    final_c = manual_comp.strip() or sel_comp.strip() or "미지정"
                    if not q_title.strip():
                        st.warning("이벤트명을 입력해주세요.")
                    else:
                        add_schedule_direct(final_c, q_date, q_title, q_note)
                        st.success(f"[{final_c}] '{q_title.strip()}' 일정이 추가되었습니다.")
                        st.rerun()

        st.markdown("#### 스케줄 임박도 + 아이디어 강도 기반 우선순위")
        prio_rows = get_prioritized_rows()
        if prio_rows:
            st.dataframe(prio_rows, use_container_width=True, hide_index=True)
            del_ids = [r["ID"] for r in prio_rows]
            d1, d2 = st.columns([2.0, 1.0])
            del_sch_id = d1.selectbox("삭제할 스케줄 ID 선택", del_ids, key="rh_del_sch_id")
            with d2:
                st.write("")
                if st.button("🗑️ 선택 스케줄 삭제", use_container_width=True, key="rh_del_sch_btn"):
                    delete_schedule(int(del_sch_id))
                    st.rerun()
        else:
            st.caption("등록된 일정이 아직 없습니다. 위 빠른 추가 폼이나 첫 번째 탭에서 일정을 등록해보세요.")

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
        known_companies = _get_known_company_options()

        with st.expander("➕ 빠른 집중 모니터링 항목 직접 추가", expanded=True):
            with st.form("rh_quick_monitor_form", clear_on_submit=True):
                m_top1, m_top2, m_top3 = st.columns([1.3, 1.2, 1.1])
                if known_companies:
                    m_sel_comp = m_top1.selectbox("기존 종목 선택", [""] + known_companies, key="qm_sel_comp")
                else:
                    m_sel_comp = ""
                    m_top1.caption("등록 종목 없음")
                m_man_comp = m_top1.text_input("또는 기업명 직접 입력", placeholder="예: 와이씨", key="qm_man_comp")
                m_cat = m_top2.selectbox(
                    "모니터링 구분",
                    ["수출입/관세청", "수주잔고/공시", "원자재·가격", "뉴스·키워드", "실적·가이던스"],
                    key="qm_cat",
                )
                m_cycle = m_top3.selectbox("점검 주기", ["일간", "주간", "이벤트전후"], index=1, key="qm_cycle")

                m_mid1, m_mid2 = st.columns([2.2, 1.4])
                m_target = m_mid1.text_input(
                    "집중 모니터링 대상(지표·수치·트리거)",
                    placeholder="예: 월별 수출금액 YoY 추이 / 고객사 퀄테스트 승인 공시",
                    key="qm_target",
                )
                m_init_note = m_mid2.text_input("초기 메모(선택)", placeholder="기준치나 체크 포인트", key="qm_init_note")

                submitted_mon = st.form_submit_button("모니터링 항목 추가", type="primary")
                if submitted_mon:
                    final_mc = m_man_comp.strip() or m_sel_comp.strip() or "미지정"
                    if not m_target.strip():
                        st.warning("모니터링 대상을 입력해주세요.")
                    else:
                        add_monitor_direct(final_mc, m_cat, m_target, m_cycle, m_init_note)
                        st.success(f"[{final_mc}] 모니터링 항목이 추가되었습니다.")
                        st.rerun()

        st.markdown("#### 집중 모니터링 체크리스트")
        monitors = get_monitors_list()
        if not monitors:
            st.caption("등록된 모니터링 항목이 아직 없습니다.")
        else:
            for m in monitors:
                col_m1, col_m2, col_m3, col_m4 = st.columns([2.2, 1.3, 0.9, 0.6])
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
                    st.caption(f"점검: {m['last_checked'] or '미점검'}")
                    if st.button("완료반영", key=f"rh_noapi_mon_btn_{m['id']}", use_container_width=True):
                        update_monitor_check(m["id"], date.today().isoformat(), new_note)
                        st.rerun()
                with col_m4:
                    st.write("")
                    if st.button("삭제", key=f"rh_noapi_mon_del_{m['id']}", use_container_width=True):
                        delete_monitor(m["id"])
                        st.rerun()
