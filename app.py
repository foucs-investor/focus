# app.py
import importlib.util
import json
from pathlib import Path

import streamlit as st

st.set_page_config(page_title="Focus Investor", layout="wide")

BASE_DIR = Path(__file__).resolve().parent
MODULES_DIR = BASE_DIR / "modules"
MENU_CONFIG_PATH = BASE_DIR / "assets" / "menu_config.json"
MENU_UPDATE_FILE = "menu_update.py"

DIVIDER_TOKEN = "---"
DIVIDER_PREFIX = "---:"


def _is_divider_entry(name: str) -> bool:
    s = (name or "").strip()
    return s == DIVIDER_TOKEN or s.startswith(DIVIDER_PREFIX)


def _extract_divider_label(name: str) -> str:
    s = (name or "").strip()
    if s.startswith(DIVIDER_PREFIX):
        return s[len(DIVIDER_PREFIX) :].strip()
    return ""


def _load_module_from_path(module_path: Path):
    """파일 경로에서 Python 모듈을 동적으로 로드합니다."""
    spec = importlib.util.spec_from_file_location(module_path.stem, module_path)
    if spec is None or spec.loader is None:
        return None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _order_sort_key(val) -> tuple[int, int, str]:
    s = str(val or "").strip()
    if not s:
        return (999999, 999999, "")
    parts = [p.strip() for p in s.replace(".", "-").replace("_", "-").split("-") if p.strip().isdigit()]
    if not parts:
        return (999999, 999999, s)
    major = int(parts[0])
    minor = int(parts[1]) if len(parts) > 1 else 0
    return (major, minor, s)


def _get_ordered_menu_items() -> list[tuple[str, object]]:
    """
    assets/menu_config.json을 읽어 순서대로 정렬하고 on/off가 True(on)인 항목만 반환합니다.
    반환 원소:
      - ("divider", 라벨문자열)
      - ("module", Path객체)
    """
    if not MODULES_DIR.exists():
        return []

    all_files = {
        p.name: p
        for p in sorted(MODULES_DIR.glob("*.py"))
        if p.name not in {"__init__.py", MENU_UPDATE_FILE} and not p.name.startswith("_")
    }

    if not MENU_CONFIG_PATH.exists():
        return [("module", path) for path in all_files.values()]

    try:
        payload = json.loads(MENU_CONFIG_PATH.read_text(encoding="utf-8-sig"))
        rows = payload.get("menus", []) if isinstance(payload, dict) else payload
    except Exception:
        return [("module", path) for path in all_files.values()]

    if not isinstance(rows, list) or not rows:
        return [("module", path) for path in all_files.values()]

    sorted_rows = sorted(
        (r for r in rows if isinstance(r, dict) and r.get("프로그램명")),
        key=lambda r: (_order_sort_key(r.get("순서", "999")), str(r.get("프로그램명", ""))),
    )

    ordered_items: list[tuple[str, object]] = []
    seen_names: set[str] = set()

    for row in sorted_rows:
        kind = str(row.get("구분", "")).strip()
        fname = str(row["프로그램명"]).strip()
        is_on = bool(row.get("on/off", True))

        if kind == "구분선" or _is_divider_entry(fname):
            if is_on:
                ordered_items.append(("divider", _extract_divider_label(fname)))
            continue

        if fname in all_files:
            seen_names.add(fname)
            if is_on:
                ordered_items.append(("module", all_files[fname]))

    for fname, path in all_files.items():
        if fname not in seen_names:
            ordered_items.append(("module", path))

    return ordered_items


def _render_sidebar_divider(label: str) -> None:
    if label:
        safe_label = label.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        st.sidebar.markdown(
            f'<div style="display:flex;align-items:center;gap:8px;margin:10px 0 6px 0;">'
            f'<hr style="flex:1;border:none;border-top:1px solid #475569;margin:0;">'
            f'<span style="font-size:11.5px;font-weight:700;color:#94a3b8;white-space:nowrap;">{safe_label}</span>'
            f'<hr style="flex:1;border:none;border-top:1px solid #475569;margin:0;">'
            f'</div>',
            unsafe_allow_html=True,
        )
    else:
        st.sidebar.markdown(
            '<hr style="border:none;border-top:1px solid #475569;margin:10px 0 6px 0;">',
            unsafe_allow_html=True,
        )


def main():
    st.sidebar.title("📌 메뉴")

    ordered_items = _get_ordered_menu_items()
    menu_entries: list[tuple[str, Path]] = []
    sidebar_render_plan: list[tuple[str, str]] = []

    for item_type, payload in ordered_items:
        if item_type == "divider":
            sidebar_render_plan.append(("divider", str(payload)))
            continue

        mod_path = payload
        mod_name = mod_path.stem
        try:
            mod = _load_module_from_path(mod_path)
            display_name = getattr(mod, "MENU_NAME", mod_name) if mod else mod_name
        except Exception:
            display_name = mod_name
        menu_entries.append((display_name, mod_path))
        sidebar_render_plan.append(("module", display_name))

    menu_update_path = MODULES_DIR / MENU_UPDATE_FILE
    if menu_update_path.exists():
        update_label = "⚙️ 메뉴 순서 관리"
        menu_entries.append((update_label, menu_update_path))
        sidebar_render_plan.append(("divider", ""))
        sidebar_render_plan.append(("module", update_label))

    if not menu_entries:
        st.info("표시할 메뉴가 없습니다. `menu_update.py`에서 메뉴를 ON으로 설정해 주세요.")
        return

    # 사이드바에 구분선과 메뉴를 순서대로 렌더링
    # 중복 MENU_NAME 충돌 방지 (모듈명 병기)
    seen_labels: dict[str, int] = {}
    dedup_entries: list[tuple[str, Path]] = []
    label_remap: dict[str, str] = {}
    for lbl, p in menu_entries:
        if lbl in seen_labels:
            seen_labels[lbl] += 1
            new_lbl = f"{lbl} ({p.stem})"
            label_remap[p.stem] = new_lbl
            dedup_entries.append((new_lbl, p))
        else:
            seen_labels[lbl] = 1
            dedup_entries.append((lbl, p))
    menu_entries = dedup_entries

    updated_plan = []
    for plan_type, plan_val in sidebar_render_plan:
        if plan_type == "module":
            match = next((lbl for lbl, p in menu_entries if lbl == plan_val or lbl.startswith(f"{plan_val} (")), plan_val)
            updated_plan.append((plan_type, match))
        else:
            updated_plan.append((plan_type, plan_val))
    sidebar_render_plan = updated_plan

    labels = [label for label, _ in menu_entries]
    if "main_sidebar_menu" not in st.session_state or st.session_state["main_sidebar_menu"] not in labels:
        st.session_state["main_sidebar_menu"] = labels[0]

    selected_label = st.session_state["main_sidebar_menu"]
    for idx, (plan_type, plan_val) in enumerate(sidebar_render_plan):
        if plan_type == "divider":
            _render_sidebar_divider(plan_val)
        else:
            is_selected = plan_val == selected_label
            if st.sidebar.button(
                plan_val,
                key=f"sidebar_nav_{idx}_{plan_val}",
                use_container_width=True,
                type="primary" if is_selected else "secondary",
            ):
                st.session_state["main_sidebar_menu"] = plan_val
                selected_label = plan_val
                st.rerun()

    selected_path = dict(menu_entries)[selected_label]
    selected_mod = _load_module_from_path(selected_path)
    if selected_mod is not None and hasattr(selected_mod, "render"):
        selected_mod.render()
    else:
        st.error(f"`{selected_path.name}` 모듈에 `render()` 함수가 없습니다.")


if __name__ == "__main__":
    main()
