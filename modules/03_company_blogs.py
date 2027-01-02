from datetime import datetime
from io import BytesIO
import json
from pathlib import Path
import urllib.parse
from zoneinfo import ZoneInfo

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill
import pandas as pd
import streamlit as st

from firebase_store import is_firebase_configured, load_from_firebase, save_to_firebase

# 사이드바 라디오 버튼에 표시될 메뉴명
MENU_NAME = "즐겨찾기(블로그/사이트 등)"

# Firebase Realtime Database 노드 경로 (navigator_tags와 분리)
FIREBASE_NODE_PATH = "company_blogs"

# 데이터 저장 경로 (로컬 캐시/백업용 - 컨테이너 재시작 시 휘발될 수 있음)
DATA_DIR = Path(__file__).resolve().parent.parent / "data"
DATA_FILE = DATA_DIR / "company_blogs.json"
KST = ZoneInfo("Asia/Seoul")

EXCEL_COLUMNS = ["기업명", "제목", "블로그 URL", "메모", "등록일시"]


def _load_local_blogs() -> list[dict]:
    """로컬 JSON 파일에서 목록을 불러옵니다."""
    if not DATA_FILE.exists():
        return []
    try:
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, list) else []
    except Exception as e:
        st.warning(f"로컬 백업 파일을 읽는 중 문제가 발생했습니다: {e}")
        return []


def _save_local_blogs(blogs: list[dict]) -> None:
    """로컬 JSON 파일에 백업 저장합니다."""
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        with open(DATA_FILE, "w", encoding="utf-8") as f:
            json.dump(blogs, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def _parse_blogs_payload(raw_data: object) -> list[dict]:
    """Firebase 또는 JSON에서 읽어온 데이터를 리스트[dict] 형태로 정규화합니다."""
    if isinstance(raw_data, list):
        return [x for x in raw_data if isinstance(x, dict)]
    if isinstance(raw_data, dict):
        if isinstance(raw_data.get("blogs"), list):
            return [x for x in raw_data["blogs"] if isinstance(x, dict)]
        return [v for v in raw_data.values() if isinstance(v, dict)]
    return []


def _load_blogs(force_refresh: bool = False) -> list[dict]:
    """
    저장된 기업별 관심 블로그 목록을 불러옵니다.
    - Firebase 설정 시 매 초기화 또는 새로고침 시 Firebase Realtime Database에서 우선 로드합니다.
    - Firebase 조회 실패 시 캐시 또는 로컬 백업을 폴백으로 사용합니다.
    """
    firebase_ready = is_firebase_configured()

    if force_refresh or "company_blogs_cache" not in st.session_state:
        if firebase_ready:
            remote_raw = load_from_firebase(FIREBASE_NODE_PATH, default=[])
            if remote_raw is not None:
                fb_blogs = _parse_blogs_payload(remote_raw)
                st.session_state["company_blogs_cache"] = fb_blogs
                st.session_state["company_blogs_source"] = "firebase"
                st.session_state["company_blogs_msg"] = f"Firebase 동기화 활성 ({FIREBASE_NODE_PATH})"
                _save_local_blogs(fb_blogs)
            else:
                local_blogs = _load_local_blogs()
                st.session_state["company_blogs_cache"] = local_blogs
                st.session_state["company_blogs_source"] = "local_fallback"
                st.session_state["company_blogs_msg"] = "Firebase 조회 실패 — 로컬 백업 캐시 사용 중"
        else:
            local_blogs = _load_local_blogs()
            st.session_state["company_blogs_cache"] = local_blogs
            st.session_state["company_blogs_source"] = "local_only"
            st.session_state["company_blogs_msg"] = "Firebase 미설정 — 로컬 저장소 사용 중"

    return list(st.session_state.get("company_blogs_cache") or [])


def _save_blogs(blogs: list[dict]) -> None:
    """목록을 세션·로컬 백업 및 Firebase Realtime Database에 저장합니다."""
    st.session_state["company_blogs_cache"] = blogs
    _save_local_blogs(blogs)

    if not is_firebase_configured():
        st.session_state["company_blogs_source"] = "local_only"
        st.session_state["company_blogs_msg"] = "FIREBASE_DB_URL 미설정 (로컬만 저장됨)"
        st.warning(
            "FIREBASE_DB_URL이 설정되지 않아 로컬에만 저장되었습니다. 앱 재실행 시 초기화될 수 있습니다."
        )
        return

    ok, msg = save_to_firebase(FIREBASE_NODE_PATH, blogs)
    if ok:
        st.session_state["company_blogs_source"] = "firebase"
        st.session_state["company_blogs_msg"] = msg
    else:
        st.session_state["company_blogs_source"] = "local_fallback"
        st.session_state["company_blogs_msg"] = f"로컬 저장 완료 / {msg}"
        st.warning(
            f"{msg} — 현재 세션/로컬에는 반영되었으나 Firebase 연결 상태를 확인해 주세요."
        )


def _normalize_url(raw_url: str) -> str:
    """URL 앞뒤 공백을 제거하고 스킴(http/https)이 없으면 https://를 붙입니다."""
    url = str(raw_url or "").strip()
    if not url or url.lower() in {"nan", "none"}:
        return ""
    if not url.startswith(("http://", "https://")):
        url = f"https://{url}"
    return url


def _extract_blog_root_key(raw_url: str) -> str:
    """블로그 글 주소에서 블로그 홈 기준 중복 체크 주소를 추출합니다."""
    u = _normalize_url(raw_url)
    if not u:
        return ""
    parsed = urllib.parse.urlparse(u)
    scheme = (parsed.scheme or "https").lower()
    host = parsed.netloc.lower()
    path_parts = [p for p in parsed.path.split("/") if p]

    if "blog.naver.com" in host and path_parts:
        return f"{scheme}://{host}/{path_parts[0].lower()}/"
    if "tistory.com" in host:
        return f"{scheme}://{host}/"
    if host and path_parts:
        return f"{scheme}://{host}/{path_parts[0].lower()}/"
    if host:
        return f"{scheme}://{host}/"
    return u.lower()


def _build_excel_filename(today_str: str) -> str:
    return f"기업별_읽어야할_블로그_{today_str}.xlsx"


def _build_blogs_excel_bytes(blogs: list[dict]) -> bytes:
    """블로그 목록을 스타일이 적용된 .xlsx 바이트로 생성합니다."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "읽어야할_블로그"

    header_fill = PatternFill(
        start_color="1E3A8A", end_color="1E3A8A", fill_type="solid"
    )
    header_font = Font(name="맑은 고딕", size=10.5, bold=True, color="FFFFFF")
    body_font = Font(name="맑은 고딕", size=10, color="111827")
    link_font = Font(
        name="맑은 고딕", size=10, underline="single", color="0369A1"
    )

    ws.append(EXCEL_COLUMNS)
    for c_idx in range(1, len(EXCEL_COLUMNS) + 1):
        cell = ws.cell(row=1, column=c_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")

    for r_idx, item in enumerate(blogs, start=2):
        company = str(item.get("company") or "").strip()
        title = str(item.get("title") or company).strip()
        url = _normalize_url(str(item.get("url") or ""))
        memo = str(item.get("memo") or "").strip()
        created_at = str(item.get("created_at") or "").strip()

        ws.cell(row=r_idx, column=1, value=company).font = body_font
        ws.cell(row=r_idx, column=2, value=title).font = body_font

        url_cell = ws.cell(row=r_idx, column=3, value=url)
        if url:
            url_cell.hyperlink = url
            url_cell.font = link_font
        else:
            url_cell.font = body_font

        ws.cell(row=r_idx, column=4, value=memo).font = body_font
        ws.cell(row=r_idx, column=5, value=created_at).font = body_font

        for c_idx in range(1, len(EXCEL_COLUMNS) + 1):
            ws.cell(row=r_idx, column=c_idx).alignment = Alignment(
                horizontal="center" if c_idx == 5 else "left",
                vertical="center",
            )

    col_widths = {"A": 22, "B": 34, "C": 46, "D": 28, "E": 18}
    for col_letter, width in col_widths.items():
        ws.column_dimensions[col_letter].width = width

    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf.getvalue()


def _clean_cell_str(val: object) -> str:
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return ""
    s = str(val).strip()
    return "" if s.lower() in {"nan", "none"} else s


def _parse_uploaded_blogs_excel(
    raw_bytes: bytes, filename: str
) -> tuple[list[dict], list[str]]:
    """업로드된 엑셀 파일에서 블로그 항목 리스트와 경고/스킵 사유를 추출합니다."""
    low_name = (filename or "").lower()
    if low_name.endswith(".csv"):
        df = None
        for enc in ("utf-8-sig", "cp949", "euc-kr", "utf-8"):
            try:
                df = pd.read_csv(BytesIO(raw_bytes), encoding=enc, dtype=str)
                break
            except Exception:
                continue
        if df is None:
            raise ValueError("CSV 파일을 읽을 수 없습니다.")
    else:
        df = pd.read_excel(BytesIO(raw_bytes), dtype=str)

    if df is None or df.empty:
        return [], ["엑셀 파일에 데이터가 없습니다."]

    col_map = {str(c).strip().lower(): c for c in df.columns}

    def _pick_col(
        candidates: list[str], fallback_idx: int | None = None
    ) -> object:
        for cand in candidates:
            if cand.lower() in col_map:
                return col_map[cand.lower()]
        if fallback_idx is not None and df.shape[1] > fallback_idx:
            return df.columns[fallback_idx]
        return None

    company_col = _pick_col(["기업명", "company", "종목명", "종목"], 0)
    title_col = _pick_col(["제목", "title", "글 제목", "요약"], 1)
    url_col = _pick_col(["블로그 url", "url", "링크", "블로그"], 2)
    memo_col = _pick_col(["메모", "memo", "태그"], 3)
    created_col = _pick_col(["등록일시", "created_at", "등록일"], 4)

    if company_col is None or url_col is None:
        raise ValueError("엑셀에 '기업명' 및 '블로그 URL' 열이 필요합니다.")

    now_dt = datetime.now(KST)
    parsed_items: list[dict] = []
    warnings: list[str] = []

    for idx, row in df.iterrows():
        company = (
            _clean_cell_str(row.get(company_col))
            if company_col is not None
            else ""
        )
        raw_url = (
            _clean_cell_str(row.get(url_col)) if url_col is not None else ""
        )
        norm_url = _normalize_url(raw_url)

        if not company and not norm_url:
            continue
        if not company or not norm_url:
            warnings.append(
                f"{idx + 2}행: 기업명 또는 블로그 URL이 비어 있어 건너뛰었습니다."
            )
            continue

        title = (
            _clean_cell_str(row.get(title_col))
            if title_col is not None
            else ""
        )
        memo = (
            _clean_cell_str(row.get(memo_col)) if memo_col is not None else ""
        )
        created_at = (
            _clean_cell_str(row.get(created_col))
            if created_col is not None
            else ""
        )

        parsed_items.append(
            {
                "id": f"{now_dt.strftime('%Y%m%d%H%M%S%f')}_{idx}",
                "company": company,
                "url": norm_url,
                "title": title or company,
                "memo": memo,
                "created_at": created_at or now_dt.strftime("%Y-%m-%d %H:%M"),
            }
        )

    return parsed_items, warnings


def _render_persistence_status() -> None:
    """재시작 시 초기화 방지를 위한 Firebase 저장소 상태 및 수동 새로고침 버튼을 렌더링합니다."""
    status_msg = st.session_state.get("company_blogs_msg", "확인 중")
    source_key = st.session_state.get("company_blogs_source", "")

    c_stat, c_btn = st.columns([7.5, 2.5])
    with c_stat:
        st.caption(
            f"저장소 상태: **{status_msg}** · Firebase 경로 `{FIREBASE_NODE_PATH}` · 로컬 백업 `{DATA_FILE}`"
        )
    with c_btn:
        if st.button("🔄 Firebase 다시 불러오기", key="reload_from_firebase_blogs_btn", use_container_width=True):
            _load_blogs(force_refresh=True)
            st.rerun()

    if source_key == "local_only":
        st.warning(
            "Streamlit Cloud 재실행·슬립 복귀 시 로컬 파일이 초기화될 수 있습니다. "
            "Secrets에 `FIREBASE_DB_URL`이 설정되어 있는지 확인해 주세요."
        )


def _render_excel_import_section(blogs: list[dict]) -> None:
    """엑셀 파일 업로드 및 기존 목록 병합/교체 UI를 렌더링합니다."""
    with st.expander(
        "📤 엑셀 파일 업로드 가져오기 (.xlsx / .xls)", expanded=False
    ):
        st.caption(
            "다운로드한 엑셀 파일(`기업별_읽어야할_블로그_오늘날짜.xlsx`)을 업로드하면 "
            "목록에 반영하고 Firebase에도 저장합니다."
        )
        import_mode = st.radio(
            "가져오기 방식",
            options=[
                "기존 목록에 추가(중복 URL·기업명 제외)",
                "기존 목록 전체 교체",
            ],
            index=0,
            horizontal=True,
            key="blog_excel_import_mode",
        )
        uploaded_file = st.file_uploader(
            "블로그 엑셀 파일 선택",
            type=["xlsx", "xls", "csv"],
            key="blog_excel_uploader",
        )

        if uploaded_file is not None:
            try:
                imported_rows, row_warnings = _parse_uploaded_blogs_excel(
                    uploaded_file.getvalue(),
                    uploaded_file.name,
                )
            except Exception as exc:
                st.error(f"엑셀 파일 파싱 실패: {exc}")
                return

            for w in row_warnings[:10]:
                st.warning(w)

            st.markdown(f"**읽어온 유효 항목: {len(imported_rows)}건**")
            if imported_rows:
                st.dataframe(
                    pd.DataFrame(imported_rows)[
                        ["company", "title", "url", "memo", "created_at"]
                    ].rename(
                        columns={
                            "company": "기업명",
                            "title": "제목",
                            "url": "블로그 URL",
                            "memo": "메모",
                            "created_at": "등록일시",
                        }
                    ),
                    use_container_width=True,
                    hide_index=True,
                )

            if st.button(
                "엑셀 데이터 적용 및 저장",
                type="primary",
                key="apply_blog_excel_btn",
            ):
                if not imported_rows:
                    st.warning("적용할 유효한 항목이 없습니다.")
                    return

                if import_mode.startswith("기존 목록 전체 교체"):
                    final_blogs = imported_rows
                    added_count = len(imported_rows)
                else:
                    existing_keys = {
                        (
                            str(b.get("company") or "").strip().lower(),
                            _normalize_url(str(b.get("url") or "")).lower(),
                        )
                        for b in blogs
                    }
                    final_blogs = list(blogs)
                    added_count = 0
                    for item in imported_rows:
                        key = (
                            item["company"].strip().lower(),
                            _normalize_url(item["url"]).lower(),
                        )
                        if key not in existing_keys:
                            existing_keys.add(key)
                            final_blogs.append(item)
                            added_count += 1

                _save_blogs(final_blogs)
                st.success(
                    f"엑셀 반영 완료: {added_count}건 추가 (총 {len(final_blogs)}건)"
                )
                st.rerun()


def _render_add_form(blogs: list[dict]) -> None:
    """새 기업 블로그 URL 등록 폼을 렌더링합니다."""
    with st.expander("➕ 새 기업 블로그 URL 등록하기", expanded=True):
        with st.form("add_company_blog_form", clear_on_submit=True):
            col1, col2 = st.columns([1.2, 2.3])
            with col1:
                company_name = st.text_input(
                    "기업명 *",
                    placeholder="예: 삼성전자, SK하이닉스, 한화에어로스페이스",
                )
            with col2:
                blog_url = st.text_input(
                    "블로그 URL *",
                    placeholder="예: https://blog.naver.com/...",
                )

            col3, col4 = st.columns([1.5, 2.0])
            with col3:
                blog_title = st.text_input(
                    "글 제목 / 요약 (선택)",
                    placeholder="예: 실적 분석 및 업황 전망",
                )
            with col4:
                memo = st.text_input(
                    "메모 / 태그 (선택)",
                    placeholder="예: 밸류에이션, 리서치 노트, 투자 포인트",
                )

            submitted = st.form_submit_button("저장하기", type="primary")
            if submitted:
                clean_company = company_name.strip()
                clean_url = _normalize_url(blog_url)

                if not clean_company:
                    st.error("기업명을 입력해 주세요.")
                elif not clean_url:
                    st.error("블로그 URL을 입력해 주세요.")
                else:
                    existing_roots = {
                        _extract_blog_root_key(str(b.get("url") or ""))
                        for b in blogs
                        if str(b.get("url") or "").strip()
                    }
                    new_root = _extract_blog_root_key(clean_url)
                    if new_root and new_root in existing_roots:
                        st.warning(
                            f"이미 등록된 블로그 주소입니다: `{new_root}`"
                        )
                        return

                    now_dt = datetime.now(KST)
                    new_entry = {
                        "id": now_dt.strftime("%Y%m%d%H%M%S%f"),
                        "company": clean_company,
                        "url": clean_url,
                        "title": blog_title.strip() or clean_company,
                        "memo": memo.strip(),
                        "created_at": now_dt.strftime("%Y-%m-%d %H:%M"),
                    }
                    blogs.insert(0, new_entry)
                    _save_blogs(blogs)
                    st.success(
                        f"**'{clean_company}'** 블로그 URL이 저장되었습니다."
                    )
                    st.rerun()


def _render_edit_modal(blogs: list[dict], target_id: str) -> None:
    """선택한 항목의 수정 폼을 렌더링합니다."""
    target = next((b for b in blogs if b["id"] == target_id), None)
    if not target:
        st.session_state.pop("editing_blog_id", None)
        return

    with st.container(border=True):
        st.markdown(f"#### ✏️ 항목 수정 — **{target['company']}**")
        with st.form(f"edit_blog_form_{target_id}"):
            c1, c2 = st.columns([1.2, 2.3])
            with c1:
                new_company = st.text_input("기업명 *", value=target["company"])
            with c2:
                new_url = st.text_input("블로그 URL *", value=target["url"])

            c3, c4 = st.columns([1.5, 2.0])
            with c3:
                new_title = st.text_input(
                    "글 제목 / 요약", value=target.get("title", "")
                )
            with c4:
                new_memo = st.text_input(
                    "메모 / 태그", value=target.get("memo", "")
                )

            save_col, cancel_col = st.columns([1, 1])
            with save_col:
                saved = st.form_submit_button("수정 내용 저장", type="primary")
            with cancel_col:
                cancelled = st.form_submit_button("취소")

            if saved:
                clean_company = new_company.strip()
                clean_url = _normalize_url(new_url)
                if not clean_company or not clean_url:
                    st.error("기업명과 블로그 URL은 비워둘 수 없습니다.")
                else:
                    for item in blogs:
                        if item["id"] == target_id:
                            item["company"] = clean_company
                            item["url"] = clean_url
                            item["title"] = new_title.strip() or clean_company
                            item["memo"] = new_memo.strip()
                            item["updated_at"] = datetime.now(KST).strftime(
                                "%Y-%m-%d %H:%M"
                            )
                            break
                    _save_blogs(blogs)
                    st.session_state.pop("editing_blog_id", None)
                    st.success("수정 내용이 저장되었습니다.")
                    st.rerun()

            if cancelled:
                st.session_state.pop("editing_blog_id", None)
                st.rerun()


def render():
    today_str = datetime.now(KST).strftime("%Y%m%d")
    excel_filename = _build_excel_filename(today_str)

    st.markdown("## 📝 기업별 관심 블로그 관리 및 조회")
    st.caption(
        f"기업명과 관련 블로그 URL을 등록하고, Firebase (`{FIREBASE_NODE_PATH}`) 및 엑셀 파일로 관리합니다."
    )

    blogs = _load_blogs()
    _render_persistence_status()

    # 1. 신규 블로그 등록 & 엑셀 업로드 가져오기
    _render_add_form(blogs)
    _render_excel_import_section(blogs)

    st.divider()

    # 2. 기업명 조회 및 필터링
    st.markdown("### 🔍 기업별 블로그 조회")

    if not blogs:
        st.info(
            "아직 저장된 기업 블로그가 없습니다. 위 입력창이나 엑셀 업로드로 첫 번째 URL을 등록해 보세요."
        )
        return

    if "editing_blog_id" in st.session_state:
        _render_edit_modal(blogs, st.session_state["editing_blog_id"])

    all_companies = sorted({item["company"] for item in blogs})

    search_col1, search_col2 = st.columns([2, 1.5])
    with search_col1:
        search_query = st.text_input(
            "기업명 / 키워드 검색",
            placeholder="조회할 기업명, 제목, 메모를 입력하세요...",
        )
    with search_col2:
        selected_company = st.selectbox(
            "등록된 기업 빠른 선택",
            options=["전체 기업"] + all_companies,
        )

    filtered_blogs = blogs
    if selected_company != "전체 기업":
        filtered_blogs = [
            b for b in filtered_blogs if b["company"] == selected_company
        ]
    if search_query.strip():
        q = search_query.strip().lower()
        filtered_blogs = [
            b
            for b in filtered_blogs
            if q in b["company"].lower()
            or q in b.get("title", "").lower()
            or q in b.get("memo", "").lower()
            or q in b["url"].lower()
        ]

    export_targets = filtered_blogs if filtered_blogs else blogs
    excel_bytes = _build_blogs_excel_bytes(export_targets)

    res_col1, res_col2 = st.columns([6.5, 3.5])
    with res_col1:
        st.markdown(f"**조회 결과: 총 {len(filtered_blogs)}건**")
    with res_col2:
        st.download_button(
            label=f"📥 {excel_filename}",
            data=excel_bytes,
            file_name=excel_filename,
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            use_container_width=True,
            type="primary",
            key="download_company_blogs_excel",
        )

    if not filtered_blogs:
        st.warning("검색 조건에 일치하는 블로그 기록이 없습니다.")
        return

    # 3. 카드/리스트 형태로 조회 및 바로 열기 / 수정 / 삭제
    for item in filtered_blogs:
        with st.container(border=True):
            c1, c2, c3 = st.columns([1.4, 3.4, 1.2])
            with c1:
                st.markdown(f"**🏢 {item['company']}**")
                st.caption(f"등록일: {item.get('created_at', '-')}")
                if item.get("updated_at"):
                    st.caption(f"수정일: {item['updated_at']}")
            with c2:
                st.markdown(f"**{item.get('title') or item['company']}**")
                st.link_button("🔗 블로그 열기", item["url"])
                st.caption(item["url"])
                if item.get("memo"):
                    st.caption(f"메모: {item['memo']}")
            with c3:
                if st.button(
                    "수정", key=f"edit_{item['id']}", use_container_width=True
                ):
                    st.session_state["editing_blog_id"] = item["id"]
                    st.rerun()
                if st.button(
                    "삭제", key=f"del_{item['id']}", use_container_width=True
                ):
                    updated = [b for b in blogs if b["id"] != item["id"]]
                    _save_blogs(updated)
                    if st.session_state.get("editing_blog_id") == item["id"]:
                        st.session_state.pop("editing_blog_id", None)
                    st.rerun()

    # 4. 표 형태로 한눈에 보기 (기업명 오름차순 정렬 + URL 텍스트 유지 및 링크 연결)
    with st.expander("📋 표로 한눈에 보기", expanded=False):
        df_view = (
            pd.DataFrame(filtered_blogs)[
                ["company", "title", "url", "memo", "created_at"]
            ]
            .rename(
                columns={
                    "company": "기업명",
                    "title": "제목",
                    "url": "블로그 URL",
                    "memo": "메모",
                    "created_at": "등록일시",
                }
            )
            .sort_values(by="기업명", ascending=True, kind="mergesort")
            .reset_index(drop=True)
        )
        st.dataframe(
            df_view,
            use_container_width=True,
            hide_index=True,
            column_config={
                "블로그 URL": st.column_config.LinkColumn("블로그 URL")
            },
        )
