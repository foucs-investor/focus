from datetime import datetime, timedelta
import html
import io
import json
import os
from pathlib import Path
import re
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

import numpy as np
from openpyxl import load_workbook
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import requests
import streamlit as st
import yfinance as yf

# ==============================================================================
# 1. 메뉴명 정의 (자동 로더 인식용)
# ==============================================================================
MENU_NAME = "자료찾기_FROM_NAVER"
KST = ZoneInfo("Asia/Seoul")

FNGUIDE_URL_TEMPLATE = "https://wcomp.fnguide.com/?c_id=AA&menu_type=01&cmp_cd={code}"

# 08_company_blogs.py 공유 저장소 설정 (must_read_blogs.json)
DATA_DIR = Path(__file__).resolve().parent.parent / "data"
DATA_FILE = DATA_DIR / "company_blogs.json"
NAVIGATOR_GIST_FILENAME = "must_read_blogs.json"
GITHUB_API_BASE = "https://api.github.com"

STAGE_VISUAL_STYLE: dict[str, dict[str, str]] = {
    "1단계 (바닥/기초)": {
        "line": "#10b981",
        "fill": "rgba(16, 185, 129, 0.10)",
        "short": "1단계 (S1)",
    },
    "2단계 (상승 국면)": {
        "line": "#22c55e",
        "fill": "rgba(34, 197, 94, 0.14)",
        "short": "2단계 (S2)",
    },
    "3단계 (천장/횡보)": {
        "line": "#f59e0b",
        "fill": "rgba(245, 158, 11, 0.12)",
        "short": "3단계 (S3)",
    },
    "4단계 (하락 국면)": {
        "line": "#ef4444",
        "fill": "rgba(239, 68, 68, 0.12)",
        "short": "4단계 (S4)",
    },
    "데이터 부족": {
        "line": "#94a3b8",
        "fill": "rgba(148, 163, 184, 0.08)",
        "short": "N/A",
    },
}


# ==============================================================================
# 1-2. must_read_blogs.json (Gist / 로컬) 및 Firebase 연동
# ==============================================================================
def _get_secret_or_env(key: str, default: str = "") -> str:
    try:
        if hasattr(st, "secrets") and key in st.secrets:
            val = str(st.secrets[key]).strip()
            if val:
                return val
    except Exception:
        pass
    env_val = str(os.environ.get(key, "")).strip()
    return env_val if env_val else default


def _get_naver_credentials(
    override_id: str = "", override_secret: str = ""
) -> tuple[str, str]:
    client_id = (override_id or "").strip() or _get_secret_or_env("NAVER_CLIENT_ID", "")
    client_secret = (override_secret or "").strip() or _get_secret_or_env(
        "NAVER_CLIENT_SECRET", ""
    )
    return client_id, client_secret


def _get_gist_config() -> tuple[str, str, str]:
    token = _get_secret_or_env("NAVIGATOR_GITHUB_TOKEN", "")
    gist_id = _get_secret_or_env("NAVIGATOR_GIST_ID", "")
    filename = (
        _get_secret_or_env("NAVIGATOR_GIST_FILENAME", NAVIGATOR_GIST_FILENAME)
        or NAVIGATOR_GIST_FILENAME
    )
    return token, gist_id, filename


def _github_headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def _load_local_must_read_blogs() -> list[dict]:
    if not DATA_FILE.exists():
        return []
    try:
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, list) else []
    except Exception:
        return []


def _save_local_must_read_blogs(blogs: list[dict]) -> None:
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        with open(DATA_FILE, "w", encoding="utf-8") as f:
            json.dump(blogs, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def _parse_blogs_json_text(raw_text: str) -> list[dict]:
    parsed = json.loads(raw_text)
    if isinstance(parsed, list):
        return parsed
    if isinstance(parsed, dict) and isinstance(parsed.get("blogs"), list):
        return parsed["blogs"]
    return []


def _fetch_must_read_from_gist(
    token: str, gist_id: str, filename: str
) -> tuple[bool, list[dict]]:
    if not gist_id:
        return False, []
    headers = (
        _github_headers(token)
        if token
        else {"Accept": "application/vnd.github+json"}
    )
    try:
        resp = requests.get(
            f"{GITHUB_API_BASE}/gists/{gist_id}", headers=headers, timeout=15
        )
        if resp.status_code != 200:
            return False, []
        payload = resp.json()
        files = payload.get("files") or {}
        target_file = files.get(filename)
        if not target_file:
            for f_obj in files.values():
                if isinstance(f_obj, dict) and f_obj.get("filename") == filename:
                    target_file = f_obj
                    break
        if not target_file:
            return True, []
        content = target_file.get("content")
        if content is None and target_file.get("raw_url"):
            raw_resp = requests.get(target_file["raw_url"], timeout=15)
            raw_resp.raise_for_status()
            content = raw_resp.text
        if not content or not str(content).strip():
            return True, []
        return True, _parse_blogs_json_text(str(content))
    except Exception:
        return False, []


def _push_must_read_to_gist(
    blogs: list[dict], token: str, gist_id: str, filename: str
) -> tuple[bool, str, str]:
    if not token:
        return False, gist_id, "NAVIGATOR_GITHUB_TOKEN이 없어 로컬 백업에만 저장되었습니다."
    serialized = json.dumps(blogs, ensure_ascii=False, indent=2)
    headers = _github_headers(token)
    try:
        if gist_id:
            resp = requests.patch(
                f"{GITHUB_API_BASE}/gists/{gist_id}",
                headers=headers,
                json={"files": {filename: {"content": serialized}}},
                timeout=15,
            )
            if resp.status_code in (200, 201):
                return True, gist_id, ""
            return False, gist_id, f"Gist 업데이트 실패 (HTTP {resp.status_code})"

        create_resp = requests.post(
            f"{GITHUB_API_BASE}/gists",
            headers=headers,
            json={
                "description": "Company Interest Blogs Storage",
                "public": False,
                "files": {filename: {"content": serialized}},
            },
            timeout=15,
        )
        if create_resp.status_code in (200, 201):
            created_id = str(create_resp.json().get("id", "")).strip()
            msg = (
                f'새 Gist가 생성되었습니다 (`NAVIGATOR_GIST_ID = "{created_id}"`).'
                if created_id
                else "새 Gist가 생성되었습니다."
            )
            return True, created_id, msg
        return False, gist_id, f"Gist 생성 실패 (HTTP {create_resp.status_code})"
    except Exception as exc:
        return False, gist_id, f"Gist 저장 오류: {exc}"


def _load_must_read_blogs(force_refresh: bool = False) -> list[dict]:
    token, gist_id, filename = _get_gist_config()
    if force_refresh or "company_blogs_cache" not in st.session_state:
        if gist_id:
            ok, gist_blogs = _fetch_must_read_from_gist(token, gist_id, filename)
            if ok:
                st.session_state["company_blogs_cache"] = gist_blogs
                _save_local_must_read_blogs(gist_blogs)
            else:
                st.session_state["company_blogs_cache"] = _load_local_must_read_blogs()
        else:
            st.session_state["company_blogs_cache"] = _load_local_must_read_blogs()
    return list(st.session_state.get("company_blogs_cache") or [])


def _save_must_read_blogs(blogs: list[dict]) -> tuple[bool, str]:
    st.session_state["company_blogs_cache"] = blogs
    _save_local_must_read_blogs(blogs)
    token, gist_id, filename = _get_gist_config()
    ok, updated_id, msg = _push_must_read_to_gist(blogs, token, gist_id, filename)
    if updated_id and updated_id != gist_id:
        os.environ["NAVIGATOR_GIST_ID"] = updated_id
    return ok, msg


def _normalize_firebase_records(raw_obj) -> list[dict]:
    """Firebase RTDB / Firestore 응답을 통일된 레코드 리스트로 변환합니다."""
    records: list[dict] = []
    if isinstance(raw_obj, list):
        for idx, item in enumerate(raw_obj):
            if isinstance(item, dict):
                rec = dict(item)
                rec.setdefault("id", str(idx))
                records.append(rec)
    elif isinstance(raw_obj, dict):
        if "documents" in raw_obj and isinstance(raw_obj["documents"], list):
            for doc in raw_obj["documents"]:
                if not isinstance(doc, dict):
                    continue
                fields = doc.get("fields") or {}
                parsed_row: dict = {}
                for k, v in fields.items():
                    if isinstance(v, dict):
                        for v_type in (
                            "stringValue",
                            "integerValue",
                            "doubleValue",
                            "booleanValue",
                        ):
                            if v_type in v:
                                parsed_row[k] = v[v_type]
                                break
                doc_name = str(doc.get("name") or "")
                parsed_row.setdefault(
                    "id", doc_name.split("/")[-1] if doc_name else ""
                )
                records.append(parsed_row)
        else:
            for key, val in raw_obj.items():
                if isinstance(val, dict):
                    rec = dict(val)
                    rec.setdefault("id", str(key))
                    records.append(rec)
    return records


def _extract_project_id_from_candidates() -> str:
    for key in (
        "FIREBASE_PROJECT_ID",
        "GCP_PROJECT_ID",
        "GCLOUD_PROJECT",
        "PROJECT_ID",
    ):
        val = _get_secret_or_env(key, "")
        if val:
            return val
    bucket = _get_secret_or_env("FIREBASE_STORAGE_BUCKET", "")
    if bucket:
        return bucket.split(".")[0].strip()
    return ""


def _get_firebase_connection_info() -> tuple[list[str], str, str, str]:
    """Firebase RTDB 후보 URL, 경로, 인증 토큰, 프로젝트 ID를 반환합니다."""
    db_url = ""
    for url_key in (
        "FIREBASE_DATABASE_URL",
        "FIREBASE_DB_URL",
        "FIREBASE_RTDB_URL",
        "FIREBASE_URL",
        "DATABASE_URL",
    ):
        cand = _get_secret_or_env(url_key, "").strip().rstrip("/")
        if cand:
            db_url = cand
            break

    db_path = (
        _get_secret_or_env("FIREBASE_DB_PATH", "")
        or _get_secret_or_env("FIREBASE_COLLECTION", "")
        or _get_secret_or_env("FIREBASE_PATH", "")
        or "recommended_links"
    ).strip("/")

    auth_token = (
        _get_secret_or_env("FIREBASE_AUTH_TOKEN", "")
        or _get_secret_or_env("FIREBASE_DATABASE_SECRET", "")
        or _get_secret_or_env("FIREBASE_API_KEY", "")
    )
    project_id = _extract_project_id_from_candidates()

    rtdb_bases: list[str] = []
    if db_url:
        rtdb_bases.append(db_url)
    elif project_id:
        rtdb_bases.append(f"https://{project_id}-default-rtdb.firebaseio.com")
        rtdb_bases.append(f"https://{project_id}.firebaseio.com")

    return rtdb_bases, db_path, auth_token, project_id


def _sanitize_firebase_key(raw_key: str) -> str:
    """Firebase Realtime Database 키에 허용되지 않는 문자(.$#[]/)를 치환합니다."""
    cleaned = re.sub(r"[.$#\[\]/]", "_", str(raw_key or "").strip())
    return cleaned[:120] if cleaned else "item"


def _push_recommended_to_firebase(entries: list[dict]) -> tuple[bool, str]:
    """
    저장할 추천링크 항목들을 Firebase Realtime Database 또는 Firestore에 저장합니다.
    """
    if not entries:
        return True, ""

    rtdb_bases, db_path, auth_token, project_id = _get_firebase_connection_info()
    target_path = db_path or "recommended_links"
    params = {"auth": auth_token} if auth_token else None

    last_err = ""
    for base in rtdb_bases:
        try:
            all_ok = True
            for entry in entries:
                doc_id = _sanitize_firebase_key(
                    entry.get("id")
                    or f"{entry.get('company', '')}_{entry.get('url', '')}"
                )
                payload = {
                    "id": str(entry.get("id") or doc_id),
                    "company": str(entry.get("company") or ""),
                    "url": str(entry.get("url") or ""),
                    "title": str(entry.get("title") or ""),
                    "memo": str(entry.get("memo") or ""),
                    "created_at": str(entry.get("created_at") or ""),
                }
                put_url = f"{base}/{target_path}/{doc_id}.json"
                resp = requests.put(put_url, params=params, json=payload, timeout=10)
                if resp.status_code not in (200, 201):
                    all_ok = False
                    last_err = f"RTDB HTTP {resp.status_code}: {resp.text[:120]}"
                    break
            if all_ok:
                return (
                    True,
                    f"Firebase RTDB (`/{target_path}`)에 {len(entries)}건 저장 완료",
                )
        except Exception as exc:
            last_err = f"RTDB 오류: {exc}"

    if project_id:
        try:
            fs_params = {"key": auth_token} if auth_token else None
            all_ok = True
            for entry in entries:
                doc_id = _sanitize_firebase_key(
                    entry.get("id")
                    or f"{entry.get('company', '')}_{entry.get('url', '')}"
                )
                fs_url = (
                    f"https://firestore.googleapis.com/v1/projects/{project_id}"
                    f"/databases/(default)/documents/{target_path}/{doc_id}"
                )
                fs_body = {
                    "fields": {
                        "id": {"stringValue": str(entry.get("id") or doc_id)},
                        "company": {"stringValue": str(entry.get("company") or "")},
                        "url": {"stringValue": str(entry.get("url") or "")},
                        "title": {"stringValue": str(entry.get("title") or "")},
                        "memo": {"stringValue": str(entry.get("memo") or "")},
                        "created_at": {
                            "stringValue": str(entry.get("created_at") or "")
                        },
                    }
                }
                resp = requests.patch(
                    fs_url, params=fs_params, json=fs_body, timeout=10
                )
                if resp.status_code not in (200, 201):
                    all_ok = False
                    last_err = f"Firestore HTTP {resp.status_code}: {resp.text[:120]}"
                    break
            if all_ok:
                return (
                    True,
                    f"Firebase Firestore (`{target_path}`)에 {len(entries)}건 저장 완료",
                )
        except Exception as exc:
            last_err = f"Firestore 오류: {exc}"

    detail = f" ({last_err})" if last_err else ""
    return (
        False,
        f"Firebase 저장 실패: FIREBASE_DATABASE_URL 또는 FIREBASE_PROJECT_ID 설정/권한을 확인해 주세요.{detail}",
    )


def _fetch_firebase_recommended_links() -> tuple[bool, list[dict], str]:
    """
    Firebase Realtime Database 또는 Firestore REST API에서 추천링크 데이터를 조회합니다.
    데이터가 있는 경로를 우선 반환하며, 모든 경로가 비어 있으면 그 사실을 알립니다.
    """
    rtdb_bases, db_path, auth_token, project_id = _get_firebase_connection_info()

    path_candidates = [
        db_path,
        "recommended_links",
        "company_blogs",
        "must_read_blogs",
        "blogs",
        "recommendations",
        "",
    ]
    dedup_paths: list[str] = []
    for p in path_candidates:
        if p not in dedup_paths:
            dedup_paths.append(p)

    last_err = ""
    empty_ok_source = ""
    for base in rtdb_bases:
        for p in dedup_paths:
            endpoint = f"{base}/{p}.json" if p else f"{base}/.json"
            params = {"auth": auth_token} if auth_token else None
            try:
                resp = requests.get(endpoint, params=params, timeout=10)
                if resp.status_code == 200:
                    data = resp.json()
                    rows = _normalize_firebase_records(data)
                    src_label = f"Firebase RTDB ({p or 'root'})"
                    if rows:
                        return True, rows, src_label
                    if not empty_ok_source:
                        empty_ok_source = src_label
                else:
                    last_err = f"HTTP {resp.status_code}"
            except Exception as exc:
                last_err = str(exc)

    if project_id:
        col_candidates = [c for c in dedup_paths if c]
        for col_name in col_candidates:
            fs_url = (
                f"https://firestore.googleapis.com/v1/projects/{project_id}"
                f"/databases/(default)/documents/{col_name}"
            )
            params = {"key": auth_token} if auth_token else None
            try:
                resp = requests.get(fs_url, params=params, timeout=10)
                if resp.status_code == 200:
                    rows = _normalize_firebase_records(resp.json())
                    src_label = f"Firebase Firestore ({col_name})"
                    if rows:
                        return True, rows, src_label
                    if not empty_ok_source:
                        empty_ok_source = src_label
                else:
                    last_err = f"Firestore HTTP {resp.status_code}"
            except Exception as exc:
                last_err = str(exc)

    if empty_ok_source:
        return True, [], empty_ok_source

    detail = f" ({last_err})" if last_err else ""
    return False, [], f"Firebase 연결 정보 미확인{detail}"


def _fetch_all_recommended_sources(
    force_refresh: bool = False,
) -> tuple[list[dict], list[str]]:
    """
    Firebase(RTDB / Firestore) 및 must_read_blogs.json(Gist / 로컬)에서 추천링크를 모두 수집해
    중복을 제거한 통합 리스트와 출처 목록을 반환합니다.
    """
    sources: list[str] = []
    combined: list[dict] = []

    fb_ok, fb_rows, fb_source = _fetch_firebase_recommended_links()
    if fb_ok and fb_rows:
        sources.append(fb_source)
        for r in fb_rows:
            if isinstance(r, dict):
                row_copy = dict(r)
                row_copy.setdefault("_source", fb_source)
                combined.append(row_copy)

    blogs = _load_must_read_blogs(force_refresh=force_refresh)
    if blogs:
        sources.append("must_read_blogs.json")
        for b in blogs:
            if isinstance(b, dict):
                row_copy = dict(b)
                row_copy.setdefault("_source", "must_read_blogs.json")
                combined.append(row_copy)

    deduped: list[dict] = []
    seen_keys: set[str] = set()
    for item in combined:
        comp = str(
            item.get("company")
            or item.get("기업명")
            or item.get("keyword")
            or ""
        ).strip()
        title = str(item.get("title") or item.get("제목") or "").strip()
        url = str(
            item.get("url") or item.get("블로그링크") or item.get("link") or ""
        ).strip()
        created = str(
            item.get("created_at") or item.get("등록일시") or item.get("날짜") or ""
        ).strip()
        key = f"{comp.lower()}|{url.lower() or title.lower()}|{created}"
        if key not in seen_keys:
            seen_keys.add(key)
            deduped.append(item)

    if not sources:
        sources.append(fb_source if fb_ok else "must_read_blogs.json (비어있음)")

    return deduped, sources


def _extract_blog_root_key(raw_url: str) -> str:
    """
    블로그 URL에서 중복 체크 기준 주소를 추출합니다.
    예: 'https://blog.naver.com/consistentinvestor/224505178852'
         -> 'https://blog.naver.com/consistentinvestor/'
    """
    u = str(raw_url or "").strip()
    if not u:
        return ""
    if not u.startswith(("http://", "https://")):
        u = f"https://{u}"
    parsed = urllib.parse.urlparse(u)
    scheme = (parsed.scheme or "https").lower()
    host = parsed.netloc.lower()
    path_parts = [p for p in parsed.path.split("/") if p]

    if "blog.naver.com" in host and path_parts:
        return f"{scheme}://{host}/{path_parts[0].lower()}/"
    if "tistory.com" in host:
        return f"{scheme}://{host}/"
    if host and path_parts:
        return f"{scheme}://{host}/{path_parts[0].lower()}/"
    if host:
        return f"{scheme}://{host}/"
    return u.lower()


def _save_recommended_blogs(
    company_name: str, selected_rows: list[dict]
) -> tuple[list[str], list[str], str]:
    """
    체크된 블로그 행들을 기존 must_read_blogs.json과 비교해
    중복 주소(블로그 홈 기준)는 건너뛰고 신규 항목만 저장하며,
    Firebase(RTDB / Firestore)에도 동시에 저장합니다.
    반환: (저장된_목록, 이미_등록된_목록, 추가안내메시지)
    """
    existing_blogs = _load_must_read_blogs(force_refresh=True)
    existing_roots: set[str] = {
        _extract_blog_root_key(str(b.get("url") or ""))
        for b in existing_blogs
        if str(b.get("url") or "").strip()
    }

    added_items: list[str] = []
    duplicate_items: list[str] = []
    entries_to_push: list[dict] = []
    now_dt = datetime.now(KST)
    clean_company = (company_name or "").strip() or "미분류"

    for idx, row in enumerate(selected_rows):
        raw_url = str(row.get("블로그링크") or "").strip()
        if not raw_url:
            continue
        root_key = _extract_blog_root_key(raw_url)
        title_str = str(row.get("제목") or clean_company).strip()

        if root_key in existing_roots:
            duplicate_items.append(f"{root_key} ({title_str})")
            continue

        existing_roots.add(root_key)
        entry = {
            "id": f"{now_dt.strftime('%Y%m%d%H%M%S%f')}_{idx}",
            "company": clean_company,
            "url": raw_url,
            "title": title_str,
            "memo": "자료찾기_FROM_NAVER 추천링크",
            "created_at": now_dt.strftime("%Y-%m-%d %H:%M"),
        }
        existing_blogs.insert(0, entry)
        entries_to_push.append(entry)
        added_items.append(f"{clean_company} - {title_str} ({root_key})")

    status_parts: list[str] = []
    if entries_to_push:
        _, gist_msg = _save_must_read_blogs(existing_blogs)
        if gist_msg:
            status_parts.append(gist_msg)

        _, fb_msg = _push_recommended_to_firebase(entries_to_push)
        if fb_msg:
            status_parts.append(fb_msg)

    return added_items, duplicate_items, " · ".join(status_parts)


# ==============================================================================
# 2. 네이버 블로그 검색 함수
# ==============================================================================
def search_naver_blog(query, client_id, client_secret, display=100, start=1):
    resolved_id, resolved_secret = _get_naver_credentials(client_id, client_secret)
    if not resolved_id or not resolved_secret:
        return []

    enc_text = urllib.parse.quote(query)
    url = (
        f"https://openapi.naver.com/v1/search/blog.json"
        f"?query={enc_text}&display={display}&start={start}&sort=date"
    )

    request = urllib.request.Request(url)
    request.add_header("X-Naver-Client-Id", resolved_id)
    request.add_header("X-Naver-Client-Secret", resolved_secret)

    try:
        response = urllib.request.urlopen(request, timeout=15)
        if response.getcode() == 200:
            return json.loads(response.read().decode("utf-8")).get("items", [])
        return []
    except Exception:
        return []


def _month_windows(start_dt: datetime, end_dt: datetime) -> list[tuple[str, str]]:
    """시작일부터 종료일까지 포함된 월('YYYY.MM' 및 'YYYYMM') 목록을 최신순으로 생성합니다."""
    windows: list[tuple[str, str]] = []
    cur = datetime(end_dt.year, end_dt.month, 1)
    start_ym = datetime(start_dt.year, start_dt.month, 1)

    while cur >= start_ym:
        windows.append((cur.strftime("%Y.%m"), cur.strftime("%Y%m")))
        if cur.month == 1:
            cur = datetime(cur.year - 1, 12, 1)
        else:
            cur = datetime(cur.year, cur.month - 1, 1)

    return windows


def fetch_blog_items_across_months(
    query: str,
    client_id: str,
    client_secret: str,
    max_fetch: int,
    start_dt: datetime,
    end_dt: datetime,
    status_placeholder,
    progress_bar,
) -> list[dict]:
    """
    최근 2개월에 글이 몰려 1,000건 한도에 걸리는 현상을 줄이기 위해
    전체 최신순 수집과 월별 구간 수집을 함께 수행합니다.
    """
    resolved_id, resolved_secret = _get_naver_credentials(client_id, client_secret)
    collected: list[dict] = []
    seen_keys: set[str] = set()

    def _add_items(items: list[dict]) -> None:
        for item in items:
            link = str(item.get("link", "") or "").strip()
            title = str(item.get("title", "") or "").strip()
            pdate = str(item.get("postdate", "") or "").strip()
            key = link or f"{title}|{pdate}"
            if key not in seen_keys:
                seen_keys.add(key)
                collected.append(item)

    first_limit = min(max_fetch, 1000)
    first_pages = max(1, (first_limit + 99) // 100)
    for idx, start in enumerate(range(1, first_limit + 1, 100)):
        page_display = min(100, first_limit - start + 1)
        status_placeholder.text(
            f"전체 최신순 데이터 수집 중... ({start}~{start + page_display - 1}건)"
        )
        items = search_naver_blog(
            query, resolved_id, resolved_secret, display=page_display, start=start
        )
        if not items:
            break
        _add_items(items)
        progress_bar.progress(min(0.35, (idx + 1) / first_pages * 0.35))
        if len(items) < page_display:
            break

    months = _month_windows(start_dt, end_dt)
    total_months = max(1, len(months))
    per_month_max = min(400, max(100, max_fetch // total_months + 100))

    for m_idx, (ym_dot, _) in enumerate(months):
        status_placeholder.text(
            f"월별({ym_dot}) 블로그 데이터 보완 수집 중... ({m_idx + 1}/{total_months}개월)"
        )
        month_query = f"{query} {ym_dot}"
        for start in range(1, per_month_max + 1, 100):
            page_display = min(100, per_month_max - start + 1)
            items = search_naver_blog(
                month_query,
                resolved_id,
                resolved_secret,
                display=page_display,
                start=start,
            )
            if not items:
                break
            _add_items(items)
            if len(items) < page_display:
                break
        progress_bar.progress(0.35 + min(0.65, (m_idx + 1) / total_months * 0.65))

    return collected


def _extract_blog_key(row: pd.Series) -> str:
    """블로그 링크 또는 블로그 홈 링크에서 동일 블로그를 식별할 수 있는 키를 추출합니다."""
    for col in ("bloggerlink", "link"):
        raw = str(row.get(col, "") or "").strip()
        if not raw:
            continue
        parsed = urllib.parse.urlparse(raw)
        host = parsed.netloc.lower().replace("www.", "")
        path_parts = [p for p in parsed.path.split("/") if p]

        if "blog.naver.com" in host and path_parts:
            return f"naver:{path_parts[0].lower()}"
        if "tistory.com" in host:
            return f"tistory:{host}"
        if host and path_parts:
            return f"{host}/{path_parts[0].lower()}"
        if host:
            return host

    return str(row.get("link", ""))


def _clean_html_text(text: str) -> str:
    """HTML 태그를 제거하고 HTML 엔티티(&amp;, &quot; 등)를 원래 문자로 변환합니다."""
    if not text:
        return ""
    no_tags = re.sub(r"<.*?>", "", str(text))
    return html.unescape(no_tags).strip()


def _title_contains_keyword(title: str, keyword: str) -> bool:
    """블로그 제목에 검색 키워드가 포함되어 있는지 확인합니다."""
    if not title or not keyword:
        return False
    t_lower = title.lower()
    k_lower = keyword.lower()
    if k_lower in t_lower:
        return True
    t_nospace = re.sub(r"\s+", "", t_lower)
    k_nospace = re.sub(r"\s+", "", k_lower)
    return bool(k_nospace) and (k_nospace in t_nospace)


# ==============================================================================
# 3. 기업명 기반 주가 및 기준지수 데이터 조회 함수
# ==============================================================================
def _try_yfinance_history(
    ticker: str, start_date: datetime, end_date: datetime
) -> pd.DataFrame:
    """주어진 티커로 yfinance 일별 종가, 거래량 및 50일/150일/200일 이동평균선 데이터를 조회합니다."""
    try:
        one_year_start = end_date - timedelta(days=365)
        effective_start = min(start_date, one_year_start)
        lookback_start = effective_start - timedelta(days=460)

        hist = yf.Ticker(ticker).history(
            start=lookback_start.strftime("%Y-%m-%d"),
            end=(end_date + timedelta(days=1)).strftime("%Y-%m-%d"),
            auto_adjust=True,
        )
        if hist is None or hist.empty or "Close" not in hist.columns:
            return pd.DataFrame()

        cols_to_use = ["Close"]
        if "Volume" in hist.columns:
            cols_to_use.append("Volume")

        df_stock = hist[cols_to_use].dropna(subset=["Close"]).reset_index()
        if "Volume" not in df_stock.columns:
            df_stock["Volume"] = 0.0
        else:
            df_stock["Volume"] = pd.to_numeric(
                df_stock["Volume"], errors="coerce"
            ).fillna(0.0)

        df_stock["Close"] = pd.to_numeric(df_stock["Close"], errors="coerce")
        df_stock = df_stock.dropna(subset=["Close"])

        date_col = df_stock.columns[0]
        df_stock["Date"] = pd.to_datetime(df_stock[date_col]).dt.strftime("%Y-%m-%d")
        df_stock = (
            df_stock.groupby("Date", as_index=False)
            .agg({"Close": "last", "Volume": "last"})
            .sort_values("Date")
            .reset_index(drop=True)
        )
        df_stock["MA50"] = df_stock["Close"].rolling(window=50, min_periods=10).mean()
        df_stock["MA150"] = df_stock["Close"].rolling(window=150, min_periods=30).mean()
        df_stock["MA200"] = df_stock["Close"].rolling(window=200, min_periods=40).mean()

        start_str = effective_start.strftime("%Y-%m-%d")
        end_str = end_date.strftime("%Y-%m-%d")
        df_stock = df_stock[
            (df_stock["Date"] >= start_str) & (df_stock["Date"] <= end_str)
        ].reset_index(drop=True)

        return df_stock[["Date", "Close", "Volume", "MA50", "MA150", "MA200"]]
    except Exception:
        return pd.DataFrame()


def _fetch_benchmark_close(
    ticker: str, start_date: datetime, end_date: datetime
) -> pd.Series:
    """Mansfield RS 계산용 기준지수(^KS11 / ^KQ11) 일별 종가 시리즈를 조회합니다."""
    try:
        one_year_start = end_date - timedelta(days=365)
        effective_start = min(start_date, one_year_start)
        lookback_start = effective_start - timedelta(days=520)

        hist = yf.Ticker(ticker).history(
            start=lookback_start.strftime("%Y-%m-%d"),
            end=(end_date + timedelta(days=1)).strftime("%Y-%m-%d"),
            auto_adjust=True,
        )
        if hist is None or hist.empty or "Close" not in hist.columns:
            return pd.Series(dtype=float)

        df_idx = hist[["Close"]].dropna(subset=["Close"]).reset_index()
        date_col = df_idx.columns[0]
        df_idx["Date"] = pd.to_datetime(df_idx[date_col]).dt.strftime("%Y-%m-%d")
        df_idx["Close"] = pd.to_numeric(df_idx["Close"], errors="coerce")
        df_idx = (
            df_idx.dropna(subset=["Close"])
            .groupby("Date", as_index=False)["Close"]
            .last()
            .sort_values("Date")
        )
        dt_index = pd.to_datetime(df_idx["Date"])
        return pd.Series(df_idx["Close"].to_numpy(dtype=float), index=dt_index)
    except Exception:
        return pd.Series(dtype=float)


def resolve_korean_ticker(
    company_name: str, manual_ticker: str = ""
) -> tuple[list[str], str, str, str]:
    """
    기업명 또는 수동 입력 티커로부터 yfinance 티커 후보 목록, 종목명, 6자리 종목코드, 시장구분을 반환합니다.
    반환값: (candidates, resolved_name, code_6digit, market_label)
    """
    manual = manual_ticker.strip().upper()
    if manual:
        m_code = re.search(r"(\d{6})", manual)
        code_6 = m_code.group(1) if m_code else ""
        mkt = "KOSDAQ" if manual.endswith(".KQ") else "KOSPI"
        if manual.endswith((".KS", ".KQ")):
            return [manual], manual, code_6, mkt
        if re.fullmatch(r"\d{6}", manual):
            return [f"{manual}.KS", f"{manual}.KQ"], manual, manual, mkt
        return [manual], manual, code_6, mkt

    query = company_name.strip()
    if not query:
        return [], "", "", "KOSPI"

    if re.fullmatch(r"\d{6}", query):
        return [f"{query}.KS", f"{query}.KQ"], query, query, "KOSPI"

    upper_q = query.upper()
    if upper_q.endswith((".KS", ".KQ")):
        m_code = re.search(r"(\d{6})", upper_q)
        mkt = "KOSDAQ" if upper_q.endswith(".KQ") else "KOSPI"
        return [upper_q], upper_q, (m_code.group(1) if m_code else ""), mkt

    candidates: list[str] = []
    resolved_name = query
    found_code = ""
    market_label = "KOSPI"
    try:
        ac_url = (
            "https://ac.stock.naver.com/ac"
            f"?q={urllib.parse.quote(query)}&target=stock"
        )
        req = urllib.request.Request(
            ac_url,
            headers={
                "User-Agent": "Mozilla/5.0",
                "Referer": "https://finance.naver.com/",
            },
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
            items = payload.get("items", [])
            for item in items:
                code = str(item.get("code", "")).strip()
                market = str(item.get("market", "")).upper()
                name = str(item.get("name", "")).strip()
                if re.fullmatch(r"\d{6}", code):
                    found_code = code
                    if name and resolved_name == query:
                        resolved_name = name
                    is_kq = "KOSDAQ" in market
                    market_label = "KOSDAQ" if is_kq else "KOSPI"
                    suffix = ".KQ" if is_kq else ".KS"
                    alt_suffix = ".KS" if suffix == ".KQ" else ".KQ"
                    for t in (f"{code}{suffix}", f"{code}{alt_suffix}"):
                        if t not in candidates:
                            candidates.append(t)
                    if candidates:
                        break
    except Exception:
        pass

    if not candidates:
        try:
            yf_url = (
                "https://query2.finance.yahoo.com/v1/finance/search"
                f"?q={urllib.parse.quote(query)}&quotesCount=5&newsCount=0"
            )
            req = urllib.request.Request(
                yf_url, headers={"User-Agent": "Mozilla/5.0"}
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                for q_item in data.get("quotes", []):
                    sym = str(q_item.get("symbol", "")).strip()
                    if sym.endswith((".KS", ".KQ")) and sym not in candidates:
                        candidates.append(sym)
                        market_label = "KOSDAQ" if sym.endswith(".KQ") else "KOSPI"
                        m_code = re.search(r"(\d{6})", sym)
                        if m_code and not found_code:
                            found_code = m_code.group(1)
                        resolved_name = (
                            q_item.get("shortname")
                            or q_item.get("longname")
                            or query
                        )
                        break
        except Exception:
            pass

    return candidates, resolved_name, found_code, market_label


def fetch_stock_history(
    company_name: str,
    start_date: datetime,
    end_date: datetime,
    manual_ticker: str = "",
) -> tuple[pd.DataFrame, str | None, str, str, str]:
    """
    검색 기간 및 최근 1년 차트용 일별 주가(종가, 거래량 및 이동평균선)와 시장정보를 가져옵니다.
    반환값: (df_stock, ticker, resolved_name, code_6digit, market_label)
    """
    candidates, resolved_name, code_6, market_label = resolve_korean_ticker(
        company_name, manual_ticker=manual_ticker
    )
    for ticker in candidates:
        df_stock = _try_yfinance_history(ticker, start_date, end_date)
        if not df_stock.empty:
            resolved_mkt = (
                "KOSDAQ"
                if str(ticker).endswith(".KQ")
                else ("KOSPI" if str(ticker).endswith(".KS") else market_label)
            )
            return df_stock, ticker, resolved_name, code_6, resolved_mkt

    fallback_ticker = candidates[0] if candidates else None
    return pd.DataFrame(), fallback_ticker, resolved_name, code_6, market_label


def build_external_links(
    keyword: str, resolved_name: str, code_6: str
) -> tuple[str, str]:
    """
    기업명만으로 Google 뉴스(최근 1주) 검색 URL을 생성하고,
    종목코드가 있으면 FnGuide URL을 생성합니다.
    """
    company_query = (resolved_name or keyword).strip()
    google_url = (
        "https://www.google.com/search?q="
        f"{urllib.parse.quote(company_query)}"
        "&newwindow=1&tbm=nws&tbs=qdr:w"
    )
    if code_6 and re.fullmatch(r"\d{6}", code_6):
        fnguide_url = FNGUIDE_URL_TEMPLATE.format(code=code_6)
    else:
        fnguide_url = "https://wcomp.fnguide.com/?c_id=AA&menu_type=01"
    return google_url, fnguide_url


# ==============================================================================
# 4. 단계 분류 · 구간 블록 · Mansfield RS · 최근 돌파 감지 로직
# ==============================================================================
def _compute_mansfield_rs(s_series: pd.Series, bench_series: pd.Series) -> pd.Series:
    """종목 주가 대비 기준지수 상대강도(Mansfield RS, %)를 계산합니다."""
    s_clean = pd.to_numeric(s_series, errors="coerce").ffill().bfill()
    if bench_series is None or bench_series.empty:
        return pd.Series(0.0, index=s_series.index, dtype=float)

    b_clean = pd.to_numeric(bench_series, errors="coerce").ffill().bfill()
    bench_aligned = b_clean.reindex(s_series.index).ffill().bfill()

    rs_ratio = s_clean / bench_aligned.replace(0.0, np.nan)
    rs_ratio = rs_ratio.replace([np.inf, -np.inf], np.nan).ffill().bfill()

    rs_ma = rs_ratio.rolling(window=252, min_periods=40).mean()
    mrs = ((rs_ratio / rs_ma.replace(0.0, np.nan)) - 1.0) * 100.0
    mrs = (
        mrs.replace([np.inf, -np.inf], np.nan)
        .interpolate(method="linear", limit_direction="both")
        .fillna(0.0)
    )
    return mrs


def _compute_vol_ratio_4w(vol_s: pd.Series) -> pd.Series:
    """각 봉 거래량의 직전 4주(20거래일 기준, 없으면 직전 4봉) 평균 거래량 대비 배수를 계산합니다."""
    v_clean = pd.to_numeric(vol_s, errors="coerce").fillna(0.0)
    win_20 = v_clean.shift(1).rolling(window=20, min_periods=5).mean()
    win_4 = v_clean.shift(1).rolling(window=4, min_periods=1).mean()
    avg_prior = win_20.combine_first(win_4)
    ratio = np.where(avg_prior > 0, v_clean / avg_prior, 0.0)
    return pd.Series(ratio, index=v_clean.index, dtype=float)


def _classify_stage_sequence(
    price_s: pd.Series, ma_s: pd.Series, slope_lookback: int = 20
) -> list[str]:
    stages: list[str] = []
    closes = price_s.to_numpy(dtype=float)
    mas = ma_s.to_numpy(dtype=float)
    prev_trend: str | None = None

    for i in range(len(price_s)):
        c_val = closes[i]
        m_val = mas[i]
        prev_idx = max(0, i - slope_lookback)
        prev_m = mas[prev_idx]

        if (
            not (np.isfinite(c_val) and np.isfinite(m_val) and np.isfinite(prev_m))
            or m_val <= 0
        ):
            stages.append("데이터 부족")
            continue

        ma_slope_pct = ((m_val - prev_m) / prev_m * 100.0) if prev_m > 0 else 0.0

        if c_val >= m_val and ma_slope_pct > 0.15:
            stage = "2단계 (상승 국면)"
            prev_trend = "2단계"
        elif c_val < m_val and ma_slope_pct < -0.15:
            stage = "4단계 (하락 국면)"
            prev_trend = "4단계"
        else:
            if prev_trend == "2단계":
                stage = "3단계 (천장/횡보)"
            elif prev_trend == "4단계":
                stage = "1단계 (바닥/기초)"
            else:
                stage = "3단계 (천장/횡보)" if c_val >= m_val else "1단계 (바닥/기초)"

        stages.append(stage)

    return stages


def _build_stage_blocks(index_dt: pd.DatetimeIndex, stages: list[str]) -> list[dict]:
    blocks: list[dict] = []
    if len(index_dt) == 0 or not stages:
        return blocks

    start_idx = 0
    cur_stage = stages[0]
    for i in range(1, len(stages)):
        if stages[i] != cur_stage:
            blocks.append(
                {
                    "stage": cur_stage,
                    "start_idx": start_idx,
                    "end_idx": i - 1,
                    "start_date": index_dt[start_idx],
                    "end_date": index_dt[i - 1],
                }
            )
            start_idx = i
            cur_stage = stages[i]

    blocks.append(
        {
            "stage": cur_stage,
            "start_idx": start_idx,
            "end_idx": len(stages) - 1,
            "start_date": index_dt[start_idx],
            "end_date": index_dt[len(stages) - 1],
        }
    )
    return blocks


def _find_most_recent_breakout(
    price_s: pd.Series,
    ma_s: pd.Series,
    vol_ratio_s: pd.Series,
    mrs_s: pd.Series,
    vol_mult: float = 2.0,
) -> dict:
    n = len(price_s)
    curr_ratio_last = (
        float(vol_ratio_s.iloc[-1]) if n > 0 and not vol_ratio_s.empty else 0.0
    )
    curr_mrs_last = float(mrs_s.iloc[-1]) if n > 0 and not mrs_s.empty else 0.0

    if n < 2:
        return {
            "has_recent_breakout": False,
            "latest_breakout_dt": None,
            "latest_breakout_date_str": None,
            "latest_breakout_price": None,
            "breakout_vol_ratio": float(curr_ratio_last),
            "breakout_rs": float(curr_mrs_last),
            "breakout_summary_text": "",
            "curr_vol_ratio_4w": float(curr_ratio_last),
            "curr_rs": float(curr_mrs_last),
        }

    for pos in range(n - 1, 0, -1):
        curr_close = float(price_s.iloc[pos])
        prev_close = float(price_s.iloc[pos - 1])
        curr_ma = float(ma_s.iloc[pos]) if pd.notna(ma_s.iloc[pos]) else np.nan
        prev_ma = float(ma_s.iloc[pos - 1]) if pd.notna(ma_s.iloc[pos - 1]) else np.nan

        crossed = bool(
            np.isfinite(curr_ma)
            and np.isfinite(prev_ma)
            and prev_close <= prev_ma
            and curr_close >= curr_ma
        )
        if not crossed:
            continue

        ratio_val = float(vol_ratio_s.iloc[pos]) if pos < len(vol_ratio_s) else 0.0
        mrs_val = float(mrs_s.iloc[pos]) if pos < len(mrs_s) else 0.0

        if ratio_val >= vol_mult:
            dt_obj = pd.Timestamp(price_s.index[pos])
            date_str = dt_obj.strftime("%Y-%m-%d")
            summary_label = f"최근돌파: {date_str}, {ratio_val:.2f}배, RS {mrs_val:+.2f}%"
            return {
                "has_recent_breakout": True,
                "latest_breakout_dt": dt_obj,
                "latest_breakout_date_str": date_str,
                "latest_breakout_price": curr_close,
                "breakout_vol_ratio": float(ratio_val),
                "breakout_rs": float(mrs_val),
                "breakout_summary_text": summary_label,
                "curr_vol_ratio_4w": float(curr_ratio_last),
                "curr_rs": float(curr_mrs_last),
            }

    return {
        "has_recent_breakout": False,
        "latest_breakout_dt": None,
        "latest_breakout_date_str": None,
        "latest_breakout_price": None,
        "breakout_vol_ratio": float(curr_ratio_last),
        "breakout_rs": float(curr_mrs_last),
        "breakout_summary_text": "",
        "curr_vol_ratio_4w": float(curr_ratio_last),
        "curr_rs": float(curr_mrs_last),
    }


# ==============================================================================
# 5. 엑셀 파일 생성 (하이퍼링크 적용)
# ==============================================================================
def create_excel_with_hyperlinks(df, sheet_name="블로그글"):
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name=sheet_name)

    output.seek(0)
    wb = load_workbook(output)
    ws = wb[sheet_name]

    header = {cell.value: cell.column for cell in ws[1] if cell.value}
    link_col_name = "블로그링크"

    if link_col_name in header:
        col_idx = header[link_col_name]
        for row_idx in range(2, ws.max_row + 1):
            cell = ws.cell(row=row_idx, column=col_idx)
            url = cell.value
            if url and str(url).startswith("http"):
                cell.hyperlink = url
                cell.style = "Hyperlink"

    excel_data = io.BytesIO()
    wb.save(excel_data)
    excel_data.seek(0)
    return excel_data


# ==============================================================================
# 6. 차트 생성
# ==============================================================================
def build_price_and_blog_chart(
    result_df: pd.DataFrame,
    df_stock: pd.DataFrame,
    bench_series: pd.Series,
    bench_label: str,
    keyword: str,
    ticker: str | None,
    start_date: datetime,
    end_date: datetime,
) -> tuple[go.Figure, dict]:
    price_start_dt = pd.Timestamp(end_date) - timedelta(days=365)
    price_end_dt = pd.Timestamp(end_date)
    all_dates_idx = pd.date_range(
        start=price_start_dt.normalize(), end=price_end_dt.normalize(), freq="D"
    )
    base_df = pd.DataFrame({"Date": all_dates_idx.strftime("%Y-%m-%d")})

    blog_counts = (
        result_df.groupby("날짜")
        .size()
        .reset_index(name="블로그건수")
        .rename(columns={"날짜": "Date"})
    )
    blog_merged = pd.merge(base_df, blog_counts, on="Date", how="left")
    blog_merged["블로그건수"] = blog_merged["블로그건수"].fillna(0).astype(int)
    blog_merged["dt"] = pd.to_datetime(blog_merged["Date"])

    has_stock = not df_stock.empty and "Close" in df_stock.columns
    brk_info: dict = {
        "has_recent_breakout": False,
        "latest_breakout_dt": None,
        "latest_breakout_date_str": None,
        "latest_breakout_price": None,
        "breakout_vol_ratio": 0.0,
        "breakout_rs": 0.0,
        "breakout_summary_text": "",
        "curr_vol_ratio_4w": 0.0,
        "curr_rs": 0.0,
        "ref_ma_label": "150일선",
        "bench_label": bench_label,
    }

    top_title = (
        f"주가 차트 ({ticker} · 주가 / 이동평균선 / 주가 단계)"
        if (has_stock and ticker)
        else "주가 차트 (주가 / 이동평균선 / 주가 단계)"
    )

    fig = make_subplots(
        rows=4,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.085,
        row_heights=[0.42, 0.18, 0.18, 0.22],
        subplot_titles=(
            top_title,
            "거래량 (최근 4주 평균 대비 배수)",
            f"Mansfield RS (vs {bench_label}, %)",
            "블로그 검색량",
        ),
    )

    mrs_y_min, mrs_y_max = -15.0, 15.0

    if has_stock:
        stock_cols = [
            c
            for c in ["Date", "Close", "Volume", "MA50", "MA150", "MA200"]
            if c in df_stock.columns
        ]
        stock_win = df_stock[stock_cols].copy()
        stock_win = (
            stock_win[
                (stock_win["Date"] >= price_start_dt.strftime("%Y-%m-%d"))
                & (stock_win["Date"] <= price_end_dt.strftime("%Y-%m-%d"))
            ]
            .sort_values("Date")
            .reset_index(drop=True)
        )

        if not stock_win.empty:
            s_dt_idx = pd.to_datetime(stock_win["Date"])
            s_close = pd.Series(
                stock_win["Close"].to_numpy(dtype=float), index=s_dt_idx
            )
            s_vol = (
                pd.Series(stock_win["Volume"].to_numpy(dtype=float), index=s_dt_idx)
                if "Volume" in stock_win.columns
                else pd.Series(0.0, index=s_dt_idx)
            )
            s_vol_ratio_4w = _compute_vol_ratio_4w(s_vol)

            full_dt_idx = pd.to_datetime(df_stock["Date"])
            full_close_s = pd.Series(
                df_stock["Close"].to_numpy(dtype=float), index=full_dt_idx
            )
            full_mrs_s = _compute_mansfield_rs(full_close_s, bench_series)
            s_mrs = full_mrs_s.reindex(s_dt_idx).ffill().bfill().fillna(0.0)

            if "MA150" in stock_win.columns and stock_win["MA150"].notna().any():
                s_stage_ma = pd.Series(
                    stock_win["MA150"].to_numpy(dtype=float), index=s_dt_idx
                )
            elif "MA50" in stock_win.columns and stock_win["MA50"].notna().any():
                s_stage_ma = pd.Series(
                    stock_win["MA50"].to_numpy(dtype=float), index=s_dt_idx
                )
            else:
                s_stage_ma = s_close.rolling(window=20, min_periods=5).mean()

            stages = _classify_stage_sequence(s_close, s_stage_ma, slope_lookback=20)
            stage_series = pd.Series(stages, index=s_dt_idx, dtype=str)
            stage_blocks = _build_stage_blocks(s_dt_idx, stages)

            for blk in stage_blocks:
                st_lbl = blk["stage"]
                style = STAGE_VISUAL_STYLE.get(
                    st_lbl, STAGE_VISUAL_STYLE["데이터 부족"]
                )
                x0 = blk["start_date"]
                x1 = blk["end_date"]
                span_bars = blk["end_idx"] - blk["start_idx"] + 1
                fig.add_vrect(
                    x0=x0,
                    x1=x1,
                    fillcolor=style["fill"],
                    line_width=0,
                    layer="below",
                    row=1,
                    col=1,
                )
                if span_bars >= 20:
                    mid_dt = x0 + (x1 - x0) / 2
                    fig.add_annotation(
                        x=mid_dt,
                        y=1.0,
                        yref="y domain",
                        text=style["short"],
                        showarrow=False,
                        yshift=5,
                        font=dict(size=9, color=style["line"]),
                    )

            seen_stages: set[str] = set()
            for blk in stage_blocks:
                s_i = blk["start_idx"]
                e_i = min(len(s_close) - 1, blk["end_idx"] + 1)
                seg_slice = s_close.iloc[s_i : e_i + 1]
                if seg_slice.empty:
                    continue
                st_lbl = blk["stage"]
                style = STAGE_VISUAL_STYLE.get(
                    st_lbl, STAGE_VISUAL_STYLE["데이터 부족"]
                )
                show_leg = st_lbl not in seen_stages
                seen_stages.add(st_lbl)
                seg_stages = stage_series.iloc[s_i : e_i + 1].tolist()
                fig.add_trace(
                    go.Scatter(
                        x=seg_slice.index,
                        y=seg_slice.values,
                        mode="lines",
                        name=st_lbl,
                        legendgroup=st_lbl,
                        showlegend=show_leg,
                        line=dict(color=style["line"], width=2.2),
                        customdata=seg_stages,
                        hovertemplate=(
                            "날짜: %{x|%Y-%m-%d}<br>"
                            "주가: %{y:,.0f}원<br>"
                            "단계: %{customdata}<extra></extra>"
                        ),
                    ),
                    row=1,
                    col=1,
                )

            for col_name, line_lbl, line_col, dash_pat in [
                ("MA150", "150일선", "#f97316", "dash"),
                ("MA50", "50일선", "#38bdf8", "dot"),
                ("MA200", "200일선", "#a855f7", "dashdot"),
            ]:
                if col_name in stock_win.columns and stock_win[col_name].notna().any():
                    s_m = pd.Series(
                        stock_win[col_name].to_numpy(dtype=float), index=s_dt_idx
                    )
                    fig.add_trace(
                        go.Scatter(
                            x=s_m.index,
                            y=s_m.values,
                            mode="lines",
                            name=line_lbl,
                            line=dict(color=line_col, width=1.6, dash=dash_pat),
                            hovertemplate=f"날짜: %{{x|%Y-%m-%d}}<br>{line_lbl}: %{{y:,.0f}}원<extra></extra>",
                        ),
                        row=1,
                        col=1,
                    )

            for ma_col, ma_lbl in [
                ("MA150", "150일선"),
                ("MA50", "50일선"),
                ("MA200", "200일선"),
            ]:
                if ma_col in stock_win.columns and stock_win[ma_col].notna().any():
                    s_cand_ma = pd.Series(
                        stock_win[ma_col].to_numpy(dtype=float), index=s_dt_idx
                    )
                    found = _find_most_recent_breakout(
                        s_close, s_cand_ma, s_vol_ratio_4w, s_mrs, vol_mult=2.0
                    )
                    if found["has_recent_breakout"]:
                        brk_info = {
                            **found,
                            "ref_ma_label": ma_lbl,
                            "bench_label": bench_label,
                        }
                        break
                    brk_info["curr_vol_ratio_4w"] = found["curr_vol_ratio_4w"]
                    brk_info["curr_rs"] = found["curr_rs"]
                    brk_info["ref_ma_label"] = ma_lbl

            if (
                brk_info["has_recent_breakout"]
                and brk_info["latest_breakout_dt"] is not None
            ):
                brk_dt_val = pd.Timestamp(
                    brk_info["latest_breakout_dt"]
                ).to_pydatetime()
                brk_px_val = float(brk_info["latest_breakout_price"])
                brk_d_str = str(brk_info["latest_breakout_date_str"])
                brk_mult_val = float(brk_info["breakout_vol_ratio"])
                brk_rs_val = float(brk_info["breakout_rs"])
                brk_badge_text = (
                    f"최근돌파: {brk_d_str}, {brk_mult_val:.2f}배, RS {brk_rs_val:+.2f}%"
                )

                fig.add_trace(
                    go.Scatter(
                        x=[brk_dt_val],
                        y=[brk_px_val],
                        mode="markers",
                        name=brk_badge_text,
                        marker=dict(
                            symbol="triangle-up",
                            size=13,
                            color="#facc15",
                            line=dict(color="#0f172a", width=1.3),
                        ),
                        hovertemplate=(
                            f"{brk_badge_text}<br>"
                            "돌파 주가: %{y:,.0f}원"
                            "<extra></extra>"
                        ),
                    ),
                    row=1,
                    col=1,
                )
                for xref_name, yref_name in [
                    ("x", "y domain"),
                    ("x2", "y2 domain"),
                    ("x3", "y3 domain"),
                    ("x4", "y4 domain"),
                ]:
                    fig.add_shape(
                        type="line",
                        x0=brk_dt_val,
                        x1=brk_dt_val,
                        y0=0,
                        y1=1,
                        xref=xref_name,
                        yref=yref_name,
                        line=dict(color="#facc15", width=1.2, dash="dot"),
                        opacity=0.82,
                        layer="above",
                    )
                fig.add_annotation(
                    x=0.015,
                    y=0.94,
                    xref="x domain",
                    yref="y domain",
                    text=f"<b>{brk_badge_text}</b>",
                    showarrow=False,
                    xanchor="left",
                    yanchor="top",
                    bgcolor="#f59e0b",
                    bordercolor="#fef08a",
                    borderwidth=1,
                    borderpad=3,
                    font=dict(size=10, color="#0f172a"),
                )

            close_arr = s_close.to_numpy(dtype=float)
            prev_close_arr = np.roll(close_arr, 1)
            prev_close_arr[0] = close_arr[0] if len(close_arr) > 0 else 0.0
            vol_colors = [
                "#22c55e" if c >= p else "#ef4444"
                for c, p in zip(close_arr, prev_close_arr)
            ]
            vol_ratio_arr = s_vol_ratio_4w.to_numpy(dtype=float)

            fig.add_trace(
                go.Bar(
                    x=s_vol.index,
                    y=s_vol.to_numpy(dtype=float),
                    name="거래량 (4주평균비)",
                    marker=dict(color=vol_colors, opacity=0.75),
                    customdata=vol_ratio_arr,
                    hovertemplate=(
                        "날짜: %{x|%Y-%m-%d}<br>"
                        "거래량: %{y:,.0f}주<br>"
                        "최근 4주 평균 대비: %{customdata:.2f}배<extra></extra>"
                    ),
                ),
                row=2,
                col=1,
            )

            mrs_arr = s_mrs.to_numpy(dtype=float)
            mrs_finite = mrs_arr[np.isfinite(mrs_arr)]
            if mrs_finite.size > 0:
                abs_b = max(
                    abs(float(np.min(mrs_finite))),
                    abs(float(np.max(mrs_finite))),
                    5.0,
                )
                mrs_y_min = -abs_b * 1.15
                mrs_y_max = abs_b * 1.15
                fig.add_hrect(
                    y0=0.0,
                    y1=mrs_y_max,
                    fillcolor="rgba(16, 185, 129, 0.08)",
                    line_width=0,
                    row=3,
                    col=1,
                )
                fig.add_hrect(
                    y0=mrs_y_min,
                    y1=0.0,
                    fillcolor="rgba(239, 68, 68, 0.08)",
                    line_width=0,
                    row=3,
                    col=1,
                )
                fig.add_hline(
                    y=0.0,
                    line=dict(color="#38bdf8", width=1.1, dash="solid"),
                    row=3,
                    col=1,
                )

            fig.add_trace(
                go.Scatter(
                    x=s_mrs.index,
                    y=mrs_arr,
                    mode="lines",
                    name=f"Mansfield RS ({bench_label})",
                    line=dict(color="#eab308", width=2.0),
                    hovertemplate=(
                        "날짜: %{x|%Y-%m-%d}<br>"
                        f"Mansfield RS ({bench_label}): " + "%{y:+.2f}%<extra></extra>"
                    ),
                ),
                row=3,
                col=1,
            )

    fig.add_trace(
        go.Bar(
            x=blog_merged["dt"],
            y=blog_merged["블로그건수"],
            name="블로그 검색량 (건)",
            marker=dict(color="#22c55e"),
            hovertemplate="날짜: %{x|%Y-%m-%d}<br>블로그 검색량: %{y}건<extra></extra>",
        ),
        row=4,
        col=1,
    )

    for ann in fig.layout.annotations:
        if ann.text and ann.text.startswith(
            ("주가 차트", "거래량", "Mansfield RS", "블로그 검색량")
        ):
            ann.font.size = 11
            ann.font.color = "#e2e8f0"

    fig.update_layout(
        title=dict(
            text=f"<b>📈 {keyword} — 주가 · 거래량(4주비) · Mansfield RS · 블로그 검색량</b>",
            font=dict(size=14.5, color="#f8fafc"),
            x=0.01,
            y=0.988,
        ),
        template="plotly_dark",
        paper_bgcolor="#0b1120",
        plot_bgcolor="#0f172a",
        height=880,
        margin=dict(l=60, r=20, t=125, b=55),
        hovermode="x unified",
        legend=dict(
            orientation="h",
            yanchor="bottom",
            y=1.055,
            xanchor="left",
            x=0.0,
            font=dict(size=9.5),
            bgcolor="rgba(15, 23, 42, 0.75)",
        ),
    )

    for r_idx in (1, 2, 3):
        fig.update_xaxes(
            type="date",
            range=[price_start_dt, price_end_dt],
            showgrid=True,
            gridcolor="rgba(148, 163, 184, 0.12)",
            tickfont=dict(size=9.5),
            row=r_idx,
            col=1,
        )

    fig.update_xaxes(
        type="date",
        range=[price_start_dt, price_end_dt],
        title=dict(text="날짜 (YYYY-MM-DD)", font=dict(size=10.5)),
        tickformat="%Y-%m-%d",
        tickangle=-25,
        showgrid=True,
        gridcolor="rgba(148, 163, 184, 0.12)",
        tickfont=dict(size=9.5),
        row=4,
        col=1,
    )

    fig.update_yaxes(
        title=dict(text="주가 (원)", font=dict(size=10.5)),
        tickformat=",",
        tickfont=dict(size=9.5),
        showgrid=True,
        gridcolor="rgba(148, 163, 184, 0.14)",
        row=1,
        col=1,
    )
    fig.update_yaxes(
        title=dict(text="거래량 (주)", font=dict(size=10.5)),
        tickformat=",",
        tickfont=dict(size=9),
        showgrid=True,
        gridcolor="rgba(148, 163, 184, 0.14)",
        row=2,
        col=1,
    )
    fig.update_yaxes(
        title=dict(text="RS (%)", font=dict(size=10.5, color="#facc15")),
        ticksuffix="%",
        tickformat=".1f",
        autorange=False,
        range=[mrs_y_min, mrs_y_max],
        tickfont=dict(size=9, color="#facc15"),
        showgrid=True,
        gridcolor="rgba(148, 163, 184, 0.14)",
        row=3,
        col=1,
    )

    max_cnt = max(int(blog_merged["블로그건수"].max()), 1)
    fig.update_yaxes(
        title=dict(text="검색량 (건)", font=dict(size=10.5)),
        tickfont=dict(size=9.5),
        range=[0, max_cnt * 1.25],
        dtick=max(1, max_cnt // 4),
        showgrid=True,
        gridcolor="rgba(148, 163, 184, 0.14)",
        row=4,
        col=1,
    )

    return fig, brk_info


# ==============================================================================
# 6-2. 결과 하단 탭 (현재 검색 기업 저장 내용 / 전체 추천링크 기업명 오름차순)
# ==============================================================================
def _format_links_dataframe(
    records: list[dict], sort_company_asc: bool = False
) -> pd.DataFrame:
    """추천링크/저장 레코드를 표 형태로 변환하고 필요 시 기업명 기준 오름차순 정렬합니다."""
    rows: list[dict] = []
    for item in records:
        if not isinstance(item, dict):
            continue
        company = str(
            item.get("company")
            or item.get("기업명")
            or item.get("keyword")
            or "미분류"
        ).strip()
        title = str(item.get("title") or item.get("제목") or company).strip()
        url = str(
            item.get("url") or item.get("블로그링크") or item.get("link") or ""
        ).strip()
        memo = str(item.get("memo") or item.get("메모") or "").strip()
        created_at = str(
            item.get("created_at")
            or item.get("등록일시")
            or item.get("날짜")
            or ""
        ).strip()
        source = str(item.get("_source") or item.get("출처") or "").strip()

        rows.append(
            {
                "기업명": company,
                "제목": title,
                "블로그링크": url,
                "메모": memo,
                "등록일시": created_at,
                "저장소": source,
            }
        )

    cols = ["기업명", "제목", "블로그링크", "메모", "등록일시", "저장소"]
    df_out = pd.DataFrame(rows, columns=cols)
    if sort_company_asc and not df_out.empty:
        df_out = df_out.sort_values(
            by=["기업명", "등록일시", "제목"],
            ascending=[True, False, True],
            kind="mergesort",
        ).reset_index(drop=True)
    return df_out


def _render_bottom_tabs(search_state: dict) -> None:
    """
    현재 결과 아래에 2개 탭을 렌더링합니다.
    - 탭1: 현재 검색중인 기업들 중 저장된 내용
    - 탭2: 추천링크 전체 (기업명 기준 오름차순 정렬)
    """
    st.markdown("---")
    tab1, tab2 = st.tabs(
        [
            "🔥 현재 검색 기업 (저장 내용)",
            "📌 추천링크 전체 (기업명 오름차순)",
        ]
    )

    active_companies: list[str] = []
    for cand in (search_state.get("clean_kw"), search_state.get("resolved_name")):
        c_str = str(cand or "").strip()
        if c_str and c_str not in active_companies:
            active_companies.append(c_str)
    for hist_c in st.session_state.get("naver_searched_companies", []):
        h_str = str(hist_c or "").strip()
        if h_str and h_str not in active_companies:
            active_companies.append(h_str)

    all_records, source_list = _fetch_all_recommended_sources(force_refresh=False)
    all_df = _format_links_dataframe(all_records, sort_company_asc=True)

    with tab1:
        st.caption(
            f"대상 기업: `{', '.join(active_companies) if active_companies else '-'}` · "
            f"조회 소스: `{', '.join(source_list)}`"
        )

        if all_df.empty:
            st.info("저장된 추천링크 데이터가 없습니다.")
        else:
            lower_targets = {c.lower() for c in active_companies}
            nospace_targets = {
                re.sub(r"\s+", "", c.lower()) for c in active_companies
            }

            def _matches_active(comp_val: str) -> bool:
                c_low = str(comp_val or "").strip().lower()
                c_ns = re.sub(r"\s+", "", c_low)
                if not c_low:
                    return False
                return (
                    c_low in lower_targets
                    or c_ns in nospace_targets
                    or any(
                        t in c_low or c_low in t
                        for t in lower_targets
                        if len(t) >= 2
                    )
                )

            matched_df = all_df[all_df["기업명"].apply(_matches_active)].reset_index(
                drop=True
            )
            if matched_df.empty:
                st.info(
                    f"현재 검색 중인 기업({', '.join(active_companies)})에 해당하는 저장 항목이 없습니다."
                )
            else:
                st.success(f"총 **{len(matched_df)}건**의 저장 항목을 찾았습니다.")
                st.dataframe(
                    matched_df,
                    use_container_width=True,
                    hide_index=True,
                    column_config={
                        "기업명": st.column_config.TextColumn("기업명", width="medium"),
                        "제목": st.column_config.TextColumn("제목", width="large"),
                        "블로그링크": st.column_config.LinkColumn(
                            "블로그링크", display_text="링크 이동"
                        ),
                        "메모": st.column_config.TextColumn("메모", width="medium"),
                        "등록일시": st.column_config.TextColumn("등록일시", width="medium"),
                        "저장소": st.column_config.TextColumn("저장소", width="medium"),
                    },
                )

    with tab2:
        st.caption("저장된 추천링크 전체 목록입니다. (기업명 기준 오름차순 정렬)")
        if all_df.empty:
            st.info(
                "등록된 추천링크가 아직 없습니다. 검색 결과에서 '추천링크'를 체크하고 저장해 보세요."
            )
        else:
            st.success(f"전체 추천링크 **{len(all_df)}건** (기업명 오름차순)")
            st.dataframe(
                all_df,
                use_container_width=True,
                hide_index=True,
                column_config={
                    "기업명": st.column_config.TextColumn("기업명", width="medium"),
                    "제목": st.column_config.TextColumn("제목", width="large"),
                    "블로그링크": st.column_config.LinkColumn(
                        "블로그링크", display_text="링크 이동"
                    ),
                    "메모": st.column_config.TextColumn("메모", width="medium"),
                    "등록일시": st.column_config.TextColumn("등록일시", width="medium"),
                    "저장소": st.column_config.TextColumn("저장소", width="medium"),
                },
            )


def _render_search_results_section(search_state: dict) -> None:
    """검색 결과 목록(추천링크 체크박스 포함) 및 주가/블로그 차트를 렌더링합니다."""
    clean_kw: str = search_state["clean_kw"]
    result_df: pd.DataFrame = search_state["result_df"]
    df_stock: pd.DataFrame = search_state["df_stock"]
    bench_series: pd.Series = search_state["bench_series"]
    bench_label: str = search_state["bench_label"]
    ticker: str | None = search_state["ticker"]
    resolved_name: str = search_state["resolved_name"]
    code_6: str = search_state["code_6"]
    cutoff_dt: datetime = search_state["cutoff_dt"]
    now_kst: datetime = search_state["now_kst"]
    start_str: str = search_state["start_str"]
    end_str: str = search_state["end_str"]
    filter_info: str = search_state["filter_info"]

    st.success(
        f"🎉 총 **{len(result_df)}건**의 블로그 글을 수집했습니다!{filter_info}"
    )

    if "naver_rec_feedback" in st.session_state:
        fb = st.session_state.pop("naver_rec_feedback")
        for msg in fb.get("added", []):
            st.success(f"✅ `must_read_blogs.json` 저장 완료: {msg}")
        for dup in fb.get("duplicates", []):
            st.warning(f"⚠️ 이미 등록된 블로그 주소입니다(등록 생략): {dup}")
        if fb.get("extra_msg"):
            st.info(fb["extra_msg"])

    google_url, fnguide_url = build_external_links(clean_kw, resolved_name, code_6)

    act_col1, act_col2, act_col3 = st.columns([1.4, 1.0, 1.0])
    excel_bytes = create_excel_with_hyperlinks(result_df)
    today_str = now_kst.strftime("%Y%m%d")
    safe_kw = re.sub(r'[\/\\:*?"<>|]', "_", clean_kw)
    download_filename = f"{safe_kw}_블로그글_{today_str}.xlsx"

    with act_col1:
        st.download_button(
            label="📥 클릭 가능한 엑셀 파일 다운로드 (.xlsx)",
            data=excel_bytes,
            file_name=download_filename,
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            type="primary",
            use_container_width=True,
        )
    with act_col2:
        st.link_button(
            label="🌐 Google 뉴스 (1주)",
            url=google_url,
            use_container_width=True,
        )
    with act_col3:
        st.link_button(
            label="📑 FnGuide 기업정보",
            url=fnguide_url,
            use_container_width=True,
        )

    st.markdown("---")

    left_col, right_col = st.columns([1.12, 1.08], gap="medium")

    with left_col:
        st.subheader(f"📋 수집 결과 목록 ({len(result_df)}건)")
        st.caption(
            f"조회 기간: {start_str} ~ {end_str} · `추천링크` 체크 후 저장하면 "
            f"`must_read_blogs.json` 및 Firebase에 기업명(`{resolved_name or clean_kw}`)과 블로그 주소가 저장됩니다."
        )

        editor_df = result_df.copy()
        editor_df.insert(3, "추천링크", False)
        editor_key = f"naver_result_editor_{search_state['search_id']}"

        edited_df = st.data_editor(
            editor_df,
            height=520,
            hide_index=True,
            use_container_width=True,
            disabled=["날짜", "제목", "블로그링크"],
            column_config={
                "날짜": st.column_config.TextColumn("날짜", width="small"),
                "제목": st.column_config.TextColumn("제목", width="large"),
                "블로그링크": st.column_config.LinkColumn(
                    "블로그링크", display_text="링크 이동"
                ),
                "추천링크": st.column_config.CheckboxColumn(
                    "추천링크",
                    help="체크한 항목을 must_read_blogs.json 및 Firebase에 저장합니다.",
                    default=False,
                    width="small",
                ),
            },
            key=editor_key,
        )

        if st.button(
            "💾 체크한 추천링크 저장 (must_read_blogs.json + Firebase)",
            type="primary",
            use_container_width=True,
            key=f"save_rec_blogs_btn_{search_state['search_id']}",
        ):
            checked_rows = edited_df[edited_df["추천링크"] == True].to_dict(
                orient="records"
            )
            if not checked_rows:
                st.info("추천링크로 저장할 항목을 먼저 체크해 주세요.")
            else:
                target_company = (resolved_name or clean_kw).strip()
                added, duplicates, extra_msg = _save_recommended_blogs(
                    company_name=target_company,
                    selected_rows=checked_rows,
                )
                st.session_state["naver_rec_feedback"] = {
                    "added": added,
                    "duplicates": duplicates,
                    "extra_msg": extra_msg,
                }
                st.rerun()

    with right_col:
        st.subheader("📊 주가 차트 · 거래량 · Mansfield RS · 블로그 검색량")
        fig, brk_info = build_price_and_blog_chart(
            result_df=result_df,
            df_stock=df_stock,
            bench_series=bench_series,
            bench_label=bench_label,
            keyword=clean_kw,
            ticker=ticker,
            start_date=cutoff_dt,
            end_date=now_kst,
        )

        if df_stock.empty:
            st.warning(
                f"'{clean_kw}'의 주가 시세를 가져오지 못해 블로그 검색량만 표시합니다. "
                "상단 '종목코드 직접 지정'에 6자리 종목코드(예: 259960)를 입력해 다시 검색해 보세요."
            )
        else:
            one_yr_start_str = (now_kst - timedelta(days=365)).strftime(
                "%Y-%m-%d"
            )
            code_badge = f" · 코드 `{code_6}`" if code_6 else ""
            vol_4w_str = f"4주평균비 {brk_info.get('curr_vol_ratio_4w', 0.0):.2f}배"
            rs_now_str = f"RS {brk_info.get('curr_rs', 0.0):+.2f}%"
            brk_summary = (
                f" | {brk_info['breakout_summary_text']}"
                if brk_info.get("has_recent_breakout")
                and brk_info.get("breakout_summary_text")
                else " | 최근돌파: -"
            )
            st.caption(
                f"{resolved_name} ({ticker}){code_badge} · {one_yr_start_str}~{end_str} | "
                f"{vol_4w_str} · {rs_now_str}{brk_summary}"
            )

        st.plotly_chart(fig, use_container_width=True)

    _render_bottom_tabs(search_state)


# ==============================================================================
# 7. Streamlit 화면 렌더링
# ==============================================================================
def render():
    st.title("🔍 네이버 블로그 제목 키워드 검색기")
    st.markdown(
        "네이버 블로그에서 검색 키워드가 **제목에 포함된 글**만 필터링해 최근 작성일 순으로 확인하고, "
        "**최근 1년 주가 차트(주가·이평선·주가 단계·돌파)·거래량(4주 평균 배수)·Mansfield RS·블로그 검색량**을 함께 비교합니다."
    )

    secret_client_id, secret_client_secret = _get_naver_credentials()
    missing_naver = [
        name
        for name, val in [
            ("NAVER_CLIENT_ID", secret_client_id),
            ("NAVER_CLIENT_SECRET", secret_client_secret),
        ]
        if not val
    ]
    if missing_naver:
        st.warning(
            "App settings → Secrets에서 미등록된 네이버 키: "
            + ", ".join(f"`{k}`" for k in missing_naver)
        )

    with st.expander("🔑 네이버 API 키 설정 (Secrets 우선)", expanded=False):
        col_api1, col_api2 = st.columns(2)
        with col_api1:
            client_id_input = st.text_input(
                "Client ID (임시 오버라이드)",
                value="",
                placeholder="Secrets: NAVER_CLIENT_ID",
                type="password",
            )
        with col_api2:
            client_secret_input = st.text_input(
                "Client Secret (임시 오버라이드)",
                value="",
                placeholder="Secrets: NAVER_CLIENT_SECRET",
                type="password",
            )

    client_id, client_secret = _get_naver_credentials(
        client_id_input, client_secret_input
    )

    st.subheader("📌 검색 옵션")

    sample_keywords = [
        "인바디",
        "아이센스",
        "넥스트바이오메디컬",
        "세나테크놀로지",
        "티앤엘",
        "크래프톤",
        "에프앤가이드",
        "씨어스",
        "NI스틸",
        "에스티팜",
        "HK이노엔",
        "글로벌텍스프리",
        "인텔리안테크",
        "디케이티",
        "파마리서치",
    ]
    st.markdown(
        "**💡 추천 예시 키워드:** "
        + ", ".join([f"`{k}`" for k in sample_keywords[:8]])
    )

    col_input1, col_input2, col_input3 = st.columns([2.4, 1.0, 1.2])

    with col_input1:
        keyword = st.text_input(
            "검색 키워드 (기업명) 입력",
            placeholder="예: 티앤엘, 크래프톤, 파마리서치",
        )

    with col_input2:
        months_filter = st.selectbox(
            "검색 기간",
            options=[3, 6, 12, 24],
            index=1,
            format_func=lambda x: f"최근 {x}개월",
        )

    with col_input3:
        max_fetch = int(
            st.number_input(
                "최대 수집 건수",
                min_value=100,
                max_value=1000,
                value=1000,
                step=100,
                help="기본값은 1,000건이며 100~1,000건 범위에서 직접 수정할 수 있습니다.",
            )
        )

    col_opt1, col_opt2, col_opt3 = st.columns([1.8, 1.8, 1.2])
    with col_opt1:
        include_words_input = st.text_input(
            "✅ 포함할 단어 (쉼표로 구분, 입력 시 해당 단어 포함 글만 추출)",
            placeholder="예: 실적, 수주, 수출, 공시, 리포트",
            help="입력한 단어 중 하나라도 포함된 글만 필터링합니다. 비워두면 모든 글을 대상으로 합니다.",
        )
    with col_opt2:
        exclude_words_input = st.text_input(
            "🚫 제외할 단어 (쉼표로 구분하여 여러 개 입력 가능)",
            placeholder="예: 채용, 후기, 이벤트, 할인, 부고",
        )
    with col_opt3:
        manual_ticker = st.text_input(
            "📈 종목코드 직접 지정 (선택)",
            placeholder="예: 259960 또는 259960.KS",
            help="기업명 자동 검색이 안 될 때 6자리 종목코드나 .KS/.KQ 티커를 직접 입력하세요.",
        )

    col_chk1, col_chk2, col_chk3, col_chk4 = st.columns([1.1, 1.1, 1.2, 1.2])
    with col_chk1:
        include_in_desc = st.checkbox(
            "본문 요약에도 포함 단어 적용",
            value=False,
            help="체크 시 제목뿐 아니라 본문 요약(description)에 포함 단어가 들어간 글도 함께 추출합니다.",
        )
    with col_chk2:
        exclude_in_desc = st.checkbox(
            "본문 요약에도 제외 단어 적용",
            value=False,
            help="체크 시 제목뿐 아니라 네이버 검색 결과의 본문 요약(description)에 제외 단어가 포함된 글도 제외합니다.",
        )
    with col_chk3:
        only_latest_per_blog = st.checkbox(
            "동일 블로그 최신글 1건만 표시",
            value=True,
            help="기본값으로 활성화되어 있으며, 같은 블로그에서 작성된 글 중 가장 최신 글 1건만 수집 결과 목록에 남깁니다.",
        )
    with col_chk4:
        only_single_mention = st.checkbox(
            "복수 종목 나열 제목 일부 제외",
            value=False,
            help="체크 시 파이프(|) 등으로 여러 종목이 나열된 일부 제목을 제외합니다.",
        )

    if st.button("🚀 블로그 검색 시작", use_container_width=True, type="primary"):
        clean_kw = keyword.strip()
        if not clean_kw:
            st.warning("⚠️ 검색할 키워드를 입력해 주세요.")
            return

        if not client_id or not client_secret:
            st.error(
                "⚠️ App settings → Secrets에 `NAVER_CLIENT_ID`, `NAVER_CLIENT_SECRET`를 등록하거나 임시 오버라이드에 입력해 주세요."
            )
            return

        now_kst = datetime.now(KST).replace(tzinfo=None)
        cutoff_ts = pd.Timestamp(now_kst) - pd.DateOffset(months=months_filter)
        cutoff_dt = cutoff_ts.to_pydatetime()

        start_str = cutoff_ts.strftime("%Y-%m-%d")
        end_str = now_kst.strftime("%Y-%m-%d")

        st.info(
            f"📅 **조회 기간:** `{start_str}` ~ `{end_str}` (최근 {months_filter}개월, KST 기준)"
        )

        status_text = st.empty()
        progress_bar = st.progress(0)

        blog_items = fetch_blog_items_across_months(
            query=clean_kw,
            client_id=client_id,
            client_secret=client_secret,
            max_fetch=max_fetch,
            start_dt=cutoff_dt,
            end_dt=now_kst,
            status_placeholder=status_text,
            progress_bar=progress_bar,
        )

        status_text.empty()
        progress_bar.empty()

        if not blog_items:
            st.warning(
                f"조회 기간(`{start_str}` ~ `{end_str}`) 내에 검색된 블로그 글이 없습니다."
            )
            return

        df = pd.DataFrame(blog_items)

        if "link" in df.columns:
            df = df.drop_duplicates(subset=["link"], keep="first")

        df["postDate"] = pd.to_datetime(
            df["postdate"], format="%Y%m%d", errors="coerce"
        )
        df = df.dropna(subset=["postDate"])

        if df.empty:
            st.warning("날짜 파싱이 가능한 글이 없습니다.")
            return

        end_cutoff_ts = pd.Timestamp(now_kst.strftime("%Y-%m-%d"))
        df = df[(df["postDate"] >= cutoff_ts) & (df["postDate"] <= end_cutoff_ts)]

        if df.empty:
            st.warning(
                f"조회 기간(`{start_str}` ~ `{end_str}`) 내 작성된 블로그 글이 없습니다."
            )
            return

        df["clean_title"] = df["title"].apply(_clean_html_text)
        df["clean_desc"] = df.get(
            "description", pd.Series("", index=df.index)
        ).apply(_clean_html_text)

        df = df[
            df["clean_title"].apply(lambda t: _title_contains_keyword(t, clean_kw))
        ]

        include_list = [
            w.strip() for w in include_words_input.split(",") if w.strip()
        ]
        if include_list:
            include_pattern = "|".join(re.escape(w) for w in include_list)
            title_match = df["clean_title"].str.contains(
                include_pattern, case=False, na=False, regex=True
            )
            if include_in_desc:
                desc_match = df["clean_desc"].str.contains(
                    include_pattern, case=False, na=False, regex=True
                )
                df = df[title_match | desc_match]
            else:
                df = df[title_match]

        exclude_list = [
            w.strip() for w in exclude_words_input.split(",") if w.strip()
        ]
        if exclude_list:
            exclude_pattern = "|".join(re.escape(w) for w in exclude_list)
            df = df[
                ~df["clean_title"].str.contains(
                    exclude_pattern, case=False, na=False, regex=True
                )
            ]
            if exclude_in_desc:
                df = df[
                    ~df["clean_desc"].str.contains(
                        exclude_pattern, case=False, na=False, regex=True
                    )
                ]

        if only_single_mention:
            multi_list_pattern = re.compile(r"\s*[|]\s*")
            df = df[
                ~df["clean_title"].str.contains(multi_list_pattern, na=False)
            ]

        if df.empty:
            st.warning(
                f"조회 기간(`{start_str}` ~ `{end_str}`) 내 검색 조건에 일치하는 결과가 없습니다."
            )
            return

        df = df.sort_values("postDate", ascending=False)
        if only_latest_per_blog:
            df["_blog_key"] = df.apply(_extract_blog_key, axis=1)
            df = df.drop_duplicates(subset=["_blog_key"], keep="first")

        result_df = df[["postDate", "clean_title", "link"]].copy()
        result_df["postDate"] = result_df["postDate"].dt.strftime("%Y-%m-%d")
        result_df.rename(
            columns={
                "postDate": "날짜",
                "clean_title": "제목",
                "link": "블로그링크",
            },
            inplace=True,
        )

        with st.spinner(f"'{clean_kw}' 주가 및 기준지수 데이터를 조회하는 중입니다..."):
            df_stock, ticker, resolved_name, code_6, market_label = fetch_stock_history(
                clean_kw, cutoff_dt, now_kst, manual_ticker=manual_ticker
            )
            bench_ticker = "^KQ11" if market_label == "KOSDAQ" else "^KS11"
            bench_label = "KOSDAQ" if market_label == "KOSDAQ" else "KOSPI"
            bench_series = (
                _fetch_benchmark_close(bench_ticker, cutoff_dt, now_kst)
                if not df_stock.empty
                else pd.Series(dtype=float)
            )

        filter_notes = [f"기간: {start_str}~{end_str}", "제목 키워드 일치"]
        if include_list:
            filter_notes.append(f"포함 단어: {', '.join(include_list)}")
        if exclude_list:
            filter_notes.append(f"제외 단어: {', '.join(exclude_list)}")
        if only_latest_per_blog:
            filter_notes.append("블로그별 최신 1건")
        filter_info = f" ({' · '.join(filter_notes)})"

        hist_companies = list(st.session_state.get("naver_searched_companies") or [])
        for c_item in (clean_kw, resolved_name):
            c_clean = str(c_item or "").strip()
            if c_clean and c_clean not in hist_companies:
                hist_companies.insert(0, c_clean)
        st.session_state["naver_searched_companies"] = hist_companies[:20]

        st.session_state["naver_search_state"] = {
            "search_id": datetime.now(KST).strftime("%Y%m%d%H%M%S%f"),
            "clean_kw": clean_kw,
            "result_df": result_df.reset_index(drop=True),
            "df_stock": df_stock,
            "bench_series": bench_series,
            "bench_label": bench_label,
            "ticker": ticker,
            "resolved_name": resolved_name,
            "code_6": code_6,
            "cutoff_dt": cutoff_dt,
            "now_kst": now_kst,
            "start_str": start_str,
            "end_str": end_str,
            "filter_info": filter_info,
        }

    if "naver_search_state" in st.session_state:
        _render_search_results_section(st.session_state["naver_search_state"])


if __name__ == "__main__":
    st.set_page_config(page_title=MENU_NAME, layout="wide")
    render()
