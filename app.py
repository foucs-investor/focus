# app.py
import importlib.util
import json
import os
from pathlib import Path
import traceback
from urllib.parse import unquote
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
    /* 사이드바 내부 여백을 줄여 한 화면에 메뉴가 최대한 보이도록 구성 */
    div[data-testid="stSidebar"] > div:first-child {
        padding-top: 0.45rem !important;
        padding-bottom: 0.45rem !important;
    }
    .sidebar-header {
        font-size: 1.02rem;
        font-weight: bold;
        color: #f8fafc;
        margin-top: 0px;
        margin-bottom: 4px;
        text-align: left;
    }
    .menu-group-title {
        font-size: 0.8rem;
        font-weight: 700;
        color: #38bdf8;
        margin-top: 0px;
        margin-bottom: 1px;
        padding-left: 2px;
        line-height: 1.05;
        text-align: left;
    }
    .future-menu-box {
        border: 1.5px dashed #4B6B94;
        background-color: #132238;
        border-radius: 8px;
        padding: 7px 9px;
        text-align: center;
        color: #dbeafe;
        font-weight: bold;
        margin-top: 6px;
        font-size: 0.78rem;
        line-height: 1.2;
    }
    /* 사이드바 내 그룹 카드(st.container(border=True)) 컴팩트 스타일 */
    div[data-testid="stSidebar"] div[data-testid="stVerticalBlockBorderWrapper"] {
        background-color: #070c16 !important;
        border: 1px solid #131f33 !important;
        border-radius: 8px !important;
        padding: 3px 5px 3px 5px !important;
        margin-bottom: 4px !important;
    }
    div[data-testid="stSidebar"] [data-testid="stVerticalBlock"] {
        gap: 0.08rem !important;
    }
    /* 메뉴 버튼을 기존 대비 약 70% 높이 및 좌측 정렬로 지정 */
    div[data-testid="stSidebar"] .stButton > button {
        display: flex !important;
        justify-content: flex-start !important;
        align-items: center !important;
        text-align: left !important;
        width: 100% !important;
        padding: 0.11rem 0.45rem !important;
        min-height: 0.8rem !important;
        height: auto !important;
        line-height: 1.0 !important;
        font-size: 0.78rem !important;
        border-radius: 6px !important;
        background-color: #0a101d !important;
        color: #f8fafc !important;
        border: 1px solid #172236 !important;
        margin-bottom: 0px !important;
    }
    div[data-testid="stSidebar"] .stButton > button > div,
    div[data-testid="stSidebar"] .stButton > button div[data-testid="stMarkdownContainer"],
    div[data-testid="stSidebar"] .stButton > button p,
    div[data-testid="stSidebar"] .stButton > button span {
        display: flex !important;
        justify-content: flex-start !important;
        align-items: center !important;
        text-align: left !important;
        width: 100% !important;
        margin: 0 !important;
        padding: 0 !important;
        line-height: 1.0 !important;
    }
    div[data-testid="stSidebar"] .stButton > button:hover {
        border-color: #2563eb !important;
        background-color: #0e1729 !important;
    }
    div[data-testid="stSidebar"] .stButton > button[kind="primary"] {
        background-color: #071b40 !important;
        border: 1.5px solid #2563eb !important;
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


def _decode_layout_payload(raw_val: str, index_to_menu: list[str]) -> dict[str, list[str]] | None:
    if not raw_val:
        return None
    try:
        parsed = json.loads(unquote(raw_val).strip())
    except Exception:
        return None
    if not isinstance(parsed, dict):
        return None
    out: dict[str, list[str]] = {grp: [] for grp in GROUP_NAMES}
    for grp in GROUP_NAMES:
        vals = parsed.get(grp, [])
        if not isinstance(vals, list):
            continue
        for v in vals:
            if isinstance(v, int) and 0 <= v < len(index_to_menu):
                out[grp].append(index_to_menu[v])
            elif isinstance(v, str):
                out[grp].append(v)
    return out


def _render_drag_editor_board(
    grouped_menus: dict[str, list[str]],
    selected_menu: str | None,
    all_menus: list[str],
) -> None:
    """수정 모드: 드래그로 순서/구분을 바꾸고 부모 입력창(dnd_layout_input)에 동기화"""
    menu_to_idx = {name: i for i, name in enumerate(all_menus)}
    compact_groups = {
        grp: [menu_to_idx[m] for m in grouped_menus.get(grp, []) if m in menu_to_idx]
        for grp in GROUP_NAMES
    }

    menus_json = json.dumps(all_menus, ensure_ascii=False)
    compact_json = json.dumps(compact_groups, ensure_ascii=False)
    sel_idx = menu_to_idx.get(selected_menu or "", -1)

    html_code = f"""
    <div id="edit-dnd-root" style="font-family: sans-serif; color: #f8fafc;">
      <div style="font-size:11px; color:#94a3b8; margin-bottom:5px; text-align:left;">
        항목을 끌어다 놓은 뒤 아래 [저장 및 반영] 버튼을 누르세요.
      </div>
      <div id="edit-dnd-groups"></div>
    </div>
    <script>
      const menuNames = {menus_json};
      const initialCompact = {compact_json};
      const selectedIdx = {sel_idx};
      const groupOrder = ["매일", "매주", "수시로"];
      let state = JSON.parse(JSON.stringify(initialCompact));
      let dragged = null;

      function syncOrder() {{
        const serialized = JSON.stringify(state);
        try {{
          window.parent.sessionStorage.setItem("cwh_dnd_order_json", serialized);
        }} catch (e) {{}}
        try {{
          const doc = window.parent.document;
          const els = doc.querySelectorAll('textarea[aria-label="dnd_layout_input"], input[aria-label="dnd_layout_input"]');
          els.forEach((el) => {{
            const setter = Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, "value")?.set
              || Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value")?.set;
            if (setter) setter.call(el, serialized);
            else el.value = serialized;
            el.dispatchEvent(new Event("input", {{ bubbles: true }}));
            el.dispatchEvent(new Event("change", {{ bubbles: true }}));
          }});
        }} catch (e) {{}}
      }}

      function renderBoard() {{
        const container = document.getElementById("edit-dnd-groups");
        container.innerHTML = "";
        groupOrder.forEach((grp) => {{
          const box = document.createElement("div");
          box.style.background = "#070c16";
          box.style.border = "1px solid #131f33";
          box.style.borderRadius = "9px";
          box.style.padding = "4px 6px";
          box.style.marginBottom = "5px";

          const hdr = document.createElement("div");
          hdr.textContent = grp;
          hdr.style.fontWeight = "700";
          hdr.style.fontSize = "12px";
          hdr.style.color = "#38bdf8";
          hdr.style.marginBottom = "2px";
          hdr.style.textAlign = "left";
          box.appendChild(hdr);

          box.addEventListener("dragover", (e) => {{
            e.preventDefault();
            box.style.borderColor = "#38bdf8";
          }});
          box.addEventListener("dragleave", () => {{
            box.style.borderColor = "#131f33";
          }});
          box.addEventListener("drop", (e) => {{
            e.preventDefault();
            box.style.borderColor = "#131f33";
            if (!dragged) return;
            const movedId = state[dragged.grp].splice(dragged.idx, 1)[0];
            state[grp].push(movedId);
            dragged = null;
            syncOrder();
            renderBoard();
          }});

          (state[grp] || []).forEach((menuId, idx) => {{
            const label = menuNames[menuId] || "";
            const isSel = menuId === selectedIdx;
            const row = document.createElement("div");
            row.draggable = true;
            row.textContent = (isSel ? "● " : "⋮⋮ ") + label;
            row.style.display = "flex";
            row.style.justifyContent = "flex-start";
            row.style.alignItems = "center";
            row.style.textAlign = "left";
            row.style.padding = "2.5px 7px";
            row.style.margin = "1.5px 0";
            row.style.borderRadius = "6px";
            row.style.fontSize = "11.5px";
            row.style.lineHeight = "1.0";
            row.style.cursor = "grab";
            row.style.background = isSel ? "#071b40" : "#0a101d";
            row.style.color = "#f8fafc";
            row.style.border = isSel ? "1.5px solid #2563eb" : "1px solid #172236";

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
              const movedId = state[dragged.grp].splice(dragged.idx, 1)[0];
              state[grp].splice(idx, 0, movedId);
              dragged = null;
              syncOrder();
              renderBoard();
            }});

            box.appendChild(row);
          }});

          container.appendChild(box);
        }});
      }}

      syncOrder();
      renderBoard();
    </script>
    """
    components.html(html_code, height=460, scrolling=False)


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
            _render_drag_editor_board(
                st.session_state["menu_layout"],
                st.session_state.get("selected_menu_name"),
                available_menu_names,
            )

            synced_raw = st.text_input(
                "dnd_layout_input",
                value="",
                key="dnd_layout_input_widget",
                label_visibility="collapsed",
            )

            c_save, c_cancel, c_rst = st.columns([1.2, 0.9, 1.0])
            with c_save:
                if st.button("✅ 저장 및 반영", key="save_dnd_layout_btn", type="primary", use_container_width=True):
                    decoded = _decode_layout_payload(synced_raw, available_menu_names)
                    target = _sync_layout_with_modules(
                        decoded if decoded is not None else st.session_state["menu_layout"],
                        available_menu_names,
                    )
                    st.session_state["menu_layout"] = target
                    _, f_msg = _save_layout(target)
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

            for grp in GROUP_NAMES:
                grp_items = st.session_state["menu_layout"].get(grp, [])
                with st.container(border=True):
                    st.markdown(f'<div class="menu-group-title">{grp}</div>', unsafe_allow_html=True)
                    if not grp_items:
                        st.caption("등록된 메뉴가 없습니다.")
                        continue
                    for idx, menu_name in enumerate(grp_items):
                        is_selected = st.session_state.get("selected_menu_name") == menu_name
                        prefix = "● " if is_selected else "⋮⋮ "
                        if st.button(
                            f"{prefix}{menu_name}",
                            key=f"run_menu_{grp}_{idx}_{menu_name}",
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
        <span style="font-size:0.75rem; font-weight:normal; color:#cbd5e1;">
            (modules 폴더에 .py 파일만 추가하면 자동 반영)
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
```[cite: 1]

실제 브라우저에서 보셨을 때 버튼 높이(조금 더 줄이거나 넉넉히 둘지)나 글자 정렬 상태가 어떨지 확인해 보시고, 미세 조정이 필요하면 말씀해 주세요.
