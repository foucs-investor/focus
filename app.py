import importlib.util
import os
import traceback
import streamlit as st

st.set_page_config(
    page_title="시장 분석 대시보드",
    page_icon="📈",
    layout="wide",
    initial_sidebar_state="expanded"
)

st.markdown("""
<style>
    .sidebar-header {
        font-size: 1.1rem;
        font-weight: bold;
        color: #333333;
        margin-top: 10px;
        margin-bottom: 10px;
    }
    .future-menu-box {
        border: 2px dashed #4B6B94;
        background-color: #EBF3FA;
        border-radius: 10px;
        padding: 15px;
        text-align: center;
        color: #1F4E78;
        font-weight: bold;
        margin-top: 30px;
    }
</style>
""", unsafe_allow_html=True)


def load_modules(modules_dir="modules"):
    """modules 폴더 내 모든 .py 파일을 자동 감지하여 메뉴 모듈로 로드합니다."""
    loaded_modules = {}
    load_errors = []

    if not os.path.exists(modules_dir):
        os.makedirs(modules_dir)
        print(f"[load_modules] '{modules_dir}' 폴더를 생성했습니다.")
        return loaded_modules, load_errors

    file_list = sorted([
        f for f in os.listdir(modules_dir)
        if f.endswith(".py") and not f.startswith("__")
    ])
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
            print(f"[load_modules] ❌ 오류 발생 -> 파일명: {file_name} | 경로: {file_path} | 예외: {type(e).__name__}: {e}")
            print(err_detail)
            load_errors.append({
                "file_name": file_name,
                "file_path": file_path,
                "error": f"{type(e).__name__}: {e}",
                "traceback": err_detail,
            })

    return loaded_modules, load_errors


modules_dict, module_load_errors = load_modules()

with st.sidebar:
    st.markdown('<div class="sidebar-header">📊 시장 지표</div>', unsafe_allow_html=True)

    if modules_dict:
        menu_options = list(modules_dict.keys())
        selected_menu_name = st.radio(
            label="시장 지표 메뉴 선택",
            options=menu_options,
            index=0,
            label_visibility="collapsed"
        )
    else:
        st.warning("modules 폴더에 등록할 프로그램 파일이 없습니다.")
        selected_menu_name = None

    if module_load_errors:
        with st.expander(f"⚠️ 모듈 로드 오류 ({len(module_load_errors)}건)", expanded=True):
            for err in module_load_errors:
                st.error(f"**파일명:** `{err['file_name']}`\n\n`{err['error']}`")

    st.markdown("""
    <div class="future-menu-box">
        💡 자동 모듈 로더 가동 중<br>
        <span style="font-size:0.85rem; font-weight:normal; color:#555555;">
            (modules 폴더에 .py 파일만 추가하면 앱 수정 없이 자동 반영됩니다)
        </span>
    </div>
    """, unsafe_allow_html=True)

if module_load_errors:
    for err in module_load_errors:
        with st.expander(f"🚨 모듈 로드 실패 상세 — `{err['file_name']}` ({err['file_path']})", expanded=True):
            st.code(err["traceback"], language="python")

if selected_menu_name and selected_menu_name in modules_dict:
    modules_dict[selected_menu_name].render()
```[cite: 3]

앱을 실행했을 때 사이드바나 본문에 뜨는 오류 파일명(`file_name`)과 트레이스백을 확인하신 후, 문제가 있는 파일이 특정되면 바로 수정해 드리겠습니다.
