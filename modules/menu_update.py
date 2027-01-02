# modules/menu_update.py
import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

MENU_NAME = "메뉴 순서 관리"
KST = ZoneInfo("Asia/Seoul")
MODULES_DIR = Path(__file__).resolve().parent
CONFIG_PATH = MODULES_DIR.parent / "assets" / "menu_config.json"


def _scan_module_files() -> list[str]:
    """modules 폴더 내 .py 파일명 목록(자신 및 __init__.py 제외)을 반환합니다."""
    if not MODULES_DIR.exists():
        return []
    files = [
        p.name
        for p in sorted(MODULES_DIR.glob("*.py"))
        if p.name not in {"__init__.py", Path(__file__).name} and not p.name.startswith("_")
    ]
    return files


def _load_menu_config(module_files: list[str]) -> pd.DataFrame:
    """저장된 menu_config.json을 불러와 현재 modules 폴더의 파일 목록과 병합합니다."""
    saved_rows: list[dict] = []
    if CONFIG_PATH.exists():
        try:
            payload = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
            if isinstance(payload, dict) and isinstance(payload.get("menus"), list):
                saved_rows = payload["menus"]
            elif isinstance(payload, list):
                saved_rows = payload
        except Exception:
            saved_rows = []

    saved_map: dict[str, dict] = {}
    for row in saved_rows:
        if isinstance(row, dict) and row.get("프로그램명"):
            fname = str(row["프로그램명"]).strip()
            saved_map[fname] = {
                "순서": int(row.get("순서", 999)),
                "프로그램명": fname,
                "on/off": bool(row.get("on/off", True)),
            }

    merged: list[dict] = []
    # 기존 설정에 있던 파일들 중 실제 존재하는 파일 유지
    for fname, info in saved_map.items():
        if fname in module_files:
            merged.append(info)

    # 새로 추가된 파일들은 맨 뒤에 기본값 on으로 추가
    max_order = max((r["순서"] for r in merged), default=0)
    for fname in module_files:
        if fname not in saved_map:
            max_order += 1
            merged.append({
                "순서": max_order,
                "프로그램명": fname,
                "on/off": True,
            })

    if not merged:
        return pd.DataFrame(columns=["순서", "프로그램명", "on/off"])

    df = pd.DataFrame(merged).sort_values(by=["순서", "프로그램명"]).reset_index(drop=True)
    df["순서"] = range(1, len(df) + 1)
    return df


def _save_menu_config(df: pd.DataFrame) -> None:
    """메뉴 설정 DataFrame을 assets/menu_config.json에 저장합니다."""
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    work = df.copy()
    work["순서"] = pd.to_numeric(work["순서"], errors="coerce").fillna(999).astype(int)
    work["on/off"] = work["on/off"].astype(bool)
    work = work.sort_values(by=["순서", "프로그램명"]).reset_index(drop=True)
    work["순서"] = range(1, len(work) + 1)

    records = [
        {
            "순서": int(r["순서"]),
            "프로그램명": str(r["프로그램명"]).strip(),
            "on/off": bool(r["on/off"]),
        }
        for _, r in work.iterrows()
    ]
    payload = {
        "updated_at": datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S (KST)"),
        "count": len(records),
        "menus": records,
    }
    CONFIG_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def render():
    st.markdown("## ⚙️ 메뉴 순서 및 표시 관리 (`menu_update`)")
    st.caption(
        "`modules/` 폴더의 프로그램 파일명을 바꾸지 않고도 **순서**와 **표시 여부(on/off)**를 "
        "자유롭게 변경할 수 있습니다. `off`로 설정한 프로그램은 `app.py` 메뉴에서 숨겨집니다."
    )

    module_files = _scan_module_files()
    if not module_files:
        st.warning("`modules/` 폴더에서 관리할 Python 모듈 파일(`.py`)을 찾지 못했습니다.")
        return

    df = _load_menu_config(module_files)

    col_info, col_reset = st.columns([8, 2])
    with col_info:
        on_cnt = int(df["on/off"].sum()) if not df.empty else 0
        off_cnt = len(df) - on_cnt
        st.info(
            f"감지된 프로그램: **{len(df)}개** (ON: **{on_cnt}개** / OFF: **{off_cnt}개**)  |  "
            f"설정 파일: `{CONFIG_PATH.as_posix()}`"
        )
    with col_reset:
        if st.button("🔄 파일목록 다시 스캔", use_container_width=True, key="menu_update_rescan"):
            st.rerun()

    st.markdown("### 메뉴 목록 편집")
    st.caption("`순서` 숫자를 수정한 뒤 저장하면 해당 순서대로 자동 정렬됩니다. `on/off` 체크를 해제하면 `app.py`에서 보이지 않습니다.")

    edited_df = st.data_editor(
        df,
        use_container_width=True,
        hide_index=True,
        num_rows="fixed",
        disabled=["프로그램명"],
        column_config={
            "순서": st.column_config.NumberColumn(
                "순서",
                min_value=1,
                step=1,
                format="%d",
                width="small",
                help="작은 숫자일수록 메뉴 상단에 표시됩니다.",
            ),
            "프로그램명": st.column_config.TextColumn(
                "프로그램명",
                width="large",
                help="modules/ 폴더 내 실제 파일명",
            ),
            "on/off": st.column_config.CheckboxColumn(
                "on/off",
                default=True,
                width="small",
                help="체크 시 ON(표시), 해제 시 OFF(숨김)",
            ),
        },
        key="menu_update_editor",
    )

    col_save, col_all_on, col_all_off, col_dl = st.columns([2.4, 1.8, 1.8, 4.0])
    with col_save:
        if st.button("💾 메뉴 설정 저장", type="primary", use_container_width=True, key="menu_update_save_btn"):
            _save_menu_config(edited_df)
            st.success("메뉴 순서 및 표시 설정이 저장되었습니다. 사이드바에 즉시 반영합니다.")
            st.rerun()
    with col_all_on:
        if st.button("✅ 전체 ON", use_container_width=True, key="menu_update_all_on"):
            tmp = edited_df.copy()
            tmp["on/off"] = True
            _save_menu_config(tmp)
            st.rerun()
    with col_all_off:
        if st.button("⬜ 전체 OFF", use_container_width=True, key="menu_update_all_off"):
            tmp = edited_df.copy()
            tmp["on/off"] = False
            _save_menu_config(tmp)
            st.rerun()
    with col_dl:
        json_bytes = (
            CONFIG_PATH.read_bytes()
            if CONFIG_PATH.exists()
            else json.dumps({"menus": edited_df.to_dict(orient="records")}, ensure_ascii=False, indent=2).encode("utf-8")
        )
        st.download_button(
            label="📥 menu_config.json 다운로드",
            data=json_bytes,
            file_name="menu_config.json",
            mime="application/json",
            use_container_width=True,
            key="menu_update_download_json",
        )


if __name__ == "__main__":
    st.set_page_config(page_title="메뉴 순서 관리", layout="wide")
    render()
