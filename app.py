# app.py
import importlib.util
import os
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
        margin-bottom: 6px;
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
        margin-top: 8px;
        font-size: 0.78rem;
        line-height: 1.2;
    }
    div[data-testid="stSidebar"] [data-testid="stVerticalBlock"] {
        gap: 0.14rem !important;
    }
    /* 메뉴 버튼을 컴팩트한 높이 및 좌측 정렬로 지정 */
    div[data-testid="stSidebar"] .stButton > button {
        display: flex !important;
        justify-content: flex-start !important;
        align-items: center !important;
        text-align: left !important;
        width: 100% !important;
        padding: 0.14rem 0.5rem !important;
        min-height: 1.0rem !important;
        height: auto !important;
        line-height: 1.1 !important;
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
        line-height: 1.1 !important;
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


def load_modules(modules_dir: str = "modules") -> tuple[dict, list[dict]]:
    """modules 폴더 내 모든 .py 파일을 파일명 순으로 자동 감지하여 메뉴 모듈로 로드합니다."""
    loaded_modules = {}
    load_errors = []

    if not os.path.exists(modules_dir):
        os.makedirs(modules_dir)
        return loaded_modules, load_errors

    # 프로그램 파일명 기준(대소문자 구분 없이) 정렬
    file_list = sorted(
        [f for f in os.listdir(modules_dir) if f.endswith(".py") and not f.startswith("__")],
        key=lambda x: x.casefold(),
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


modules_dict, module_load_errors = load_modules()

# load_modules()에서 파일명 순으로 로드된 순서 그대로 유지
menu_names = list(modules_dict.keys())

if "selected_menu_name" not in st.session_state or st.session_state["selected_menu_name"] not in modules_dict:
    st.session_state["selected_menu_name"] = menu_names[0] if menu_names else None

with st.sidebar:
    st.markdown('<div class="sidebar-header">📊 시장 지표</div>', unsafe_allow_html=True)

    if menu_names:
        for idx, menu_name in enumerate(menu_names):
            is_selected = st.session_state.get("selected_menu_name") == menu_name
            prefix = "● " if is_selected else "▪ "
            if st.button(
                f"{prefix}{menu_name}",
                key=f"run_menu_{idx}_{menu_name}",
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
