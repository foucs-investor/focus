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
    .menu-group-header {
        font-size: 0.95rem;
        font-weight: 700;
        color: #f1f5f9;
        background-color: #1e293b;
        border-left: 4px solid #38bdf8;
        padding: 6px 10px;
        border-radius: 4px;
        margin-top: 12px;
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
    div[data-testid="stSidebar"] .stButton > button {
        padding: 0.22rem 0.45rem;
        min-height: 1.9rem;
        line-height: 1.2;
        font-size: 0.82rem;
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
        print(f"[load_modules] '{modules_dir}' 폴더를 생성했습니다.")
        return loaded_modules, load_errors

    file_list = sorted(
        [f for f in os.listdir(modules_dir) if f.endswith(".py") and not f.startswith("__")]
    )
    print(f"[load_modules] 대상 파일 목록 ({len(file_list)}개): {file_list}")

    for file_name in file_list:
        module_name = file_name[:-3]
        file_path = os.path.join(modules_dir, file_name)
        print(f"[load_modules] 로드 시도 -> 파일명: {file_name} | 경로: {file_path}")

        try:
            spec = importlib.util.spec_from_file_location(module_name, file_path)
            if spec is None or spec.loader is None:
                raise ImportError(f"모듈 spec을 생성할 수 없습니다: {file_path}")

            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)

            if hasattr(module, "MENU_NAME") and hasattr(module, "render"):
                loaded_modules[module.MENU_NAME] = module
                print(f"[load_modules] 등록 완료 -> 파일명: {file_name} | MENU_NAME: {module.MENU_NAME}")
            else:
                print(f"[load_modules] 건너뜀 (MENU_NAME 또는 render() 없음) -> 파일명: {file_name}")
        except Exception as e:
            err_detail = traceback.format_exc()
            print(
                f"[load_modules] ❌ 오류 발생 -> 파일명: {file_name} | 경로: {file_path} | 예외: {type(e).__name__}: {e}"
            )
            print(err_detail)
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
                    if isinstance(vals, list):
                        cleaned[grp] = [str(v) for v in vals if isinstance(v, str)]
                    else:
                        cleaned[grp] = []
                return cleaned
        except Exception:
            pass
    return {grp: list(items) for grp, items in DEFAULT_GROUP_MENUS.items()}


def _save_layout(layout: dict[str, list[str]]) -> None:
    try:
        LAYOUT_CONFIG_PATH.write_text(
            json.dumps(layout, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except Exception:
        pass


def _sync_layout_with_modules(layout: dict[str, list[str]], available_menus: list[str]) -> dict[str, list[str]]:
    """현재 로드된 모듈 기준으로 중복 제거 및 신규 모듈 반영"""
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


def _move_menu_in_layout(
    layout: dict[str, list[str]], grp: str, idx: int, direction: str
) -> dict[str, list[str]]:
    new_layout = {g: list(v) for g, v in layout.items()}
    items = new_layout[grp]
    if idx < 0 or idx >= len(items):
        return new_layout

    menu_name = items[idx]
    grp_pos = GROUP_NAMES.index(grp)

    if direction == "up":
        if idx > 0:
            items[idx - 1], items[idx] = items[idx], items[idx - 1]
        elif grp_pos > 0:
            prev_grp = GROUP_NAMES[grp_pos - 1]
            items.pop(idx)
            new_layout[prev_grp].append(menu_name)
    elif direction == "down":
        if idx < len(items) - 1:
            items[idx], items[idx + 1] = items[idx + 1], items[idx]
        elif grp_pos < len(GROUP_NAMES) - 1:
            next_grp = GROUP_NAMES[grp_pos + 1]
            items.pop(idx)
            new_layout[next_grp].insert(0, menu_name)

    return new_layout


def _move_menu_to_group(
    layout: dict[str, list[str]], from_grp: str, idx: int, to_grp: str
) -> dict[str, list[str]]:
    new_layout = {g: list(v) for g, v in layout.items()}
    if from_grp == to_grp or idx < 0 or idx >= len(new_layout[from_grp]):
        return new_layout
    menu_name = new_layout[from_grp].pop(idx)
    new_layout[to_grp].append(menu_name)
    return new_layout


def _render_html5_drag_board(grouped_menus: dict[str, list[str]], selected_menu: str | None) -> None:
    """외부 라이브러리 없이 동작하는 HTML5 드래그 앤 드롭 보드"""
    payload_json = json.dumps(grouped_menus, ensure_ascii=False)
    sel_json = json.dumps(selected_menu or "", ensure_ascii=False)

    html_code = f"""
    <div id="dnd-root" style="font-family: sans-serif; color: #f8fafc;">
      <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:8px;">
        <span style="font-size:12px; color:#94a3b8;">끌어다 놓은 뒤 [순서 저장 및 보기] 클릭</span>
        <button id="apply-dnd-btn" style="background:#0284c7; color:#fff; border:none; border-radius:5px; padding:4px 10px; font-size:12px; font-weight:700; cursor:pointer;">
          순서 저장 및 보기
        </button>
      </div>
      <div id="dnd-groups"></div>
    </div>
    <script>
      const initialGroups = {payload_json};
      const selectedMenu = {sel_json};
      const groupOrder = ["매일", "매주", "수시로"];
      let state = JSON.parse(JSON.stringify(initialGroups));
      let dragged = null;

      function renderBoard() {{
        const container = document.getElementById("dnd-groups");
        container.innerHTML = "";
        groupOrder.forEach((grp) => {{
          const box = document.createElement("div");
          box.style.background = "#0f172a";
          box.style.border = "1px solid #334155";
          box.style.borderRadius = "6px";
          box.style.padding = "6px";
          box.style.marginBottom = "8px";
          box.dataset.group = grp;

          const hdr = document.createElement("div");
          hdr.textContent = grp;
          hdr.style.fontWeight = "700";
          hdr.style.fontSize = "13px";
          hdr.style.color = "#38bdf8";
          hdr.style.marginBottom = "4px";
          box.appendChild(hdr);

          box.addEventListener("dragover", (e) => {{
            e.preventDefault();
            box.style.borderColor = "#38bdf8";
          }});
          box.addEventListener("dragleave", () => {{
            box.style.borderColor = "#334155";
          }});
          box.addEventListener("drop", (e) => {{
            e.preventDefault();
            box.style.borderColor = "#334155";
            if (!dragged) return;
            const fromGrp = dragged.grp;
            const fromIdx = dragged.idx;
            const item = state[fromGrp].splice(fromIdx, 1)[0];
            state[grp].push(item);
            dragged = null;
            renderBoard();
          }});

          (state[grp] || []).forEach((item, idx) => {{
            const row = document.createElement("div");
            row.draggable = true;
            row.textContent = (item === selectedMenu ? "● " : "⋮⋮ ") + item;
            row.style.padding = "5px 8px";
            row.style.margin = "3px 0";
            row.style.borderRadius = "4px";
            row.style.fontSize = "12.5px";
            row.style.cursor = "grab";
            row.style.background = item === selectedMenu ? "#1d4ed8" : "#1e293b";
            row.style.color = "#f8fafc";
            row.style.border = "1px solid #475569";

            row.addEventListener("dragstart", () => {{
              dragged = {{ grp, idx }};
              row.style.opacity = "0.5";
            }});
            row.addEventListener("dragend", () => {{
              row.style.opacity = "1";
              dragged = null;
            }});
            row.addEventListener("dragover", (e) => {{
              e.preventDefault();
            }});
            row.addEventListener("drop", (e) => {{
              e.preventDefault();
              e.stopPropagation();
              if (!dragged) return;
              const moving = state[dragged.grp].splice(dragged.idx, 1)[0];
              state[grp].splice(idx, 0, moving);
              dragged = null;
              renderBoard();
            }});

            box.appendChild(row);
          }});

          container.appendChild(box);
        }});
      }}

      document.getElementById("apply-dnd-btn").addEventListener("click", () => {{
        const encoded = encodeURIComponent(JSON.stringify(state));
        const parentUrl = new URL(window.parent.location.href);
        parentUrl.searchParams.set("dnd_layout", encoded);
        parentUrl.searchParams.set("exit_edit", "1");
        window.parent.location.href = parentUrl.toString();
      }});

      renderBoard();
    </script>
    """
    components.html(html_code, height=540, scrolling=True)


modules_dict, module_load_errors = load_modules()
available_menu_names = list(modules_dict.keys())

if "menu_edit_mode" not in st.session_state:
    st.session_state["menu_edit_mode"] = False

if "menu_layout" not in st.session_state:
    st.session_state["menu_layout"] = _sync_layout_with_modules(_load_saved_layout(), available_menu_names)
else:
    st.session_state["menu_layout"] = _sync_layout_with_modules(st.session_state["menu_layout"], available_menu_names)

# 쿼리 파라미터로 전달된 드래그 결과 반영 후 일반 보기 모드로 전환
if "dnd_layout" in st.query_params:
    try:
        parsed_dnd = json.loads(st.query_params["dnd_layout"])
        if isinstance(parsed_dnd, dict):
            synced_dnd = _sync_layout_with_modules(parsed_dnd, available_menu_names)
            st.session_state["menu_layout"] = synced_dnd
            _save_layout(synced_dnd)
    except Exception:
        pass
    st.session_state["menu_edit_mode"] = False
    try:
        del st.query_params["dnd_layout"]
    except Exception:
        pass
    try:
        del st.query_params["exit_edit"]
    except Exception:
        pass
    st.rerun()

ordered_all_menus = [
    m for grp in GROUP_NAMES for m in st.session_state["menu_layout"].get(grp, [])
]

if "selected_menu_name" not in st.session_state or st.session_state["selected_menu_name"] not in modules_dict:
    st.session_state["selected_menu_name"] = ordered_all_menus[0] if ordered_all_menus else None

with st.sidebar:
    st.markdown('<div class="sidebar-header">📊 시장 지표</div>', unsafe_allow_html=True)

    if available_menu_names:
        if st.session_state["menu_edit_mode"]:
            c_done, c_rst = st.columns([1.3, 1.0])
            with c_done:
                if st.button("✅ 설정 완료", key="finish_menu_edit_btn", type="primary", use_container_width=True):
                    _save_layout(st.session_state["menu_layout"])
                    st.session_state["menu_edit_mode"] = False
                    st.rerun()
            with c_rst:
                if st.button("초기화", key="reset_menu_layout_btn", use_container_width=True):
                    reset_layout = _sync_layout_with_modules(DEFAULT_GROUP_MENUS, available_menu_names)
                    st.session_state["menu_layout"] = reset_layout
                    _save_layout(reset_layout)
                    st.rerun()

            edit_sub_mode = st.radio(
                "순서 변경 방법",
                options=["버튼/구분 이동", "드래그 보드"],
                index=0,
                horizontal=True,
                key="menu_edit_sub_mode",
                label_visibility="collapsed",
            )

            if edit_sub_mode == "드래그 보드":
                _render_html5_drag_board(
                    st.session_state["menu_layout"],
                    st.session_state.get("selected_menu_name"),
                )
            else:
                for grp in GROUP_NAMES:
                    st.markdown(f'<div class="menu-group-header">{grp}</div>', unsafe_allow_html=True)
                    grp_items = st.session_state["menu_layout"].get(grp, [])
                    if not grp_items:
                        st.caption("등록된 메뉴가 없습니다.")
                        continue

                    for idx, menu_name in enumerate(grp_items):
                        is_selected = st.session_state.get("selected_menu_name") == menu_name
                        c_sel, c_up, c_dn, c_mv = st.columns([4.2, 0.85, 0.85, 1.4])
                        with c_sel:
                            btn_label = f"● {menu_name}" if is_selected else f"○ {menu_name}"
                            if st.button(
                                btn_label,
                                key=f"edit_pick_{grp}_{idx}_{menu_name}",
                                use_container_width=True,
                            ):
                                st.session_state["selected_menu_name"] = menu_name
                                st.rerun()
                        with c_up:
                            if st.button("▲", key=f"up_{grp}_{idx}_{menu_name}", help="위로 이동"):
                                moved = _move_menu_in_layout(st.session_state["menu_layout"], grp, idx, "up")
                                st.session_state["menu_layout"] = moved
                                _save_layout(moved)
                                st.rerun()
                        with c_dn:
                            if st.button("▼", key=f"dn_{grp}_{idx}_{menu_name}", help="아래로 이동"):
                                moved = _move_menu_in_layout(st.session_state["menu_layout"], grp, idx, "down")
                                st.session_state["menu_layout"] = moved
                                _save_layout(moved)
                                st.rerun()
                        with c_mv:
                            other_groups = [g for g in GROUP_NAMES if g != grp]
                            target_grp = st.selectbox(
                                "구분",
                                options=[""] + other_groups,
                                index=0,
                                key=f"mv_{grp}_{idx}_{menu_name}",
                                label_visibility="collapsed",
                            )
                            if target_grp:
                                moved = _move_menu_to_group(st.session_state["menu_layout"], grp, idx, target_grp)
                                st.session_state["menu_layout"] = moved
                                _save_layout(moved)
                                st.rerun()
        else:
            if st.button("⚙️ 메뉴 순서 설정", key="open_menu_edit_btn", use_container_width=True):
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
                    btn_label = f"● {menu_name}" if is_selected else f"○ {menu_name}"
                    if st.button(
                        btn_label,
                        key=f"view_nav_{grp}_{idx}_{menu_name}",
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
