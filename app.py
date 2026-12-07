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
        padding: 0.25rem 0.5rem;
        min-height: 2rem;
        line-height: 1.2;
        font-size: 0.84rem;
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


def _save_layout(layout: dict[str, list[str]]) -> tuple[bool, str]:
    try:
        LAYOUT_CONFIG_PATH.write_text(
            json.dumps(layout, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return True, f"파일 저장 완료 ({LAYOUT_CONFIG_PATH.name})"
    except Exception as exc:
        return False, f"파일 저장 실패(세션에만 적용됨): {exc}"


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


def _decode_compact_payload(raw_payload: str, index_to_menu: list[str]) -> dict[str, list[str]] | None:
    if not raw_payload:
        return None
    text = unquote(raw_payload).strip()
    try:
        parsed = json.loads(text)
    except Exception:
        return None

    if not isinstance(parsed, dict):
        return None

    result: dict[str, list[str]] = {grp: [] for grp in GROUP_NAMES}
    for grp in GROUP_NAMES:
        items = parsed.get(grp, [])
        if not isinstance(items, list):
            continue
        for entry in items:
            if isinstance(entry, int) and 0 <= entry < len(index_to_menu):
                result[grp].append(index_to_menu[entry])
            elif isinstance(entry, str):
                result[grp].append(entry)
    return result


def _render_html5_drag_mode(
    grouped_menus: dict[str, list[str]],
    selected_menu: str | None,
    all_menus: list[str],
) -> None:
    """드래그 모드 전용 HTML5 드래그 앤 드롭 보드"""
    menu_to_idx = {name: i for i, name in enumerate(all_menus)}
    compact_groups = {
        grp: [menu_to_idx[m] for m in grouped_menus.get(grp, []) if m in menu_to_idx]
        for grp in GROUP_NAMES
    }

    menus_json = json.dumps(all_menus, ensure_ascii=False)
    compact_json = json.dumps(compact_groups, ensure_ascii=False)
    sel_idx = menu_to_idx.get(selected_menu or "", -1)

    html_code = f"""
    <div id="dnd-root" style="font-family: sans-serif; color: #f8fafc;">
      <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:8px;">
        <span style="font-size:11.5px; color:#94a3b8;">드래그 후 [저장] 클릭</span>
        <button id="save-dnd-btn" type="button" style="background:#0284c7; color:#fff; border:none; border-radius:5px; padding:5px 12px; font-size:12px; font-weight:700; cursor:pointer;">
          저장
        </button>
      </div>
      <div id="dnd-groups"></div>
    </div>
    <script>
      const menuNames = {menus_json};
      const initialCompact = {compact_json};
      const selectedIdx = {sel_idx};
      const groupOrder = ["매일", "매주", "수시로"];
      let state = JSON.parse(JSON.stringify(initialCompact));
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
            const movedId = state[dragged.grp].splice(dragged.idx, 1)[0];
            state[grp].push(movedId);
            dragged = null;
            renderBoard();
          }});

          (state[grp] || []).forEach((menuId, idx) => {{
            const label = menuNames[menuId] || "";
            const row = document.createElement("div");
            row.draggable = true;
            row.textContent = (menuId === selectedIdx ? "● " : "⋮⋮ ") + label;
            row.style.padding = "5px 8px";
            row.style.margin = "3px 0";
            row.style.borderRadius = "4px";
            row.style.fontSize = "12.5px";
            row.style.cursor = "grab";
            row.style.background = menuId === selectedIdx ? "#1d4ed8" : "#1e293b";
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

      document.getElementById("save-dnd-btn").addEventListener("click", () => {{
        const compactStr = JSON.stringify(state);
        const parentUrl = new URL(window.parent.location.href);
        parentUrl.searchParams.set("dnd_payload", compactStr);
        window.parent.location.href = parentUrl.toString();
      }});

      renderBoard();
    </script>
    """
    components.html(html_code, height=560, scrolling=True)


modules_dict, module_load_errors = load_modules()
available_menu_names = list(modules_dict.keys())

if "menu_drag_mode" not in st.session_state:
    st.session_state["menu_drag_mode"] = False

if "menu_layout" not in st.session_state:
    st.session_state["menu_layout"] = _sync_layout_with_modules(_load_saved_layout(), available_menu_names)
else:
    st.session_state["menu_layout"] = _sync_layout_with_modules(st.session_state["menu_layout"], available_menu_names)

# 브라우저에서 전달된 드래그 순서(dnd_payload) 수신 -> 세션 및 JSON 저장 + 알림 메시지 예약
if "dnd_payload" in st.query_params:
    raw_q = st.query_params.get("dnd_payload", "")
    decoded_layout = _decode_compact_payload(str(raw_q), available_menu_names)
    try:
        del st.query_params["dnd_payload"]
    except Exception:
        pass

    if decoded_layout is not None:
        synced_new = _sync_layout_with_modules(decoded_layout, available_menu_names)
        st.session_state["menu_layout"] = synced_new
        ok_save, save_msg = _save_layout(synced_new)
        st.session_state["save_alert_msg"] = f"✅ 메뉴 순서가 저장되고 적용되었습니다. ({save_msg})"
    else:
        st.session_state["save_alert_msg"] = "⚠️ 변경된 메뉴 데이터를 읽지 못해 이전 순서가 유지되었습니다."

    st.session_state["menu_drag_mode"] = False
    st.rerun()

# 직전 저장 알림 메시지 표시
alert_banner = st.session_state.pop("save_alert_msg", None)
if alert_banner:
    st.toast(alert_banner)
    if alert_banner.startswith("✅"):
        st.success(alert_banner)
    else:
        st.warning(alert_banner)

ordered_all_menus = [
    m for grp in GROUP_NAMES for m in st.session_state["menu_layout"].get(grp, [])
]

if "selected_menu_name" not in st.session_state or st.session_state["selected_menu_name"] not in modules_dict:
    st.session_state["selected_menu_name"] = ordered_all_menus[0] if ordered_all_menus else None

with st.sidebar:
    st.markdown('<div class="sidebar-header">📊 시장 지표</div>', unsafe_allow_html=True)

    if available_menu_names:
        if st.session_state["menu_drag_mode"]:
            c_cancel, c_rst = st.columns([1, 1])
            with c_cancel:
                if st.button("취소", key="cancel_drag_mode_btn", use_container_width=True):
                    st.session_state["menu_drag_mode"] = False
                    st.rerun()
            with c_rst:
                if st.button("기본값 복원", key="reset_menu_layout_btn", use_container_width=True):
                    reset_layout = _sync_layout_with_modules(DEFAULT_GROUP_MENUS, available_menu_names)
                    st.session_state["menu_layout"] = reset_layout
                    ok_r, msg_r = _save_layout(reset_layout)
                    st.session_state["menu_drag_mode"] = False
                    st.session_state["save_alert_msg"] = f"✅ 기본 메뉴 순서로 복원되었습니다. ({msg_r})"
                    st.rerun()

            _render_html5_drag_mode(
                st.session_state["menu_layout"],
                st.session_state.get("selected_menu_name"),
                available_menu_names,
            )
        else:
            if st.button("🔀 드래그 모드로 순서 수정", key="enter_drag_mode_btn", use_container_width=True):
                st.session_state["menu_drag_mode"] = True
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
