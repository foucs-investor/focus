# app.py
import importlib.util
import json
import os
from pathlib import Path
import traceback
import streamlit as st
import streamlit.components.v1 as components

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
    div[data-testid="stSidebar"] .stButton > button {
        padding: 0.28rem 0.55rem;
        min-height: 2.05rem;
        line-height: 1.2;
        font-size: 0.85rem;
    }
</style>
""",
    unsafe_allow_html=True,
)

GROUP_NAMES = ["매일", "매주", "수시로"]

DEFAULT_GROUP_MENUS: dict[str, list[str]] = {
    "매일": [
        "오늘 시장",
        "📈 전종목 사이클 분석 (PDF 출력)",
        "주가 상대 비교",
        "자료찾기_FROM_NAVER",
        "가격분석",
    ],
    "매주": [
        "기업별 이격도",
        "cup_with_handle",
        "📈 전종목 PSR 분석",
        "기업별 관심 블로그",
        "아마존 트레킹",
        "와인스타인 4단계 분석",
        "섹터별 주식단계",
        "FTD 체크",
    ],
    "수시로": [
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
        return False, f"파일 쓰기 제한(세션 반영됨): {exc}"


def _sync_layout_with_modules(layout: dict[str, list[str]], available_menus: list[str]) -> dict[str, list[str]]:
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


def _render_drag_editor(grouped_menus: dict[str, list[str]], selected_menu: str | None) -> None:
    """수정 모드: 항목을 드래그해 순서와 구분을 바꾸는 보드"""
    payload_json = json.dumps(grouped_menus, ensure_ascii=False)
    sel_json = json.dumps(selected_menu or "", ensure_ascii=False)

    html_code = f"""
    <div id="edit-dnd-root" style="font-family: sans-serif; color: #f8fafc;">
      <div style="font-size:11.5px; color:#94a3b8; margin-bottom:8px;">
        항목을 끌어다 놓은 뒤 아래 [저장 및 반영] 버튼을 누르세요.
      </div>
      <div id="edit-dnd-groups"></div>
    </div>
    <script>
      const initialGroups = {payload_json};
      const selectedMenu = {sel_json};
      const groupOrder = ["매일", "매주", "수시로"];
      let state = JSON.parse(JSON.stringify(initialGroups));
      let dragged = null;

      function pushOrderState() {{
        try {{
          window.parent.postMessage({{ type: "MENU_DND_ORDER", payload: state }}, "*");
        }} catch (e) {{}}
      }}

      function renderEditBoard() {{
        const container = document.getElementById("edit-dnd-groups");
        container.innerHTML = "";
        groupOrder.forEach((grp) => {{
          const box = document.createElement("div");
          box.style.background = "#0f172a";
          box.style.border = "1px solid #1e293b";
          box.style.borderRadius = "8px";
          box.style.padding = "8px";
          box.style.marginBottom = "10px";

          const hdr = document.createElement("div");
          hdr.textContent = grp;
          hdr.style.fontWeight = "700";
          hdr.style.fontSize = "13.5px";
          hdr.style.color = "#38bdf8";
          hdr.style.marginBottom = "6px";
          box.appendChild(hdr);

          box.addEventListener("dragover", (e) => {{
            e.preventDefault();
            box.style.borderColor = "#38bdf8";
          }});
          box.addEventListener("dragleave", () => {{
            box.style.borderColor = "#1e293b";
          }});
          box.addEventListener("drop", (e) => {{
            e.preventDefault();
            box.style.borderColor = "#1e293b";
            if (!dragged) return;
            const moved = state[dragged.grp].splice(dragged.idx, 1)[0];
            state[grp].push(moved);
            dragged = null;
            pushOrderState();
            renderEditBoard();
          }});

          (state[grp] || []).forEach((item, idx) => {{
            const row = document.createElement("div");
            row.draggable = true;
            row.textContent = (item === selectedMenu ? "● " : "⋮⋮ ") + item;
            row.style.padding = "6px 9px";
            row.style.margin = "4px 0";
            row.style.borderRadius = "6px";
            row.style.fontSize = "12.5px";
            row.style.cursor = "grab";
            row.style.background = item === selectedMenu ? "#172554" : "#111827";
            row.style.color = "#f8fafc";
            row.style.border = item === selectedMenu ? "1px solid #3b82f6" : "1px solid #1f2937";

            row.addEventListener("dragstart", () => {{
              dragged = {{ grp, idx }};
              row.style.opacity = "0.5";
            }});
            row.addEventListener("dragend", () => {{
              row.style.opacity = "1";
              dragged = null;
            }});
            row.addEventListener("dragover", (e) => e.preventDefault());
            row.addEventListener("drop", (e) => {{
              e.preventDefault();
              e.stopPropagation();
              if (!dragged) return;
              const moved = state[dragged.grp].splice(dragged.idx, 1)[0];
              state[grp].splice(idx, 0, moved);
              dragged = null;
              pushOrderState();
              renderEditBoard();
            }});

            box.appendChild(row);
          }});

          container.appendChild(box);
        }});
      }}

      pushOrderState();
      renderEditBoard();
    </script>
    """
    components.html(html_code, height=560, scrolling=True)


def _render_result_menu_cards(grouped_menus: dict[str, list[str]], selected_menu: str | None) -> None:
    """결과 메뉴 화면: 이전 드래그 방식 화면처럼 그룹 카드와 메뉴 항목으로 표시"""
    payload_json = json.dumps(grouped_menus, ensure_ascii=False)
    sel_json = json.dumps(selected_menu or "", ensure_ascii=False)

    html_code = f"""
    <div id="view-board-root" style="font-family: sans-serif; color: #f8fafc;">
      <div id="view-board-groups"></div>
    </div>
    <script>
      const groupedMenus = {payload_json};
      const selectedMenu = {sel_json};
      const groupOrder = ["매일", "매주", "수시로"];
      const container = document.getElementById("view-board-groups");

      groupOrder.forEach((grp) => {{
        const box = document.createElement("div");
        box.style.background = "#0f172a";
        box.style.border = "1px solid #1e293b";
        box.style.borderRadius = "8px";
        box.style.padding = "8px";
        box.style.marginBottom = "10px";

        const hdr = document.createElement("div");
        hdr.textContent = grp;
        hdr.style.fontWeight = "700";
        hdr.style.fontSize = "13.5px";
        hdr.style.color = "#38bdf8";
        hdr.style.marginBottom = "6px";
        box.appendChild(hdr);

        (groupedMenus[grp] || []).forEach((item) => {{
          const row = document.createElement("div");
          const isSel = item === selectedMenu;
          row.textContent = (isSel ? "● " : "⋮⋮ ") + item;
          row.style.padding = "6px 9px";
          row.style.margin = "4px 0";
          row.style.borderRadius = "6px";
          row.style.fontSize = "12.5px";
          row.style.background = isSel ? "#172554" : "#111827";
          row.style.color = "#f8fafc";
          row.style.border = isSel ? "1px solid #3b82f6" : "1px solid #1f2937";
          box.appendChild(row);
        }});

        container.appendChild(box);
      }});
    </script>
    """
    components.html(html_code, height=540, scrolling=True)


modules_dict, module_load_errors = load_modules()
available_menu_names = list(modules_dict.keys())

if "menu_drag_mode" not in st.session_state:
    st.session_state["menu_drag_mode"] = False

if "menu_layout" not in st.session_state:
    st.session_state["menu_layout"] = _sync_layout_with_modules(_load_saved_layout(), available_menu_names)
else:
    st.session_state["menu_layout"] = _sync_layout_with_modules(st.session_state["menu_layout"], available_menu_names)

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
        if st.session_state["menu_drag_mode"]:
            _render_drag_editor(
                st.session_state["menu_layout"],
                st.session_state.get("selected_menu_name"),
            )

            c_save, c_cancel, c_rst = st.columns([1.2, 0.9, 1.0])
            with c_save:
                if st.button("✅ 저장 및 반영", key="save_dnd_layout_btn", type="primary", use_container_width=True):
                    applied = _sync_layout_with_modules(st.session_state["menu_layout"], available_menu_names)
                    st.session_state["menu_layout"] = applied
                    _, f_msg = _save_layout(applied)
                    st.session_state["menu_drag_mode"] = False
                    st.session_state["save_alert_msg"] = f"메뉴 순서가 저장되고 적용되었습니다. ({f_msg})"
                    st.rerun()
            with c_cancel:
                if st.button("취소", key="cancel_dnd_layout_btn", use_container_width=True):
                    st.session_state["menu_drag_mode"] = False
                    st.rerun()
            with c_rst:
                if st.button("기본값", key="reset_dnd_layout_btn", use_container_width=True):
                    reset_l = _sync_layout_with_modules(DEFAULT_GROUP_MENUS, available_menu_names)
                    st.session_state["menu_layout"] = reset_l
                    _, f_msg = _save_layout(reset_l)
                    st.session_state["menu_drag_mode"] = False
                    st.session_state["save_alert_msg"] = f"기본 메뉴 순서로 복원되었습니다. ({f_msg})"
                    st.rerun()
        else:
            if st.button("🔀 드래그 모드로 순서 수정", key="open_dnd_edit_btn", use_container_width=True):
                st.session_state["menu_drag_mode"] = True
                st.rerun()

            _render_result_menu_cards(
                st.session_state["menu_layout"],
                st.session_state.get("selected_menu_name"),
            )

            st.caption("메뉴 실행 선택")
            for grp in GROUP_NAMES:
                grp_items = st.session_state["menu_layout"].get(grp, [])
                for idx, menu_name in enumerate(grp_items):
                    is_selected = st.session_state.get("selected_menu_name") == menu_name
                    prefix = "● " if is_selected else "○ "
                    if st.button(
                        f"[{grp}] {prefix}{menu_name}",
                        key=f"exec_nav_{grp}_{idx}_{menu_name}",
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
