# modules/menu_update.py
import ast
from datetime import datetime
import json
import os
import re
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


def _parse_enabled(val) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return bool(val)
    s = str(val or "").strip().lower()
    if s in {"false", "0", "off", "no", "n", "hide", "hidden"}:
        return False
    return True


def _is_divider_entry(name: str) -> bool:
    s = (name or "").strip()
    return s == DIVIDER_TOKEN or s.startswith(DIVIDER_PREFIX)


def _parse_order_tuple(val) -> tuple[int, int, str]:
    """'1-1', '2-3', '10' 등의 계층형 순서 문자열을 자연 정렬용 튜플로 변환합니다."""
    s = str(val or "").strip()
    if not s:
        return (999999, 999999, "")
    parts = re.split(r"[-._]", s)
    nums: list[int] = []
    for p in parts:
        p_clean = p.strip()
        if p_clean.isdigit():
            nums.append(int(p_clean))
        else:
            break
    if not nums:
        return (999999, 999999, s)
    major = nums[0]
    minor = nums[1] if len(nums) > 1 else 0
    return (major, minor, s)


def _format_hierarchical_orders(rows: list[dict]) -> list[dict]:
    """
    구분선(추세선)을 섹션 헤더('1-0', '2-0', ...)로 두고
    그룹 내 항목은 '1-1', '1-2', '2-1', '2-2', '2-3' 형태로 부여합니다.
    """
    has_any_divider = any(
        (r.get("구분") == "구분선" or _is_divider_entry(r.get("프로그램명", "")))
        for r in rows
    )
    section_no = 1 if not has_any_divider else 0
    item_no = 0
    out: list[dict] = []

    for r in rows:
        item = dict(r)
        is_div = item.get("구분") == "구분선" or _is_divider_entry(item.get("프로그램명", ""))
        if is_div:
            section_no += 1
            item_no = 0
            item["순서"] = f"{section_no}-0"
        else:
            if section_no == 0:
                section_no = 1
            item_no += 1
            item["순서"] = f"{section_no}-{item_no}"
        out.append(item)
    return out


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


_MENU_NAME_RE = re.compile(r"""^\s*MENU_NAME\s*=\s*["']([^"']+)["']""", re.MULTILINE)


def _extract_menu_name_from_module(mod_path: Path) -> str:
    """모듈 .py 파일에서 MENU_NAME을 AST 또는 정규식으로 추출합니다."""
    if not mod_path.exists() or not mod_path.is_file():
        return mod_path.stem
    try:
        text = mod_path.read_text(encoding="utf-8-sig")
    except Exception:
        return mod_path.stem
    try:
        tree = ast.parse(text)
        for node in tree.body:
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name) and target.id == "MENU_NAME":
                        if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                            return node.value.value.strip()
    except Exception:
        pass
    m = _MENU_NAME_RE.search(text)
    if m:
        return m.group(1).strip()
    return mod_path.stem


def _resolve_menu_display_name(kind: str, prog_name: str) -> str:
    """구분선 또는 프로그램명에 대응하는 메뉴이름을 반환합니다."""
    s = (prog_name or "").strip()
    if kind == "구분선" or _is_divider_entry(s):
        if s.startswith(DIVIDER_PREFIX):
            label = s[len(DIVIDER_PREFIX) :].strip()
            return f"[구분선] {label}" if label else "[구분선]"
        return "[구분선]"
    if not s:
        return ""
    mod_path = MODULES_DIR / (s if s.endswith(".py") else f"{s}.py")
    return _extract_menu_name_from_module(mod_path)


def _load_menu_config(module_files: list[str]) -> pd.DataFrame:
    saved_rows: list[dict] = []
    if CONFIG_PATH.exists():
        try:
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("items"), list):
                saved_rows = data["items"]
            elif isinstance(data, list):
                saved_rows = data
        except Exception:
            saved_rows = []

    rows: list[dict] = []
    seen_modules: set[str] = set()

    for idx_row, item in enumerate(saved_rows, start=1):
        if not isinstance(item, dict):
            continue
        item_type = str(item.get("type") or item.get("구분") or "프로그램").strip()
        name = str(item.get("module") or item.get("프로그램명") or "").strip()
        order_raw = str(item.get("순서") if item.get("순서") is not None else item.get("order", idx_row)).strip() or str(idx_row)
        enabled = _parse_enabled(item.get("enabled", item.get("on/off", True)))

        if item_type == "구분선" or _is_divider_entry(name):
            rows.append({
                "_sort_key": _parse_order_tuple(order_raw),
                "_seq": idx_row,
                "순서": order_raw,
                "구분": "구분선",
                "프로그램명": _normalize_divider_label(name),
                "on/off": enabled,
            })
        elif name:
            rows.append({
                "_sort_key": _parse_order_tuple(order_raw),
                "_seq": idx_row,
                "순서": order_raw,
                "구분": "프로그램",
                "프로그램명": name,
                "on/off": enabled,
            })
            seen_modules.add(name)

    max_major = max((r["_sort_key"][0] for r in rows if r["_sort_key"][0] < 999999), default=0)
    for mod in module_files:
        if mod not in seen_modules:
            max_major += 1
            rows.append({
                "_sort_key": (max_major, 0, f"{max_major}-1"),
                "_seq": len(rows) + 1,
                "순서": f"{max_major}-1",
                "구분": "프로그램",
                "프로그램명": mod,
                "on/off": True,
            })

    if not rows:
        return pd.DataFrame(columns=["순서", "구분", "프로그램명", "메뉴이름", "on/off"])

    rows.sort(key=lambda r: (r["_sort_key"], r["_seq"]))
    formatted = _format_hierarchical_orders(rows)
    df = pd.DataFrame(formatted)
    df["메뉴이름"] = df.apply(
        lambda r: _resolve_menu_display_name(str(r.get("구분", "")), str(r.get("프로그램명", ""))),
        axis=1,
    )
    return df[["순서", "구분", "프로그램명", "메뉴이름", "on/off"]]

def _build_config_payload(df: pd.DataFrame) -> dict:
    work = df.copy()
    work["순서"] = work["순서"].astype(str).str.strip()
    work["_sort_key"] = work["순서"].apply(_parse_order_tuple)
    work["_seq"] = range(len(work))
    work = work.sort_values(by=["_sort_key", "_seq"]).reset_index(drop=True)

    formatted = _format_hierarchical_orders(work.to_dict("records"))
    items: list[dict] = []
    for r in formatted:
        prog_name = str(r.get("프로그램명", "")).strip()
        kind = str(r.get("구분", "프로그램")).strip()
        if kind == "구분선" or _is_divider_entry(prog_name):
            kind = "구분선"
            prog_name = _normalize_divider_label(prog_name)
        if not prog_name:
            continue
        menu_name = str(r.get("메뉴이름") or "").strip() or _resolve_menu_display_name(kind, prog_name)
        items.append({
            "순서": str(r["순서"]),
            "order": str(r["순서"]),
            "type": kind,
            "module": prog_name,
            "menu_name": menu_name,
            "메뉴이름": menu_name,
            "enabled": _parse_enabled(r.get("on/off", True)),
        })
    return {
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "items": items,
    }


def _sync_menu_config_to_github(payload: dict) -> tuple[bool, str]:
    """
    Streamlit Secrets 또는 환경변수에 GitHub 설정이 있으면
    assets/menu_config.json을 GitHub 저장소에 직접 커밋/업데이트합니다.
    설정이 없으면 로컬 저장만 수행하고 안내 메시지를 반환합니다.
    """
    gh_cfg = {}
    try:
        if "github" in st.secrets:
            gh_cfg = dict(st.secrets["github"])
    except Exception:
        gh_cfg = {}

    token = str(gh_cfg.get("token") or os.getenv("GITHUB_TOKEN") or "").strip()
    repo = str(gh_cfg.get("repo") or os.getenv("GITHUB_REPO") or "").strip()
    branch = str(gh_cfg.get("branch") or os.getenv("GITHUB_BRANCH") or "main").strip()
    path = str(gh_cfg.get("menu_config_path") or os.getenv("GITHUB_MENU_CONFIG_PATH") or "assets/menu_config.json").strip()

    if not token or not repo:
        return False, "GitHub 자동 동기화 미설정(로컬 assets/menu_config.json 저장 완료)"

    try:
        import base64
        import urllib.request
        import urllib.error

        api_url = f"https://api.github.com/repos/{repo}/contents/{path}"
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "focus-menu-update",
        }

        sha = None
        req_get = urllib.request.Request(f"{api_url}?ref={branch}", headers=headers, method="GET")
        try:
            with urllib.request.urlopen(req_get, timeout=10) as resp:
                existing = json.loads(resp.read().decode("utf-8"))
                sha = existing.get("sha")
        except urllib.error.HTTPError as e:
            if e.code != 404:
                return False, f"GitHub 조회 실패 (HTTP {e.code})"

        content_bytes = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        body = {
            "message": f"chore: update menu_config.json ({payload.get('updated_at', '')})",
            "content": base64.b64encode(content_bytes).decode("ascii"),
            "branch": branch,
        }
        if sha:
            body["sha"] = sha

        req_put = urllib.request.Request(
            api_url,
            data=json.dumps(body).encode("utf-8"),
            headers={**headers, "Content-Type": "application/json"},
            method="PUT",
        )
        with urllib.request.urlopen(req_put, timeout=15) as resp:
            if resp.status in (200, 201):
                return True, f"GitHub({repo}/{path}) 동기화 완료"
            return False, f"GitHub 응답 코드: {resp.status}"
    except Exception as exc:
        return False, f"GitHub 동기화 오류: {exc}"

def _save_menu_config(df: pd.DataFrame) -> dict:
    """메뉴 설정 DataFrame을 assets/menu_config.json에 저장하고 payload를 반환합니다."""
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = _build_config_payload(df)
    payload["updated_at"] = datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S")
    menus_rows = [
        {
            "순서": it.get("순서", it.get("order", "1")),
            "구분": it.get("type", "프로그램"),
            "프로그램명": it.get("module", ""),
            "메뉴이름": it.get("메뉴이름") or it.get("menu_name") or "",
            "on/off": bool(it.get("enabled", True)),
        }
        for it in payload.get("items", [])
    ]
    payload["count"] = len(menus_rows)
    payload["menus"] = menus_rows
    serialized = json.dumps(payload, ensure_ascii=False, indent=2)
    CONFIG_PATH.write_text(serialized, encoding="utf-8")
    st.session_state["menu_update_last_config_json"] = serialized
    ok_gh, msg_gh = _sync_menu_config_to_github(payload)
    st.session_state["menu_update_last_sync_msg"] = msg_gh
    st.session_state["menu_update_last_sync_ok"] = ok_gh
    st.session_state.pop("menu_update_editor", None)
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
        div_order = st.text_input(
            "삽입 순서 (예: 1-1, 2-3, 3)",
            value=f"{max((_parse_order_tuple(x)[0] for x in df['순서'] if _parse_order_tuple(x)[0] < 999999), default=0) + 1}",
            key="menu_update_div_order",
        )
    with col_div_btn:
        st.markdown("<div style='height: 28px;'></div>", unsafe_allow_html=True)
        if st.button("➕ 구분선 추가", use_container_width=True, key="menu_update_add_div"):
            base_df = edited_df.copy() if "edited_df" in locals() and edited_df is not None else df.copy()
            current_payload = _build_config_payload(base_df)
            rows = [
                {
                    "순서": it.get("순서", it.get("order", "1")),
                    "구분": it.get("type", "프로그램"),
                    "프로그램명": it.get("module", ""),
                    "메뉴이름": it.get("메뉴이름") or it.get("menu_name") or _resolve_menu_display_name(it.get("type", "프로그램"), it.get("module", "")),
                    "on/off": bool(it.get("enabled", True)),
                }
                for it in current_payload.get("items", [])
            ]
            div_prog = _normalize_divider_label(div_label)
            target_order_raw = str(div_order).strip() or "1"
            target_tuple = _parse_order_tuple(target_order_raw)
            target_major = target_tuple[0] if target_tuple[0] < 999999 else 1

            # 삽입 위치가 '2'처럼 대분류만 지정된 경우 '2-0'으로 취급해 해당 섹션 앞에 배치
            insert_key = (target_major, 0, f"{target_major}-0") if "-" not in target_order_raw and "." not in target_order_raw else target_tuple

            for r in rows:
                r_key = _parse_order_tuple(r["순서"])
                if r_key >= insert_key:
                    maj, min_v, _ = r_key
                    if r.get("구분") == "구분선" or _is_divider_entry(r.get("프로그램명", "")):
                        r["순서"] = f"{maj + 1}-0"
                    else:
                        r["순서"] = f"{maj + 1}-{max(min_v, 1)}"

            new_row = {
                "순서": f"{target_major}-0",
                "구분": "구분선",
                "프로그램명": div_prog,
                "메뉴이름": _resolve_menu_display_name("구분선", div_prog),
                "on/off": True,
            }
            rows.append(new_row)
            rows.sort(key=lambda x: (_parse_order_tuple(x["순서"]), 0 if (x.get("구분") == "구분선" or _is_divider_entry(x.get("프로그램명", ""))) else 1, x["프로그램명"]))
            rows = _format_hierarchical_orders(rows)

            items_payload = []
            for r in rows:
                prog_name = str(r.get("프로그램명", "")).strip()
                kind = str(r.get("구분", "프로그램")).strip()
                if kind == "구분선" or _is_divider_entry(prog_name):
                    kind = "구분선"
                    prog_name = _normalize_divider_label(prog_name)
                menu_name = str(r.get("메뉴이름") or "").strip() or _resolve_menu_display_name(kind, prog_name)
                items_payload.append({
                    "순서": str(r["순서"]),
                    "order": str(r["순서"]),
                    "type": kind,
                    "module": prog_name,
                    "menu_name": menu_name,
                    "메뉴이름": menu_name,
                    "enabled": _parse_enabled(r.get("on/off", True)),
                })

            CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
            CONFIG_PATH.write_text(
                json.dumps(
                    {
                        "updated_at": datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S (KST)"),
                        "count": len(rows),
                        "menus": rows,
                        "items": items_payload,
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
            # data_editor 캐시(session_state) 초기화하여 추가된 구분선이 표에 즉시 반영되도록 함
            st.session_state.pop("menu_update_editor", None)
            st.success(f"구분선 '{div_prog}'이(가) 추가되었습니다.")
            st.rerun()

    st.markdown("### 메뉴 및 구분선 목록 편집")
    st.caption(
        "`순서`를 `1-1`, `1-2`, `2-1`, `2-2`, `2-3` 형태로 수정하고 저장하면 해당 순서대로 정렬됩니다. "
        "구분선의 `프로그램명`은 `---` 또는 `---:섹션명` 형식으로 수정할 수 있으며, `on/off` 해제 시 숨겨집니다."
    )

    edited_df = st.data_editor(
        df,
        use_container_width=True,
        hide_index=True,
        num_rows="dynamic",
        column_config={
            "순서": st.column_config.TextColumn(
                "순서",
                help="예: 1-1, 1-2, 2-1, 2-2, 2-3 (구분선·그룹 기준 자동 정렬)",
                required=True,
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
            "메뉴이름": st.column_config.TextColumn(
                "메뉴이름",
                width="medium",
                disabled=True,
                help="모듈 파일의 MENU_NAME(또는 구분선 라벨) 자동 표시",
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
            sync_df = edited_df.copy()
            sync_df["메뉴이름"] = sync_df.apply(
                lambda r: _resolve_menu_display_name(str(r.get("구분", "")), str(r.get("프로그램명", ""))),
                axis=1,
            )
            _save_menu_config(sync_df)
            sync_msg = st.session_state.get("menu_update_last_sync_msg", "")
            st.success(f"메뉴 순서·구분선·표시 설정이 저장되었습니다. ({sync_msg})")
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

    if CONFIG_PATH.exists():
        config_json_bytes = CONFIG_PATH.read_text(encoding="utf-8").encode("utf-8")
    elif "menu_update_last_config_json" in st.session_state:
        config_json_bytes = st.session_state["menu_update_last_config_json"].encode("utf-8")
    else:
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
