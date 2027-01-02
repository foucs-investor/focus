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


def _load_module_from_path(module_path: Path):
    """파일 경로에서 Python 모듈을 동적으로 로드합니다."""
    spec = importlib.util.spec_from_file_location(module_path.stem, module_path)
    if spec is None or spec.loader is None:
        return None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _get_ordered_active_modules() -> list[Path]:
    """
    assets/menu_config.json을 읽어 순서대로 정렬하고 on/off가 True(on)인 모듈 경로만 반환합니다.
    설정 파일이 없으면 modules/ 폴더의 모든 .py 파일을 파일명 순으로 반환합니다.
    """
    if not MODULES_DIR.exists():
        return []

    all_files = {
        p.name: p
        for p in sorted(MODULES_DIR.glob("*.py"))
        if p.name not in {"__init__.py", MENU_UPDATE_FILE} and not p.name.startswith("_")
    }

    if not MENU_CONFIG_PATH.exists():
        return list(all_files.values())

    try:
        payload = json.loads(MENU_CONFIG_PATH.read_text(encoding="utf-8-sig"))
        rows = payload.get("menus", []) if isinstance(payload, dict) else payload
    except Exception:
        return list(all_files.values())

    if not isinstance(rows, list) or not rows:
        return list(all_files.values())

    sorted_rows = sorted(
        (r for r in rows if isinstance(r, dict) and r.get("프로그램명")),
        key=lambda r: (int(r.get("순서", 999)), str(r.get("프로그램명", ""))),
    )

    ordered_paths: list[Path] = []
    seen_names: set[str] = set()

    for row in sorted_rows:
        fname = str(row["프로그램명"]).strip()
        is_on = bool(row.get("on/off", True))
        if fname in all_files:
            seen_names.add(fname)
            if is_on:
                ordered_paths.append(all_files[fname])

    # menu_config.json에 아직 등록되지 않은 신규 파일은 기본값 on으로 하단에 추가
    for fname, path in all_files.items():
        if fname not in seen_names:
            ordered_paths.append(path)

    return ordered_paths


def main():
    st.sidebar.title("📌 메뉴")

    active_paths = _get_ordered_active_modules()
    menu_entries: list[tuple[str, Path]] = []

    for mod_path in active_paths:
        mod_name = mod_path.stem
        try:
            mod = _load_module_from_path(mod_path)
            display_name = getattr(mod, "MENU_NAME", mod_name) if mod else mod_name
        except Exception:
            display_name = mod_name
        menu_entries.append((display_name, mod_path))

    # 메뉴 관리(menu_update.py)는 항상 최하단에 표시
    menu_update_path = MODULES_DIR / MENU_UPDATE_FILE
    if menu_update_path.exists():
        menu_entries.append(("⚙️ 메뉴 순서 관리", menu_update_path))

    if not menu_entries:
        st.info("표시할 메뉴가 없습니다. `menu_update.py`에서 메뉴를 ON으로 설정해 주세요.")
        return

    labels = [label for label, _ in menu_entries]
    selected_label = st.sidebar.radio("이동할 메뉴를 선택하세요", options=labels, key="main_sidebar_menu")
    selected_path = dict(menu_entries)[selected_label]

    selected_mod = _load_module_from_path(selected_path)
    if selected_mod is not None and hasattr(selected_mod, "render"):
        selected_mod.render()
    else:
        st.error(f"`{selected_path.name}` 모듈에 `render()` 함수가 없습니다.")


if __name__ == "__main__":
    main()
