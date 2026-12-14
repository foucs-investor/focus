import os
import requests
import streamlit as st


def _get_secret_or_env(key: str) -> str:
    try:
        if key in st.secrets and st.secrets[key]:
            return str(st.secrets[key]).strip()
        for sec_val in st.secrets.values():
            if hasattr(sec_val, "get") and sec_val.get(key):
                return str(sec_val.get(key)).strip()
    except Exception:
        pass
    return str(os.environ.get(key) or "").strip()


def _build_firebase_url(path: str, default_path: str = "app_data") -> str:
    db_url = _get_secret_or_env("FIREBASE_DB_URL").rstrip("/")
    clean_path = (path or default_path).strip("/")
    auth_token = _get_secret_or_env("FIREBASE_AUTH_TOKEN")
    if not db_url or not clean_path:
        return ""
    url = f"{db_url}/{clean_path}.json"
    if auth_token:
        sep = "&" if "?" in url else "?"
        url = f"{url}{sep}auth={auth_token}"
    return url


def is_firebase_configured() -> bool:
    return bool(_get_secret_or_env("FIREBASE_DB_URL"))


def load_from_firebase(path: str, default=None):
    """지정한 Firebase 경로에서 데이터를 읽어옵니다. (list, dict 등 그대로 반환)"""
    url = _build_firebase_url(path)
    if not url:
        return None
    try:
        resp = requests.get(url, timeout=10)
        resp.raise_for_status()
        data = resp.json()
        return default if data is None else data
    except Exception:
        return None


def save_to_firebase(path: str, payload) -> tuple[bool, str]:
    """지정한 Firebase 경로에 JSON 직렬화 가능한 데이터를 저장합니다."""
    url = _build_firebase_url(path)
    if not url:
        return False, "FIREBASE_DB_URL 미설정"
    try:
        resp = requests.put(url, json=payload, timeout=10)
        resp.raise_for_status()
        return True, f"Firebase ({path}) 영구 저장 완료"
    except Exception as e:
        return False, f"Firebase 저장 실패 ({path}): {e}"