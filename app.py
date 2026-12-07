# app.py
import importlib.util
import json
import os
from pathlib import Path
import traceback
import streamlit as st

st.set_page_config(
    page_title="시장 분석 대시보드",
    page_icon="📈",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown(
    """
<style>
    .sidebar-header {
        font-size: 1.15rem;
        font-weight: bold;
        color: #f8fafc;
        margin-top: 6px;
        margin-bottom: 10px;
    }
    .menu-group-header {
        font-size: 1.0rem;
        font-weight: 700;
        color: #38bdf8;
        padding: 8px 4px 4px 4px;
        margin-top: 10px;
        margin-bottom: 6px;
    }
    .future-menu-box {
        border: 2px dashed #4B6B94;
        background-color: #132238;
        border-radius: 10px;
        padding: 14px;
        text-align: center;
        color: #dbeafe;
        font-weight: bold;
        margin-top: 20px;
    }
    /* 사이드바 메뉴 버튼을 첫 번째 이미지처럼 좌측 정렬 및 어두운 카드 스타일로 통일 */
    div[data-testid="stSidebar"] .stButton > button {
        justify-content: flex-start !important;
        text-align: left !important;
        padding: 0.55rem 0.85rem !important;
        min-height: 2.5rem !important;
        line-height: 1.25 !important;
        font-size: 0.92rem !important;
        border-radius: 8px !important;
        background-color: #0b1220 !important;
        color: #e2e8f0 !important;
        border: 1px solid #1e293b !important;
    }
    div[data-testid="stSidebar"] .stButton > button:hover {
        border-color: #38bdf8 !important;
        background-color: #111c33 !important;
    }
    div[data-testid="stSidebar"] .stButton > button[kind="primary"] {
        background-color: #172554 !important;
        border: 1px solid #3b82f6 !important;
        color: #f8fafc !important;
        font-weight: 600 !important;
    }
</style>
""",
    unsafe_allow_html=True,
)

GROUP_NAMES = ["매일", "매주", "수시로"]

DEFAULT_GROUP_MENUS: dict[str, list[str]] = {
    "매일": [
        "오늘 시장",
        "주가 상대 비교",
        "📈 전종목 사이클 분석 (PDF 출력)",
        "자료찾기_FROM_NAVER",
    ],
    "매주": [
        "가격분석",
        "기업별 이격도",
        "cup_with_handle",
        "📈 전종목 PSR 분석",
        "기업별 관심 블로그",
        "아마존 트레킹",
        "와인스타인 4단계 분석",
        "섹터별 주식단계",
    ],
    "수시로": [
        "FTD 체크",
        "기업별 RS",
        "기업별 특징",
        "주요 일정",
        "10분 저녁 루틴",
        "투자자별 (순)매수상위",
        "엑셀->stocks.json변환",
    ],
}

LAYOUT_CONFIG_PATH = Path(__file__).resolve().parent / "menu_layout_config.json"


def load_modules(modules_dir: str = "modules") -> tuple[dict, list[dict]]:
    """modules 폴더 내 모든 .py 파일을 자동 감지하여 메뉴 모듈로 로드합니다."""
    loaded_modules = {}
    load_errors = []

    if not os.path.exists(modules_dir):
        os.makedirs(modules_dir)
        return loaded_modules, load_errors

    file_list = sorted(
        [f for f in os.listdir(modules_dir) if f.endswith(".py") and not f.startswith("__")]
    )

    for file_name in file_list:
        module_name = file_name[:-3]
        file_path = os.path.join(modules_dir, file_name)
        try:
            spec = importlib.util.spec_from_file_location(module_name, file_path)
            if spec is None or spec.loader is None:
                raise ImportError(f"모듈 spec을 생성할 수 없습니다: {file_path}")

            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)

            if hasattr(module, "MENU_NAME") and hasattr(module, "render"):
                loaded_modules[module.MENU_NAME] = module
        except Exception as e:
            err_detail = traceback.format_exc()
            load_errors.append(
                {
                    "file_name": file_name,
                    "file_path": file_path,
                    "error": f"{type(e).__name__}: {e}",
                    "traceback": err_detail,
                }
            )

    return loaded_modules, load_errors


def _load_saved_layout() -> dict[str, list[str]]:
    if LAYOUT_CONFIG_PATH.exists():
        try:
            raw = json.loads(LAYOUT_CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                cleaned: dict[str, list[str]] = {}
                for grp in GROUP_NAMES:
                    vals = raw.get(grp, [])
                    cleaned[grp] = [str(v) for v in vals if isinstance(v, str)] if isinstance(vals, list) else []
                return cleaned
        except Exception:
            pass
    return {grp: list(items) for grp, items in DEFAULT_GROUP_MENUS.items()}


def _save_layout(layout: dict[str, list[str]]) -> tuple[bool, str]:
    try:
        LAYOUT_CONFIG_PATH.write_text(
            json.dumps(layout, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return True, f"{LAYOUT_CONFIG_PATH.name} 저장됨"
    except Exception as exc:
        return False, f"파일 쓰기 제한(세션 적용됨): {exc}"


def _sync_layout_with_modules(layout: dict[str, list[str]], available_menus: list[str]) -> dict[str, list[str]]:
    """현재 로드된 모듈 기준으로 중복 없이 모든 메뉴를 각 구분에 배치합니다."""
    avail_set = set(available_menus)
    synced: dict[str, list[str]] = {grp: [] for grp in GROUP_NAMES}
    seen: set[str] = set()

    for grp in GROUP_NAMES:
        for menu_name in layout.get(grp, []):
            if menu_name in avail_set and menu_name not in seen:
                synced[grp].append(menu_name)
                seen.add(menu_name)

    for grp in GROUP_NAMES:
        for def_menu in DEFAULT_GROUP_MENUS.get(grp, []):
            if def_menu in avail_set and def_menu not in seen:
                synced[grp].append(def_menu)
                seen.add(def_menu)

    for menu_name in available_menus:
        if menu_name not in seen:
            synced["수시로"].append(menu_name)
            seen.add(menu_name)

    return synced


def _move_item(draft: dict[str, list[str]], grp: str, idx: int, direction: str) -> dict[str, list[str]]:
    nxt = {g: list(v) for g, v in draft.items()}
    items = nxt[grp]
    if idx < 0 or idx >= len(items):
        return nxt
    g_pos = GROUP_NAMES.index(grp)
    item = items[idx]
    if direction == "up":
        if idx > 0:
            items[idx - 1], items[idx] = items[idx], items[idx - 1]
        elif g_pos > 0:
            items.pop(idx)
            nxt[GROUP_NAMES[g_pos - 1]].append(item)
    elif direction == "down":
        if idx < len(items) - 1:
            items[idx], items[idx + 1] = items[idx + 1], items[idx]
        elif g_pos < len(GROUP_NAMES) - 1:
            items.pop(idx)
            nxt[GROUP_NAMES[g_pos + 1]].insert(0, item)
    return nxt


modules_dict, module_load_errors = load_modules()
available_menu_names = list(modules_dict.keys())

if "menu_edit_mode" not in st.session_state:
    st.session_state["menu_edit_mode"] = False

if "menu_layout" not in st.session_state:
    st.session_state["menu_layout"] = _sync_layout_with_modules(_load_saved_layout(), available_menu_names)
else:
    st.session_state["menu_layout"] = _sync_layout_with_modules(st.session_state["menu_layout"], available_menu_names)

if "draft_layout" not in st.session_state:
    st.session_state["draft_layout"] = {g: list(v) for g, v in st.session_state["menu_layout"].items()}

alert_banner = st.session_state.pop("save_alert_msg", None)
if alert_banner:
    st.toast(alert_banner, icon="✅")
    st.success(alert_banner)

ordered_all_menus = [
    m for grp in GROUP_NAMES for m in st.session_state["menu_layout"].get(grp, [])
]

if "selected_menu_name" not in st.session_state or st.session_state["selected_menu_name"] not in modules_dict:
    st.session_state["selected_menu_name"] = ordered_all_menus[0] if ordered_all_menus else None

with st.sidebar:
    st.markdown('<div class="sidebar-header">📊 시장 지표</div>', unsafe_allow_html=True)

    if available_menu_names:
        if st.session_state["menu_edit_mode"]:
            c_save, c_cancel, c_rst = st.columns([1.2, 0.9, 1.0])
            with c_save:
                if st.button("✅ 저장", key="save_menu_order_btn", type="primary", use_container_width=True):
                    applied = _sync_layout_with_modules(st.session_state["draft_layout"], available_menu_names)
                    st.session_state["menu_layout"] = applied
                    st.session_state["draft_layout"] = {g: list(v) for g, v in applied.items()}
                    _, f_msg = _save_layout(applied)
                    st.session_state["menu_edit_mode"] = False
                    st.session_state["save_alert_msg"] = f"메뉴 순서가 저장되고 적용되었습니다. ({f_msg})"
                    st.rerun()
            with c_cancel:
                if st.button("취소", key="cancel_menu_order_btn", use_container_width=True):
                    st.session_state["draft_layout"] = {g: list(v) for g, v in st.session_state["menu_layout"].items()}
                    st.session_state["menu_edit_mode"] = False
                    st.rerun()
            with c_rst:
                if st.button("기본값", key="reset_menu_order_btn", use_container_width=True):
                    reset_l = _sync_layout_with_modules(DEFAULT_GROUP_MENUS, available_menu_names)
                    st.session_state["draft_layout"] = {g: list(v) for g, v in reset_l.items()}
                    st.rerun()

            st.caption("각 항목의 ▲ / ▼ 또는 구분 변경으로 순서를 조정한 뒤 [저장]을 누르세요.")

            for grp in GROUP_NAMES:
                st.markdown(f'<div class="menu-group-header">{grp}</div>', unsafe_allow_html=True)
                d_items = st.session_state["draft_layout"].get(grp, [])
                for idx, m_name in enumerate(d_items):
                    col_name, col_u, col_d, col_g = st.columns([4.2, 0.85, 0.85, 1.4])
                    with col_name:
                        st.markdown(
                            f'<div style="padding:6px 8px; background:#1e293b; border-radius:6px; font-size:0.86rem; color:#f8fafc;">⋮⋮ {m_name}</div>',
                            unsafe_allow_html=True,
                        )
                    with col_u:
                        if st.button("▲", key=f"d_up_{grp}_{idx}_{m_name}", use_container_width=True):
                            st.session_state["draft_layout"] = _move_item(st.session_state["draft_layout"], grp, idx, "up")
                            st.rerun()
                    with col_d:
                        if st.button("▼", key=f"d_dn_{grp}_{idx}_{m_name}", use_container_width=True):
                            st.session_state["draft_layout"] = _move_item(st.session_state["draft_layout"], grp, idx, "down")
                            st.rerun()
                    with col_g:
                        other_g = [g for g in GROUP_NAMES if g != grp]
                        chosen_g = st.selectbox(
                            "구분",
                            options=[""] + other_g,
                            index=0,
                            key=f"d_grp_{grp}_{idx}_{m_name}",
                            label_visibility="collapsed",
                        )
                        if chosen_g:
                            nxt = {g: list(v) for g, v in st.session_state["draft_layout"].items()}
                            moved_m = nxt[grp].pop(idx)
                            nxt[chosen_g].append(moved_m)
                            st.session_state["draft_layout"] = nxt
                            st.rerun()
        else:
            if st.button("⚙️ 메뉴 순서 수정", key="open_menu_edit_btn", use_container_width=True):
                st.session_state["draft_layout"] = {g: list(v) for g, v in st.session_state["menu_layout"].items()}
                st.session_state["menu_edit_mode"] = True
                st.rerun()

            for grp in GROUP_NAMES:
                st.markdown(f'<div class="menu-group-header">{grp}</div>', unsafe_allow_html=True)
                grp_items = st.session_state["menu_layout"].get(grp, [])
                if not grp_items:
                    st.caption("등록된 메뉴가 없습니다.")
                    continue

                for idx, menu_name in enumerate(grp_items):
                    is_selected = st.session_state.get("selected_menu_name") == menu_name
                    prefix = "● " if is_selected else ""
                    if st.button(
                        f"{prefix}{menu_name}",
                        key=f"nav_{grp}_{idx}_{menu_name}",
                        type="primary" if is_selected else "secondary",
                        use_container_width=True,
                    ):
                        st.session_state["selected_menu_name"] = menu_name
                        st.rerun()
    else:
        st.warning("modules 폴더에 등록할 프로그램 파일이 없습니다.")

    if module_load_errors:
        with st.expander(f"⚠️ 모듈 로드 오류 ({len(module_load_errors)}건)", expanded=True):
            for err in module_load_errors:
                st.error(f"**파일명:** `{err['file_name']}`\n\n`{err['error']}`")

    st.markdown(
        """
    <div class="future-menu-box">
        💡 자동 모듈 로더 가동 중<br>
        <span style="font-size:0.85rem; font-weight:normal; color:#cbd5e1;">
            (modules 폴더에 .py 파일만 추가하면 앱 수정 없이 자동 반영됩니다)
        </span>
    </div>
    """,
        unsafe_allow_html=True,
    )

if module_load_errors:
    for err in module_load_errors:
        with st.expander(f"🚨 모듈 로드 실패 상세 — `{err['file_name']}` ({err['file_path']})", expanded=True):
            st.code(err["traceback"], language="python")

selected_menu_name = st.session_state.get("selected_menu_name")
if selected_menu_name and selected_menu_name in modules_dict:
    modules_dict[selected_menu_name].render()
