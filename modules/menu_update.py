# modules/menu_update.py
from datetime import datetime
import json
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

MENU_NAME = "메뉴 순서 관리"
KST = ZoneInfo("Asia/Seoul")
MODULES_DIR = Path(__file__).resolve().parent
CONFIG_PATH = MODULES_DIR.parent / "assets" / "menu_config.json"

DIVIDER_TOKEN = "---"
DIVIDER_PREFIX = "---:"


def _is_divider_entry(name: str) -> bool:
    s = (name or "").strip()
    return s == DIVIDER_TOKEN or s.startswith(DIVIDER_PREFIX)


def _normalize_divider_label(raw_label: str) -> str:
    label = (raw_label or "").strip()
    if label.startswith(DIVIDER_PREFIX):
        label = label[len(DIVIDER_PREFIX) :].strip()
    return f"{DIVIDER_PREFIX}{label}" if label else DIVIDER_TOKEN


def _scan_module_files() -> list[str]:
    """modules 폴더 내 .py 파일명 목록(자신 및 __init__.py 제외)을 반환합니다."""
    if not MODULES_DIR.exists():
        return []
    return [
        p.name
        for p in sorted(MODULES_DIR.glob("*.py"))
        if p.name not in {"__init__.py", Path(__file__).name} and not p.name.startswith("_")
    ]


def _load_menu_config(module_files: list[str]) -> pd.DataFrame:
    """저장된 menu_config.json을 불러와 현재 modules 폴더의 파일 목록 및 구분선과 병합합니다."""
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

    merged: list[dict] = []
    seen_files: set[str] = set()
    div_idx = 0

    for row in saved_rows:
        if not isinstance(row, dict) or not row.get("프로그램명"):
            continue
        raw_name = str(row["프로그램명"]).strip()
        kind = str(row.get("구분", "")).strip()
        is_on = bool(row.get("on/off", True))
        order_val = int(pd.to_numeric(row.get("순서", 999), errors="coerce") or 999)

        if kind == "구분선" or _is_divider_entry(raw_name):
            div_idx += 1
            merged.append({
                "순서": order_val,
                "구분": "구분선",
                "프로그램명": _normalize_divider_label(raw_name),
                "on/off": is_on,
            })
        elif raw_name in module_files and raw_name not in seen_files:
            seen_files.add(raw_name)
            merged.append({
                "순서": order_val,
                "구분": "프로그램",
                "프로그램명": raw_name,
                "on/off": is_on,
            })

    max_order = max((r["순서"] for r in merged), default=0)
    for fname in module_files:
        if fname not in seen_files:
            max_order += 1
            merged.append({
                "순서": max_order,
                "구분": "프로그램",
                "프로그램명": fname,
                "on/off": True,
            })

    if not merged:
        return pd.DataFrame(columns=["순서", "구분", "프로그램명", "on/off"])

    df = pd.DataFrame(merged).sort_values(by=["순서", "구분", "프로그램명"]).reset_index(drop=True)
    df["순서"] = range(1, len(df) + 1)
    return df[["순서", "구분", "프로그램명", "on/off"]]


def _build_config_payload(df: pd.DataFrame) -> dict:
    """DataFrame을 menu_config.json 저장용 dict로 변환합니다."""
    work = df.copy()
    work["순서"] = pd.to_numeric(work["순서"], errors="coerce").fillna(999).astype(int)
    work["on/off"] = work["on/off"].astype(bool)
    work["프로그램명"] = work["프로그램명"].astype(str).str.strip()
    work = work[work["프로그램명"] != ""].copy()
    work = work.sort_values(by=["순서", "구분", "프로그램명"]).reset_index(drop=True)
    work["순서"] = range(1, len(work) + 1)

    records: list[dict] = []
    for _, r in work.iterrows():
        kind = str(r.get("구분", "프로그램")).strip()
        prog_name = str(r["프로그램명"]).strip()
        if kind == "구분선" or _is_divider_entry(prog_name):
            prog_name = _normalize_divider_label(prog_name)
            kind = "구분선"
        else:
            kind = "프로그램"
        records.append({
            "순서": int(r["순서"]),
            "구분": kind,
            "프로그램명": prog_name,
            "on/off": bool(r["on/off"]),
        })

    return {
        "updated_at": datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S (KST)"),
        "count": len(records),
        "menus": records,
    }


def _save_menu_config(df: pd.DataFrame) -> dict:
    """메뉴 설정 DataFrame을 assets/menu_config.json에 저장하고 payload를 반환합니다."""
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = _build_config_payload(df)
    CONFIG_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return payload


def _build_app_py_preview_text() -> str:
    """현재 프로젝트 루트의 app.py 소스 코드를 읽어옵니다."""
    app_path = MODULES_DIR.parent / "app.py"
    if app_path.exists():
        return app_path.read_text(encoding="utf-8-sig")
    return ""


def render():
    st.markdown("## ⚙️ 메뉴 순서 및 표시 관리 (`menu_update`)")
    st.caption(
        "`modules/` 폴더의 프로그램 파일명을 바꾸지 않고도 **순서**, **구분선**, **표시 여부(on/off)**를 "
        "관리할 수 있습니다. `off`로 설정한 항목과 구분선은 `app.py` 메뉴에서 숨겨집니다."
    )

    module_files = _scan_module_files()
    if not module_files:
        st.warning("`modules/` 폴더에서 관리할 Python 모듈 파일(`.py`)을 찾지 못했습니다.")
        return

    df = _load_menu_config(module_files)

    col_info, col_reset = st.columns([8, 2])
    with col_info:
        prog_cnt = int((df["구분"] == "프로그램").sum()) if not df.empty else 0
        div_cnt = int((df["구분"] == "구분선").sum()) if not df.empty else 0
        on_cnt = int(df["on/off"].sum()) if not df.empty else 0
        st.info(
            f"전체 항목: **{len(df)}개** (프로그램 **{prog_cnt}개** / 구분선 **{div_cnt}개** / ON **{on_cnt}개**)  |  "
            f"설정 파일: `{CONFIG_PATH.as_posix()}`"
        )
    with col_reset:
        if st.button("🔄 파일목록 다시 스캔", use_container_width=True, key="menu_update_rescan"):
            st.rerun()

    st.markdown("### 구분선 추가")
    col_div_lbl, col_div_pos, col_div_btn = st.columns([4.5, 2.5, 3.0])
    with col_div_lbl:
        div_label = st.text_input(
            "구분선 제목(선택)",
            placeholder="예: 분석 도구 (비워두면 단순 구분선 ---)",
            key="menu_update_div_label",
        )
    with col_div_pos:
        div_order = st.number_input(
            "삽입 순서",
            min_value=1,
            max_value=max(1, len(df) + 1),
            value=max(1, len(df) + 1),
            step=1,
            key="menu_update_div_order",
        )
    with col_div_btn:
        st.markdown("<div style='height: 28px;'></div>", unsafe_allow_html=True)
        if st.button("➕ 구분선 추가", use_container_width=True, key="menu_update_add_div"):
            current_payload = _build_config_payload(df)
            rows = current_payload["menus"]
            new_row = {
                "순서": int(div_order),
                "구분": "구분선",
                "프로그램명": _normalize_divider_label(div_label),
                "on/off": True,
            }
            for r in rows:
                if r["순서"] >= int(div_order):
                    r["순서"] += 1
            rows.append(new_row)
            rows.sort(key=lambda x: (x["순서"], x["프로그램명"]))
            for i, r in enumerate(rows, start=1):
                r["순서"] = i
            CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
            CONFIG_PATH.write_text(
                json.dumps(
                    {
                        "updated_at": datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S (KST)"),
                        "count": len(rows),
                        "menus": rows,
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
            st.success("구분선이 추가되었습니다.")
            st.rerun()

    st.markdown("### 메뉴 및 구분선 목록 편집")
    st.caption(
        "`순서` 숫자를 수정하고 저장하면 해당 순서대로 정렬됩니다. "
        "구분선의 `프로그램명`은 `---` 또는 `---:섹션명` 형식으로 수정할 수 있으며, `on/off` 해제 시 숨겨집니다."
    )

    edited_df = st.data_editor(
        df,
        use_container_width=True,
        hide_index=True,
        num_rows="dynamic",
        column_config={
            "순서": st.column_config.NumberColumn(
                "순서",
                min_value=1,
                step=1,
                format="%d",
                width="small",
                help="작은 숫자일수록 메뉴 상단에 표시됩니다.",
            ),
            "구분": (
                st.column_config.SelectColumn(
                    "구분",
                    options=["프로그램", "구분선"],
                    required=True,
                    width="small",
                )
                if hasattr(st.column_config, "SelectColumn")
                else st.column_config.TextColumn(
                    "구분",
                    width="small",
                    help="프로그램 또는 구분선 입력",
                )
            ),
            "프로그램명": st.column_config.TextColumn(
                "프로그램명",
                width="large",
                help="프로그램 파일명(.py) 또는 구분선(--- / ---:제목)",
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

    col_save, col_all_on, col_all_off = st.columns([3.4, 3.3, 3.3])
    with col_save:
        if st.button("💾 메뉴 설정 저장", type="primary", use_container_width=True, key="menu_update_save_btn"):
            _save_menu_config(edited_df)
            st.success("메뉴 순서·구분선·표시 설정이 저장되었습니다. 사이드바에 즉시 반영합니다.")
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

    st.markdown("### 설정 및 반영된 `app.py` 다운로드")
    col_dl_cfg, col_dl_app = st.columns(2)

    config_payload = _build_config_payload(edited_df)
    config_json_bytes = json.dumps(config_payload, ensure_ascii=False, indent=2).encode("utf-8")

    with col_dl_cfg:
        st.download_button(
            label="📥 menu_config.json 다운로드",
            data=config_json_bytes,
            file_name="menu_config.json",
            mime="application/json",
            use_container_width=True,
            key="menu_update_download_json",
        )

    app_py_text = _build_app_py_preview_text()
    with col_dl_app:
        st.download_button(
            label="📥 app.py 다운로드 (메뉴·구분선 반영)",
            data=app_py_text.encode("utf-8"),
            file_name="app.py",
            mime="text/x-python",
            use_container_width=True,
            key="menu_update_download_app_py",
        )


if __name__ == "__main__":
    st.set_page_config(page_title="메뉴 순서 관리", layout="wide")
    render()
