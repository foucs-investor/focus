# modules/navigator.py
from datetime import datetime, timedelta
import html
from io import BytesIO
import json
import os
from pathlib import Path
import re
import urllib.parse
from urllib.parse import quote_plus
import urllib.request
from zoneinfo import ZoneInfo

import numpy as np
import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import requests
import streamlit as st
import yfinance as yf

from firebase_store import is_firebase_configured, load_from_firebase, save_to_firebase

# 사이드바 라디오 버튼에 표시될 메뉴명
MENU_NAME = "navigator"
FIREBASE_NODE_PATH = "navigator_tags"
FIREBASE_BLOG_LINKS_PATH = "recommended_links"
KST = ZoneInfo("Asia/Seoul")
FNGUIDE_URL_TEMPLATE = "https://wcomp.fnguide.com/?c_id=AA&menu_type=01&cmp_cd={code}"

# 로컬 캐시/폴백 저장 경로
DATA_DIR = Path(__file__).resolve().parent.parent / "data"
STORAGE_FILE = DATA_DIR / "navigator_tags.json"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Referer": "https://m.stock.naver.com/",
}

STAGE_SORT_ORDER: dict[str, int] = {
    "1단계 (바닥/기초)": 1,
    "2단계 (상승 국면)": 2,
    "3단계 (천장/횡보)": 3,
    "4단계 (하락 국면)": 4,
    "데이터 부족": 99,
}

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

FALLBACK_KR_STOCKS: list[dict[str, str]] = [
    {"Code": "005930", "Name": "삼성전자", "Market": "KOSPI"},
    {"Code": "000660", "Name": "SK하이닉스", "Market": "KOSPI"},
    {"Code": "373220", "Name": "LG에너지솔루션", "Market": "KOSPI"},
    {"Code": "207940", "Name": "삼성바이오로직스", "Market": "KOSPI"},
    {"Code": "005380", "Name": "현대차", "Market": "KOSPI"},
    {"Code": "000270", "Name": "기아", "Market": "KOSPI"},
    {"Code": "068270", "Name": "셀트리온", "Market": "KOSPI"},
    {"Code": "035420", "Name": "NAVER", "Market": "KOSPI"},
    {"Code": "035720", "Name": "카카오", "Market": "KOSPI"},
    {"Code": "012450", "Name": "한화에어로스페이스", "Market": "KOSPI"},
    {"Code": "042660", "Name": "한화오션", "Market": "KOSPI"},
    {"Code": "009540", "Name": "HD한국조선해양", "Market": "KOSPI"},
    {"Code": "267260", "Name": "HD현대일렉트릭", "Market": "KOSPI"},
    {"Code": "042700", "Name": "한미반도체", "Market": "KOSPI"},
    {"Code": "007660", "Name": "이수페타시스", "Market": "KOSPI"},
    {"Code": "222800", "Name": "심텍", "Market": "KOSDAQ"},
    {"Code": "353200", "Name": "대덕전자", "Market": "KOSPI"},
    {"Code": "196170", "Name": "알테오젠", "Market": "KOSDAQ"},
    {"Code": "277810", "Name": "레인보우로보틱스", "Market": "KOSDAQ"},
    {"Code": "058470", "Name": "리노공업", "Market": "KOSDAQ"},
    {"Code": "039030", "Name": "이오테크닉스", "Market": "KOSDAQ"},
]


# ==============================================================================
# Firebase 영구 저장소 & 로컬 JSON 캐시 로드/세이브
# ==============================================================================
def _ensure_storage_dir() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)


def _normalize_record_list(raw_list: list) -> list[dict]:
    cleaned: list[dict] = []
    for item in raw_list:
        if not isinstance(item, dict):
            continue
        code = str(item.get("code", "")).strip()
        name = str(item.get("name", "")).strip()
        if not (code or name):
            continue
        tags = item.get("tags", [])
        if isinstance(tags, str):
            tags = _parse_multi_items(tags)
        tag_descs = item.get("tag_descriptions", [])
        if isinstance(tag_descs, str):
            tag_descs = _parse_multiline_items(tag_descs)

        wishlists_val = str(
            item.get("wishlists")
            or item.get("WishLists")
            or item.get("wishlist")
            or item.get("industry")
            or ""
        ).strip()
        bm_val = str(
            item.get("bm")
            or item.get("business_model")
            or item.get("BM")
            or ""
        ).strip()
        value_chain_val = str(
            item.get("value_chain")
            or item.get("valueChain")
            or item.get("밸류체인")
            or ""
        ).strip()
        spike_val = str(
            item.get("spike_reason")
            or item.get("price_driver")
            or item.get("주요가격 급등락 원인")
            or ""
        ).strip()

        cleaned.append({
            "id": str(item.get("id") or f"{code}_{name}"),
            "code": code,
            "name": name,
            "market": str(item.get("market") or "KRX").strip(),
            "wishlists": wishlists_val,
            "industry": wishlists_val,
            "tags": [str(t).strip() for t in tags if str(t).strip()],
            "tag_descriptions": [str(d).strip() for d in tag_descs if str(d).strip()],
            "schedule": str(item.get("schedule") or "").strip(),
            "idea": str(item.get("idea") or "").strip(),
            "bm": bm_val,
            "value_chain": value_chain_val,
            "spike_reason": spike_val,
            "peers": str(item.get("peers") or "").strip(),
            "updated_at": str(item.get("updated_at") or ""),
        })
    return cleaned


def _load_records() -> tuple[list[dict], str]:
    _ensure_storage_dir()
    firebase_ready = is_firebase_configured()

    if firebase_ready:
        remote_raw = load_from_firebase(FIREBASE_NODE_PATH, default=[])
        if isinstance(remote_raw, dict):
            remote_raw = [v for v in remote_raw.values() if isinstance(v, dict)]
        if isinstance(remote_raw, list):
            cleaned_remote = _normalize_record_list(remote_raw)
            try:
                STORAGE_FILE.write_text(
                    json.dumps(cleaned_remote, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
            except Exception:
                pass
            return cleaned_remote, f"Firebase 클라우드 동기화 활성 ({FIREBASE_NODE_PATH})"

    if STORAGE_FILE.exists():
        try:
            raw = json.loads(STORAGE_FILE.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                status = (
                    "로컬 저장소 (Firebase 미설정 - 재실행 시 초기화 주의)"
                    if not firebase_ready
                    else "로컬 캐시 (Firebase 연결 확인 필요)"
                )
                return _normalize_record_list(raw), status
        except Exception:
            pass

    status = (
        "로컬 저장소 (Firebase 미설정 - 재실행 시 초기화 주의)"
        if not firebase_ready
        else f"Firebase 클라우드 연결됨 ({FIREBASE_NODE_PATH} · 빈 데이터)"
    )
    return [], status


def _save_records(records: list[dict]) -> str:
    _ensure_storage_dir()
    payload = json.dumps(records, ensure_ascii=False, indent=2)
    try:
        STORAGE_FILE.write_text(payload, encoding="utf-8")
    except Exception:
        pass

    if not is_firebase_configured():
        return "로컬 저장소만 반영됨 (FIREBASE_DB_URL 미설정)"

    ok, msg = save_to_firebase(FIREBASE_NODE_PATH, records)
    return msg if ok else f"로컬 저장 완료 / {msg}"


BLOG_LINKS_CACHE_FILE = DATA_DIR / "recommended_links.json"


def _normalize_blog_links_map(raw: object) -> dict[str, list[dict]]:
    if not isinstance(raw, dict):
        return {}
    out: dict[str, list[dict]] = {}
    for comp_key, items in raw.items():
        k = str(comp_key or "").strip()
        if not k:
            continue
        if isinstance(items, dict):
            items_list = [v for v in items.values() if isinstance(v, dict)]
        elif isinstance(items, list):
            items_list = [v for v in items if isinstance(v, dict)]
        else:
            items_list = []
        cleaned: list[dict] = []
        seen_u: set[str] = set()
        for it in items_list:
            u = str(it.get("url") or it.get("블로그링크") or it.get("link") or "").strip()
            if not u or u in seen_u:
                continue
            seen_u.add(u)
            cleaned.append({
                "date": str(it.get("date") or it.get("날짜") or "").strip(),
                "title": str(it.get("title") or it.get("제목") or "").strip(),
                "url": u,
                "code": str(it.get("code") or "").strip(),
                "name": str(it.get("name") or "").strip(),
                "saved_at": str(it.get("saved_at") or "").strip(),
            })
        out[k] = cleaned
    return out


def _load_saved_blog_links() -> dict[str, list[dict]]:
    _ensure_storage_dir()
    if is_firebase_configured():
        remote_raw = load_from_firebase(FIREBASE_BLOG_LINKS_PATH, default={})
        cleaned = _normalize_blog_links_map(remote_raw)
        try:
            BLOG_LINKS_CACHE_FILE.write_text(
                json.dumps(cleaned, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception:
            pass
        return cleaned

    if BLOG_LINKS_CACHE_FILE.exists():
        try:
            raw = json.loads(BLOG_LINKS_CACHE_FILE.read_text(encoding="utf-8"))
            return _normalize_blog_links_map(raw)
        except Exception:
            pass
    return {}


def _load_company_blog_links_from_firebase(code: str, name: str) -> list[dict]:
    """Firebase 노드(recommended_links)에서 해당 기업의 저장된 블로그 링크 목록을 조회"""
    c_key = str(code or "").strip()
    n_key = str(name or "").strip()
    keys_to_check = [k for k in (c_key, n_key) if k]
    if not keys_to_check:
        return []

    raw_map: object = {}
    if is_firebase_configured():
        raw_map = load_from_firebase(FIREBASE_BLOG_LINKS_PATH, default={})
    elif BLOG_LINKS_CACHE_FILE.exists():
        try:
            raw_map = json.loads(BLOG_LINKS_CACHE_FILE.read_text(encoding="utf-8"))
        except Exception:
            raw_map = {}

    normalized = _normalize_blog_links_map(raw_map)
    merged: list[dict] = []
    seen_u: set[str] = set()

    for k in keys_to_check:
        for it in normalized.get(k, []):
            u = str(it.get("url") or "").strip()
            if u and u not in seen_u:
                seen_u.add(u)
                merged.append(it)

    # 기존에 키가 다르게 저장된 항목도 code/name 기준으로 보완
    for map_k, items in normalized.items():
        for it in items:
            it_code = str(it.get("code") or "").strip()
            it_name = str(it.get("name") or "").strip()
            if (c_key and it_code == c_key) or (n_key and it_name == n_key):
                u = str(it.get("url") or "").strip()
                if u and u not in seen_u:
                    seen_u.add(u)
                    merged.append(it)

    merged.sort(key=lambda x: (str(x.get("date") or ""), str(x.get("saved_at") or "")), reverse=True)
    return merged


def _make_saved_link_id(now_kst: datetime, idx: int = 0) -> str:
    base = now_kst.strftime("%Y%m%d%H%M%S%f")[:18]
    return f"{base}_{idx}"


def _fetch_raw_saved_links_from_firebase() -> dict[str, dict]:
    """Firebase recommended_links 노드에서 레코드 dict를 조회 (실패 시 로컬 캐시 폴백)"""
    if is_firebase_configured():
        remote = load_from_firebase(FIREBASE_BLOG_LINKS_PATH, default={})
        if isinstance(remote, dict):
            return {
                str(k): v for k, v in remote.items()
                if isinstance(v, dict)
            }
        if isinstance(remote, list):
            out: dict[str, dict] = {}
            for i, v in enumerate(remote):
                if isinstance(v, dict):
                    rid = str(v.get("id") or f"item_{i}")
                    out[rid] = v
            return out
    if BLOG_LINKS_CACHE_FILE.exists():
        try:
            cached = json.loads(BLOG_LINKS_CACHE_FILE.read_text(encoding="utf-8"))
            if isinstance(cached, dict):
                return {str(k): v for k, v in cached.items() if isinstance(v, dict)}
        except Exception:
            pass
    return {}


def _save_blog_links_to_firebase(
    entries: list[dict],
    company_name: str,
    company_code: str,
    now_kst: datetime,
) -> tuple[bool, str, int]:
    """선택한 블로그 링크들을 Firebase `recommended_links/{id}` 구조로 실제 저장"""
    _ensure_storage_dir()
    existing_map = _fetch_raw_saved_links_from_firebase()

    existing_urls: set[str] = set()
    for rec in existing_map.values():
        u = str(rec.get("url") or rec.get("블로그링크") or rec.get("link") or "").strip()
        if u:
            existing_urls.add(u)

    created_at_str = now_kst.strftime("%Y-%m-%d %H:%M")
    added_records: dict[str, dict] = {}
    added_cnt = 0

    for idx, item in enumerate(entries):
        url = str(item.get("url") or item.get("블로그링크") or "").strip()
        if not url or url in existing_urls:
            continue
        existing_urls.add(url)
        rid = _make_saved_link_id(now_kst, idx)
        title = str(item.get("title") or item.get("제목") or company_name).strip()
        post_date = str(item.get("date") or item.get("날짜") or "").strip()
        record = {
            "id": rid,
            "company": company_name,
            "code": company_code,
            "date": post_date,
            "title": title,
            "url": url,
            "memo": "자료찾기_FROM_NAVER 추천링크",
            "created_at": created_at_str,
        }
        existing_map[rid] = record
        added_records[rid] = record
        added_cnt += 1

    try:
        BLOG_LINKS_CACHE_FILE.write_text(
            json.dumps(existing_map, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except Exception:
        pass

    if added_cnt == 0:
        return True, "중복 링크로 신규 추가 건 없음", 0

    if not is_firebase_configured():
        return False, "FIREBASE_DB_URL 미설정(로컬 캐시만 저장됨)", added_cnt

    # Firebase RTDB REST PATCH로 recommended_links/{rid} 직접 저장 (save_to_firebase 실패 시 REST 직접 호출)
    ok, msg = save_to_firebase(FIREBASE_BLOG_LINKS_PATH, existing_map)
    if ok:
        return True, f"Firebase {FIREBASE_BLOG_LINKS_PATH} 저장 완료", added_cnt

    db_url = _nav_get_secret_or_env("FIREBASE_DB_URL", "").rstrip("/")
    if db_url:
        try:
            patch_url = f"{db_url}/{FIREBASE_BLOG_LINKS_PATH}.json"
            resp = requests.patch(patch_url, json=added_records, timeout=12)
            if resp.status_code in (200, 204):
                return True, f"Firebase {FIREBASE_BLOG_LINKS_PATH} PATCH 저장 완료", added_cnt
            return False, f"Firebase 저장 실패 (HTTP {resp.status_code}: {resp.text[:120]})", added_cnt
        except Exception as e:
            return False, f"Firebase 저장 예외: {e}", added_cnt

    return False, msg, added_cnt


def _load_company_blog_links_from_firebase(code: str, name: str) -> list[dict]:
    """Firebase `recommended_links` 노드에서 해당 기업의 저장된 블로그 링크 전체 조회"""
    c_key = str(code or "").strip()
    n_key = str(name or "").strip()
    raw_map = _fetch_raw_saved_links_from_firebase()

    results: list[dict] = []
    seen_urls: set[str] = set()

    for rid, rec in raw_map.items():
        if not isinstance(rec, dict):
            continue
        r_comp = str(rec.get("company") or rec.get("name") or "").strip()
        r_code = str(rec.get("code") or "").strip()
        r_title = str(rec.get("title") or "").strip()
        r_url = str(rec.get("url") or rec.get("블로그링크") or rec.get("link") or "").strip()

        matched = False
        if c_key and r_code == c_key:
            matched = True
        elif n_key and (r_comp == n_key or r_comp.startswith(n_key) or n_key in r_comp):
            matched = True

        if not matched:
            continue
        if r_url and r_url in seen_urls:
            continue
        if r_url:
            seen_urls.add(r_url)

        results.append({
            "id": str(rec.get("id") or rid),
            "date": str(rec.get("date") or rec.get("created_at") or "")[:10],
            "title": r_title or r_comp,
            "url": r_url,
            "memo": str(rec.get("memo") or ""),
            "saved_at": str(rec.get("created_at") or rec.get("saved_at") or ""),
        })

    results.sort(key=lambda x: (x.get("saved_at", ""), x.get("date", "")), reverse=True)
    return results


def _parse_multi_items(raw_text: str) -> list[str]:
    """쉼표 또는 줄바꿈으로 구분된 다중 태그 파싱 (중복 제거, 순서 유지)"""
    if not raw_text:
        return []
    tokens = re.split(r"[,\n]+", str(raw_text))
    seen: set[str] = set()
    out: list[str] = []
    for tok in tokens:
        clean = tok.strip().lstrip("#").strip()
        if clean and clean not in seen:
            seen.add(clean)
            out.append(clean)
    return out


def _parse_multiline_items(raw_text: str) -> list[str]:
    """줄바꿈 기준으로 다수 태그 설명 파싱"""
    if not raw_text:
        return []
    lines = [ln.strip() for ln in str(raw_text).splitlines() if ln.strip()]
    seen: set[str] = set()
    out: list[str] = []
    for ln in lines:
        if ln not in seen:
            seen.add(ln)
            out.append(ln)
    return out


def _build_google_search_url(query_text: str, period_code: str = "qdr:w") -> str:
    """태그 검색어 기반 Google 뉴스 검색 URL 생성 (tbm=nws&source=lnms&tbs=qdr:w 구조 반영)"""
    q_clean = re.sub(r"\s+", " ", (query_text or "").strip())
    encoded_q = quote_plus(q_clean)
    url = f"https://www.google.com/search?newwindow=1&q={encoded_q}&tbm=nws&source=lnms"
    if period_code:
        url += f"&tbs={period_code}"
    return url


# ==============================================================================
# 종목 검색 / 차트 / Mansfield RS 로직 (13_RS.py 기준)
# ==============================================================================
def _build_fnguide_url(code: str) -> str:
    clean_code = (code or "").strip().upper()
    return FNGUIDE_URL_TEMPLATE.format(code=clean_code)


def _normalize_market_label(raw_market: str) -> str:
    m = (raw_market or "").strip().upper()
    if "KOSDAQ" in m or "코스닥" in m or m in {"KQ", "KOSDAQ GLOBAL"}:
        return "KOSDAQ GLOBAL" if ("GLOBAL" in m or "글로벌" in m) else "KOSDAQ"
    if "KOSPI" in m or "코스피" in m or m in {"KS", "STK", "유가증권"}:
        return "KOSPI"
    return raw_market.strip() if raw_market else "KRX"


def _is_kosdaq_market(market: str) -> bool:
    m = (market or "").strip().upper()
    return "KOSDAQ" in m or "코스닥" in m or m == "KQ"


@st.cache_data(ttl=86400, show_spinner=False)
def _load_krx_listing() -> pd.DataFrame:
    try:
        import FinanceDataReader as fdr

        df = fdr.StockListing("KRX")
        if isinstance(df, pd.DataFrame) and not df.empty:
            cols = {c.lower(): c for c in df.columns}
            code_col = cols.get("code") or cols.get("symbol")
            name_col = cols.get("name")
            market_col = cols.get("market")
            if code_col and name_col:
                out = pd.DataFrame({
                    "Code": df[code_col].astype(str).str.strip().str.zfill(6),
                    "Name": df[name_col].astype(str).str.strip(),
                    "Market": df[market_col].astype(str).str.strip() if market_col else "KRX",
                })
                out = out[out["Code"].str.len() == 6].drop_duplicates(subset=["Code"])
                return out.reset_index(drop=True)
    except Exception:
        pass
    return pd.DataFrame(FALLBACK_KR_STOCKS)


def _search_naver_stock_code(query: str) -> tuple[str, str, str] | None:
    q = (query or "").strip()
    if not q:
        return None
    try:
        resp = requests.get(
            "https://ac.stock.naver.com/ac",
            params={"q": q, "target": "stock"},
            headers=HEADERS,
            timeout=4,
        )
        resp.raise_for_status()
        data = resp.json()
        items = data.get("items") if isinstance(data, dict) else None
        if isinstance(items, list) and items:
            for it in items:
                code = str(it.get("code", "")).strip().upper()
                name = str(it.get("name", "")).strip()
                mkt = str(it.get("typeCode", "") or it.get("market", "")).strip()
                if len(code) == 6 and code.isalnum() and name:
                    return code, name, _normalize_market_label(mkt)
    except Exception:
        pass
    return None


def _resolve_company(query: str, listing_df: pd.DataFrame) -> tuple[str, str, str]:
    """입력된 기업명 또는 종목코드를 (종목코드, 기업명, 시장구분)으로 해석"""
    q = (query or "").strip()
    if not listing_df.empty:
        exact_name = listing_df[listing_df["Name"] == q]
        if not exact_name.empty:
            row = exact_name.iloc[0]
            return str(row["Code"]), str(row["Name"]), _normalize_market_label(str(row["Market"]))

        exact_code = listing_df[listing_df["Code"] == q.zfill(6)]
        if not exact_code.empty:
            row = exact_code.iloc[0]
            return str(row["Code"]), str(row["Name"]), _normalize_market_label(str(row["Market"]))

        q_compact = re.sub(r"\s+", "", q).lower()
        compact_match = listing_df[
            listing_df["Name"].astype(str).apply(lambda x: re.sub(r"\s+", "", x).lower()) == q_compact
        ]
        if not compact_match.empty:
            row = compact_match.iloc[0]
            return str(row["Code"]), str(row["Name"]), _normalize_market_label(str(row["Market"]))

        partial = listing_df[
            listing_df["Name"].str.contains(q, case=False, na=False, regex=False)
        ]
        if not partial.empty:
            row = partial.iloc[0]
            return str(row["Code"]), str(row["Name"]), _normalize_market_label(str(row["Market"]))

    naver_found = _search_naver_stock_code(q)
    if naver_found:
        return naver_found

    cleaned = q.split(".")[0].strip().upper()
    if len(cleaned) == 6 and cleaned.isalnum():
        return cleaned, q, "KRX"

    return "", q, "KRX"


@st.cache_data(ttl=1800, show_spinner=False)
def _fetch_index_history(fdr_symbol: str, yf_symbol: str) -> pd.Series:
    try:
        import FinanceDataReader as fdr

        idx_df = fdr.DataReader(fdr_symbol)
        if isinstance(idx_df, pd.DataFrame) and not idx_df.empty and "Close" in idx_df.columns:
            idx_df.index = pd.to_datetime(idx_df.index)
            idx_df = idx_df.loc[~idx_df.index.duplicated(keep="last")].sort_index()
            cutoff = idx_df.index.max() - pd.DateOffset(years=3, months=2)
            s = pd.to_numeric(idx_df.loc[idx_df.index >= cutoff, "Close"], errors="coerce").dropna()
            if len(s) >= 30:
                return s
    except Exception:
        pass

    try:
        yf_df = yf.download(yf_symbol, period="3y", auto_adjust=True, progress=False)
        if isinstance(yf_df, pd.DataFrame) and not yf_df.empty:
            if isinstance(yf_df.columns, pd.MultiIndex):
                yf_df.columns = yf_df.columns.get_level_values(0)
            yf_df.index = pd.to_datetime(yf_df.index)
            yf_df = yf_df.loc[~yf_df.index.duplicated(keep="last")].sort_index()
            if "Close" in yf_df.columns:
                s = pd.to_numeric(yf_df["Close"], errors="coerce").dropna()
                if not s.empty:
                    return s
    except Exception:
        pass

    return pd.Series(dtype=float)


@st.cache_data(ttl=1800, show_spinner=False)
def _fetch_stock_ohlcv_history(code: str, market: str) -> pd.DataFrame:
    if not code:
        return pd.DataFrame(columns=["Close", "Volume"])

    df = pd.DataFrame()
    is_direct_ticker = "." in code or not code.isalnum()

    if not is_direct_ticker:
        try:
            import FinanceDataReader as fdr

            fdr_df = fdr.DataReader(code)
            if isinstance(fdr_df, pd.DataFrame) and not fdr_df.empty and "Close" in fdr_df.columns:
                df = fdr_df.copy()
        except Exception:
            pass

    if df.empty:
        if is_direct_ticker:
            yf_candidates = [code]
        else:
            suffixes = [".KS", ".KQ"]
            if _is_kosdaq_market(market):
                suffixes = [".KQ", ".KS"]
            yf_candidates = [f"{code}{sfx}" for sfx in suffixes]

        for sym in yf_candidates:
            try:
                yf_df = yf.download(sym, period="3y", auto_adjust=True, progress=False)
                if isinstance(yf_df, pd.DataFrame) and not yf_df.empty:
                    if isinstance(yf_df.columns, pd.MultiIndex):
                        yf_df.columns = yf_df.columns.get_level_values(0)
                    if "Close" in yf_df.columns:
                        df = yf_df.copy()
                        break
            except Exception:
                continue

    if df.empty or "Close" not in df.columns:
        return pd.DataFrame(columns=["Close", "Volume"])

    df.index = pd.to_datetime(df.index)
    df = df.loc[~df.index.duplicated(keep="last")].sort_index()
    cutoff = df.index.max() - pd.DateOffset(years=3, months=2)
    sub = df.loc[df.index >= cutoff].copy()

    close_s = pd.to_numeric(sub["Close"], errors="coerce")
    vol_s = (
        pd.to_numeric(sub["Volume"], errors="coerce").fillna(0.0)
        if "Volume" in sub.columns
        else pd.Series(0.0, index=sub.index)
    )
    return pd.DataFrame({"Close": close_s, "Volume": vol_s}).dropna(subset=["Close"])


def _compute_mansfield_rs(
    s_series: pd.Series,
    bench_daily: pd.Series,
    timeframe: str,
) -> tuple[pd.Series, pd.Series]:
    s_clean = pd.to_numeric(s_series, errors="coerce").ffill().bfill()
    if bench_daily is None or bench_daily.empty:
        zeros = pd.Series(0.0, index=s_series.index, dtype=float)
        ones = pd.Series(1.0, index=s_series.index, dtype=float)
        return zeros, ones

    b_clean = pd.to_numeric(bench_daily, errors="coerce").ffill().bfill()
    if timeframe == "주봉":
        bench_aligned = b_clean.resample("W-FRI").last().ffill().bfill().reindex(s_series.index).ffill().bfill()
        rs_window = 52
        min_p = 12
    else:
        bench_aligned = b_clean.reindex(s_series.index).ffill().bfill()
        rs_window = 252
        min_p = 60

    rs_ratio = s_clean / bench_aligned.replace(0.0, np.nan)
    rs_ratio = rs_ratio.replace([np.inf, -np.inf], np.nan).ffill().bfill()

    rs_ma = rs_ratio.rolling(window=rs_window, min_periods=min_p).mean()
    mrs = ((rs_ratio / rs_ma.replace(0.0, np.nan)) - 1.0) * 100.0
    mrs = (
        mrs.replace([np.inf, -np.inf], np.nan)
        .interpolate(method="linear", limit_direction="both")
        .fillna(0.0)
    )

    t_ret = s_clean.pct_change(1)
    b_ret = bench_aligned.pct_change(1)
    denom = np.where(b_ret.abs() >= 1e-5, b_ret, np.where(b_ret >= 0, 1e-5, -1e-5))
    rs_1p_ratio = pd.Series(t_ret.to_numpy(dtype=float) / denom, index=s_series.index, dtype=float)
    rs_1p_ratio = (
        rs_1p_ratio.replace([np.inf, -np.inf], np.nan)
        .interpolate(method="linear", limit_direction="both")
        .fillna(1.0)
    )
    return mrs, rs_1p_ratio


def _classify_stage_sequence(price_s: pd.Series, ma_s: pd.Series, slope_lookback: int) -> list[str]:
    stages: list[str] = []
    closes = price_s.to_numpy(dtype=float)
    mas = ma_s.to_numpy(dtype=float)
    prev_trend: str | None = None

    for i in range(len(price_s)):
        c_val = closes[i]
        m_val = mas[i]
        prev_idx = max(0, i - slope_lookback)
        prev_m = mas[prev_idx]

        if not (np.isfinite(c_val) and np.isfinite(m_val) and np.isfinite(prev_m)) or m_val <= 0:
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


def _build_stage_blocks(price_s: pd.Series, stages: list[str]) -> list[dict]:
    blocks: list[dict] = []
    if len(price_s) == 0 or not stages:
        return blocks

    start_idx = 0
    cur_stage = stages[0]
    for i in range(1, len(stages)):
        if stages[i] != cur_stage:
            blocks.append({
                "stage": cur_stage,
                "start_idx": start_idx,
                "end_idx": i - 1,
                "start_date": price_s.index[start_idx],
                "end_date": price_s.index[i - 1],
            })
            start_idx = i
            cur_stage = stages[i]

    blocks.append({
        "stage": cur_stage,
        "start_idx": start_idx,
        "end_idx": len(stages) - 1,
        "start_date": price_s.index[start_idx],
        "end_date": price_s.index[len(stages) - 1],
    })
    return blocks


def _find_most_recent_breakout(
    price_s: pd.Series,
    ma_s: pd.Series,
    vol_s: pd.Series,
    vol_lookback: int = 4,
    vol_mult: float = 2.0,
) -> dict:
    n = len(price_s)
    curr_vol_last = float(vol_s.iloc[-1]) if n > 0 and not vol_s.empty else 0.0
    prior_vol_last = vol_s.iloc[-(vol_lookback + 1) : -1] if n >= (vol_lookback + 1) else vol_s.iloc[:-1]
    avg_prior_last = float(prior_vol_last.mean()) if not prior_vol_last.empty else 0.0
    last_ratio = (curr_vol_last / avg_prior_last) if avg_prior_last > 0 else 0.0

    if n < 2 or vol_s.empty:
        return {
            "has_recent_breakout": False,
            "latest_breakout_date": None,
            "latest_breakout_date_str": None,
            "latest_breakout_price": None,
            "vol_ratio_4w": float(last_ratio),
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

        curr_vol = float(vol_s.iloc[pos])
        prior_start = max(0, pos - vol_lookback)
        prior_vol = vol_s.iloc[prior_start:pos]
        avg_prior_vol = float(prior_vol.mean()) if not prior_vol.empty else 0.0
        vol_ratio = (curr_vol / avg_prior_vol) if avg_prior_vol > 0 else 0.0

        if vol_ratio >= vol_mult:
            dt_obj = pd.Timestamp(price_s.index[pos])
            return {
                "has_recent_breakout": True,
                "latest_breakout_date": dt_obj,
                "latest_breakout_date_str": dt_obj.strftime("%Y-%m-%d"),
                "latest_breakout_price": curr_close,
                "vol_ratio_4w": float(vol_ratio),
            }

    return {
        "has_recent_breakout": False,
        "latest_breakout_date": None,
        "latest_breakout_date_str": None,
        "latest_breakout_price": None,
        "vol_ratio_4w": float(last_ratio),
    }


def _prepare_company_item(
    code: str,
    name: str,
    market: str,
    ohlcv_df: pd.DataFrame,
    kospi_daily: pd.Series,
    kosdaq_daily: pd.Series,
    timeframe: str,
) -> dict | None:
    if ohlcv_df.empty or len(ohlcv_df) < 30 or "Close" not in ohlcv_df.columns:
        return None

    s_daily = pd.to_numeric(ohlcv_df["Close"], errors="coerce").dropna()
    if len(s_daily) < 30:
        return None

    v_daily = (
        pd.to_numeric(ohlcv_df["Volume"], errors="coerce").reindex(s_daily.index).fillna(0.0)
        if "Volume" in ohlcv_df.columns
        else pd.Series(0.0, index=s_daily.index)
    )

    if timeframe == "주봉":
        s_full = s_daily.resample("W-FRI").last().dropna()
        v_full = v_daily.resample("W-FRI").sum().reindex(s_full.index).fillna(0.0)
        ma_win = 30
        ma_min = 10
        slope_lb = 4
        ma_label = "30주선"
        vol_ma_label = "4주 평균 거래량"
        vol_ratio_label = "4주평균비"
    else:
        s_full = s_daily
        v_full = v_daily
        ma_win = 150
        ma_min = 30
        slope_lb = 20
        ma_label = "150일선"
        vol_ma_label = "4일 평균 거래량"
        vol_ratio_label = "4일평균비"

    if len(s_full) < 10:
        return None

    v_ma4_full = v_full.shift(1).rolling(window=4, min_periods=1).mean()
    ma_full = s_full.rolling(window=ma_win, min_periods=ma_min).mean()
    mrs_full, rs_1p_full = _compute_mansfield_rs(
        s_full, kosdaq_daily if _is_kosdaq_market(market) else kospi_daily, timeframe
    )
    stages_full = _classify_stage_sequence(s_full, ma_full, slope_lookback=slope_lb)
    stage_full_s = pd.Series(stages_full, index=s_full.index, dtype=str)

    chart_cutoff = s_full.index.max() - pd.DateOffset(years=2)
    mask_2y = s_full.index >= chart_cutoff
    if mask_2y.sum() < 8:
        mask_2y = pd.Series(True, index=s_full.index)

    s_view = s_full.loc[mask_2y]
    v_view = v_full.loc[mask_2y]
    v_ma4_view = v_ma4_full.loc[mask_2y]
    ma_view = ma_full.loc[mask_2y]
    mrs_view = mrs_full.loc[mask_2y]
    rs_1p_view = rs_1p_full.loc[mask_2y]
    stage_view = stage_full_s.loc[mask_2y]
    stage_blocks = _build_stage_blocks(s_view, stage_view.tolist())

    norm_market = _normalize_market_label(market)
    use_kosdaq = _is_kosdaq_market(norm_market)
    bench_label = "KOSDAQ" if use_kosdaq else "KOSPI"

    curr_stage = str(stage_view.iloc[-1]) if not stage_view.empty else "데이터 부족"
    stage_order = STAGE_SORT_ORDER.get(curr_stage, 99)
    stage_color = STAGE_VISUAL_STYLE.get(curr_stage, STAGE_VISUAL_STYLE["데이터 부족"])["line"]

    curr_price = float(s_view.iloc[-1])
    curr_ma = float(ma_view.dropna().iloc[-1]) if not ma_view.dropna().empty else np.nan
    curr_mrs = float(mrs_view.iloc[-1]) if not mrs_view.empty else np.nan
    curr_rs_1p = float(rs_1p_view.iloc[-1]) if not rs_1p_view.empty else np.nan
    dist_pct = ((curr_price - curr_ma) / curr_ma * 100.0) if (np.isfinite(curr_ma) and curr_ma > 0) else 0.0

    recent_brk = _find_most_recent_breakout(s_view, ma_view, v_view, vol_lookback=4, vol_mult=2.0)

    return {
        "timeframe": timeframe,
        "ma_label": ma_label,
        "vol_ma_label": vol_ma_label,
        "vol_ratio_label": vol_ratio_label,
        "code": code,
        "name": name,
        "market": norm_market,
        "benchmark": bench_label,
        "fnguide_url": _build_fnguide_url(code),
        "stage": curr_stage,
        "stage_order": stage_order,
        "stage_color": stage_color,
        "curr_price": curr_price,
        "curr_ma": curr_ma,
        "curr_rs": curr_mrs,
        "curr_rs_1p": curr_rs_1p,
        "dist_pct": dist_pct,
        "is_breakout": bool(recent_brk["has_recent_breakout"]),
        "latest_breakout_date": recent_brk["latest_breakout_date"],
        "latest_breakout_date_str": recent_brk.get("latest_breakout_date_str"),
        "latest_breakout_price": recent_brk["latest_breakout_price"],
        "vol_ratio_4p": float(recent_brk["vol_ratio_4w"]),
        "series_close": s_view,
        "series_vol": v_view,
        "series_vol_ma4": v_ma4_view,
        "series_ma": ma_view,
        "rs": mrs_view,
        "rs_1p": rs_1p_view,
        "stage_series": stage_view,
        "stage_blocks": stage_blocks,
    }


def _render_company_header(item: dict) -> None:
    safe_name = item["name"].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    safe_code = item["code"].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    safe_mkt = item["market"].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    safe_bench = item["benchmark"].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    safe_stage = item["stage"].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    safe_tf = item["timeframe"].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    fnguide_url = item.get("fnguide_url") or _build_fnguide_url(item["code"])
    stage_color = item["stage_color"]

    breakout_badge = ""
    if item.get("is_breakout"):
        brk_d_str = str(item.get("latest_breakout_date_str") or "").strip()
        brk_txt = f"최근돌파: {brk_d_str}" if brk_d_str else "돌파"
        breakout_badge = (
            f'<span style="background-color:#f59e0b;color:#0f172a;padding:2px 8px;'
            f'border-radius:10px;font-size:11px;font-weight:800;flex-shrink:0;margin-left:8px;">'
            f"{brk_txt}</span>"
        )

    html = (
        f'<div style="display:flex;justify-content:space-between;align-items:center;'
        f'background-color:#1e293b;border-left:5px solid {stage_color};padding:9px 14px;'
        f'border-radius:8px;margin-bottom:6px;">'
        f'<div style="display:flex;align-items:center;flex-wrap:wrap;gap:6px;">'
        f'<span style="color:#f8fafc;font-weight:700;font-size:14px;">'
        f"[{safe_mkt} · {safe_tf} · vs {safe_bench}] {safe_name} ({safe_code})</span>"
        f'<a href="{fnguide_url}" target="_blank" rel="noopener noreferrer" style="'
        f"color:#38bdf8;background-color:rgba(56,189,248,0.14);border:1px solid rgba(56,189,248,0.45);"
        f'padding:1px 7px;border-radius:6px;font-size:11px;font-weight:700;text-decoration:none;line-height:1.4;">'
        f"FnGuide 재무제표 ↗</a>"
        f"{breakout_badge}</div>"
        f'<span style="background-color:{stage_color};color:#ffffff;padding:2px 10px;'
        f'border-radius:12px;font-size:12px;font-weight:700;flex-shrink:0;margin-left:8px;">'
        f"{safe_stage}</span></div>"
    )
    st.markdown(html, unsafe_allow_html=True)


def _build_plotly_chart(item: dict) -> go.Figure:
    s_close: pd.Series = item["series_close"]
    s_vol: pd.Series = item["series_vol"]
    s_vol_ma4: pd.Series = item["series_vol_ma4"]
    s_ma: pd.Series = item["series_ma"]
    mrs_trend: pd.Series = item["rs"]
    rs_1p: pd.Series = item["rs_1p"]
    bench_label: str = str(item["benchmark"])
    ma_label: str = str(item["ma_label"])
    vol_ma_label: str = str(item["vol_ma_label"])
    vol_ratio_label: str = str(item["vol_ratio_label"])
    timeframe: str = str(item["timeframe"])
    stage_series: pd.Series = item["stage_series"]
    stage_blocks: list[dict] = item["stage_blocks"]
    is_breakout: bool = bool(item.get("is_breakout", False))
    brk_date_str: str = str(item.get("latest_breakout_date_str") or "")
    brk_dt_marker = item.get("latest_breakout_date")
    brk_px_marker = item.get("latest_breakout_price")

    fig = make_subplots(
        rows=3,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.055,
        row_heights=[0.54, 0.20, 0.26],
    )

    for blk in stage_blocks:
        st_label = blk["stage"]
        style = STAGE_VISUAL_STYLE.get(st_label, STAGE_VISUAL_STYLE["데이터 부족"])
        x0 = blk["start_date"]
        x1 = blk["end_date"]
        span_bars = blk["end_idx"] - blk["start_idx"] + 1
        min_span = 4 if timeframe == "주봉" else 15

        fig.add_vrect(
            x0=x0,
            x1=x1,
            fillcolor=style["fill"],
            line_width=0,
            layer="below",
            row=1,
            col=1,
        )
        if span_bars >= min_span:
            mid_dt = x0 + (x1 - x0) / 2
            fig.add_annotation(
                x=mid_dt,
                y=1.0,
                yref="y domain",
                text=style["short"],
                showarrow=False,
                yshift=8,
                font=dict(size=9.5, color=style["line"]),
            )

    seen_stages: set[str] = set()
    for blk in stage_blocks:
        s_idx = blk["start_idx"]
        e_idx = min(len(s_close) - 1, blk["end_idx"] + 1)
        seg_slice = s_close.iloc[s_idx : e_idx + 1]
        if seg_slice.empty:
            continue
        st_label = blk["stage"]
        style = STAGE_VISUAL_STYLE.get(st_label, STAGE_VISUAL_STYLE["데이터 부족"])
        show_leg = st_label not in seen_stages
        seen_stages.add(st_label)
        seg_stages = stage_series.iloc[s_idx : e_idx + 1].tolist()

        fig.add_trace(
            go.Scatter(
                x=seg_slice.index,
                y=seg_slice.values,
                mode="lines",
                name=st_label,
                legendgroup=st_label,
                showlegend=show_leg,
                line=dict(color=style["line"], width=2.2),
                customdata=seg_stages,
                hovertemplate=(
                    "날짜: %{x|%Y-%m-%d}<br>"
                    f"{timeframe} 종가: " + "%{y:,.0f}원<br>"
                    "단계: %{customdata}<extra></extra>"
                ),
            ),
            row=1,
            col=1,
        )

    fig.add_trace(
        go.Scatter(
            x=s_ma.index,
            y=s_ma.values,
            mode="lines",
            name=ma_label,
            line=dict(color="#f97316", width=2.2, dash="dash"),
            hovertemplate=f"날짜: %{{x|%Y-%m-%d}}<br>{ma_label}: %{{y:,.0f}}원<extra></extra>",
        ),
        row=1,
        col=1,
    )

    if is_breakout and brk_dt_marker is not None and brk_px_marker is not None:
        brk_ts = pd.Timestamp(brk_dt_marker)
        brk_x_val = brk_ts.to_pydatetime()
        marker_name = f"최근 돌파 ({brk_date_str})" if brk_date_str else "돌파 (Breakout)"
        box_label = f"<b>최근돌파 · {brk_date_str}</b>" if brk_date_str else "<b>돌파</b>"
        fig.add_trace(
            go.Scatter(
                x=[brk_x_val],
                y=[float(brk_px_marker)],
                mode="markers",
                name=marker_name,
                marker=dict(symbol="triangle-up", size=14, color="#facc15", line=dict(color="#0f172a", width=1.3)),
                hovertemplate=(
                    "최근 돌파 시기: %{x|%Y-%m-%d}<br>"
                    "돌파 시점 종가: %{y:,.0f}원<br>"
                    f"{vol_ratio_label}: {item.get('vol_ratio_4p', 0.0):.2f}배 ({ma_label} 돌파)<extra></extra>"
                ),
            ),
            row=1,
            col=1,
        )
        for xref_name, yref_name in [("x", "y domain"), ("x2", "y2 domain"), ("x3", "y3 domain")]:
            fig.add_shape(
                type="line",
                x0=brk_x_val,
                x1=brk_x_val,
                y0=0,
                y1=1,
                xref=xref_name,
                yref=yref_name,
                line=dict(color="#facc15", width=1.3, dash="dot"),
                opacity=0.85,
                layer="above",
            )
        fig.add_annotation(
            x=0.015,
            y=0.96,
            xref="x domain",
            yref="y domain",
            text=box_label,
            showarrow=False,
            xanchor="left",
            yanchor="top",
            bgcolor="#f59e0b",
            bordercolor="#fef08a",
            borderwidth=1.2,
            borderpad=4,
            font=dict(size=12, color="#0f172a"),
        )

    vol_arr = s_vol.to_numpy(dtype=float)
    close_arr = s_close.to_numpy(dtype=float)
    prev_close_arr = np.roll(close_arr, 1)
    prev_close_arr[0] = close_arr[0] if len(close_arr) > 0 else 0.0
    vol_colors = ["#22c55e" if c >= p else "#ef4444" for c, p in zip(close_arr, prev_close_arr)]

    fig.add_trace(
        go.Bar(
            x=s_vol.index,
            y=vol_arr,
            name=f"{timeframe} 거래량",
            marker=dict(color=vol_colors, opacity=0.75),
            hovertemplate="날짜: %{x|%Y-%m-%d}<br>거래량: %{y:,.0f}주<extra></extra>",
        ),
        row=2,
        col=1,
    )
    fig.add_trace(
        go.Scatter(
            x=s_vol_ma4.index,
            y=s_vol_ma4.to_numpy(dtype=float),
            mode="lines",
            name=vol_ma_label,
            line=dict(color="#38bdf8", width=1.5, dash="dot"),
            hovertemplate=f"날짜: %{{x|%Y-%m-%d}}<br>{vol_ma_label}: %{{y:,.0f}}주<extra></extra>",
        ),
        row=2,
        col=1,
    )

    mrs_arr = mrs_trend.to_numpy(dtype=float)
    mrs_finite = mrs_arr[np.isfinite(mrs_arr)]
    if mrs_finite.size > 0:
        abs_bound = max(abs(float(np.min(mrs_finite))), abs(float(np.max(mrs_finite))), 5.0)
        mrs_y_min = -abs_bound * 1.15
        mrs_y_max = abs_bound * 1.15
        fig.add_hrect(y0=0.0, y1=mrs_y_max, fillcolor="rgba(16, 185, 129, 0.08)", line_width=0, row=3, col=1)
        fig.add_hrect(y0=mrs_y_min, y1=0.0, fillcolor="rgba(239, 68, 68, 0.08)", line_width=0, row=3, col=1)
        fig.add_hline(y=0.0, line=dict(color="#38bdf8", width=1.2, dash="solid"), row=3, col=1)
    else:
        mrs_y_min, mrs_y_max = -15.0, 15.0

    fig.add_trace(
        go.Scatter(
            x=mrs_trend.index,
            y=mrs_trend.values,
            mode="lines",
            name=f"Mansfield RS (vs {bench_label})",
            line=dict(color="#eab308", width=2.0),
            connectgaps=True,
            customdata=rs_1p.reindex(mrs_trend.index).to_numpy(dtype=float),
            hovertemplate=(
                "날짜: %{x|%Y-%m-%d}<br>"
                f"Mansfield RS (vs {bench_label}): " + "%{y:+.2f}%<br>"
                "1봉 등락률 비율: %{customdata:.2f}<extra></extra>"
            ),
        ),
        row=3,
        col=1,
    )

    ma_str = f"{item['curr_ma']:,.0f}" if pd.notna(item["curr_ma"]) else "-"
    mrs_str = f"{item['curr_rs']:+.2f}%" if pd.notna(item["curr_rs"]) else "-"
    vol_ratio_str = f"{item.get('vol_ratio_4p', 0.0):.2f}배"
    brk_part = f" | 최근 돌파일: {brk_date_str} (거래량 {vol_ratio_str})" if (is_breakout and brk_date_str) else ""

    footer_summary = (
        f"시장: {item['market']} ({timeframe} · 기준: {bench_label}) | 현재가: {item['curr_price']:,.0f}원 | "
        f"{ma_label}: {ma_str}원 ({item['dist_pct']:+.2f}%) | 거래량({vol_ratio_label}): {vol_ratio_str} | "
        f"Mansfield RS: {mrs_str}{brk_part}"
    )

    fig.add_annotation(
        x=0.0,
        y=-0.28,
        xref="paper",
        yref="paper",
        text=footer_summary,
        showarrow=False,
        xanchor="left",
        yanchor="top",
        font=dict(size=11, color="#94a3b8"),
    )

    fig.update_layout(
        title=dict(
            text=f"<b>{item['name']}</b> ({item['code']}) · {timeframe}",
            font=dict(size=15, color="#f8fafc"),
            x=0.02,
            y=0.97,
        ),
        paper_bgcolor="#0f172a",
        plot_bgcolor="#0f172a",
        height=550,
        margin=dict(l=55, r=20, t=68, b=86),
        legend=dict(
            orientation="h",
            yanchor="bottom",
            y=1.01,
            xanchor="right",
            x=1.0,
            font=dict(size=10, color="#e2e8f0"),
        ),
        xaxis=dict(showgrid=True, gridcolor="#1e293b", tickfont=dict(color="#cbd5e1", size=10)),
        xaxis2=dict(showgrid=True, gridcolor="#1e293b", tickfont=dict(color="#cbd5e1", size=10)),
        xaxis3=dict(
            tickformat="%Y-%m-%d",
            tickangle=-30,
            showgrid=True,
            gridcolor="#1e293b",
            tickfont=dict(color="#cbd5e1", size=10),
        ),
        yaxis=dict(
            title=dict(text="가격 (원)", font=dict(size=10, color="#94a3b8")),
            showgrid=True,
            gridcolor="#1e293b",
            tickformat=",",
            tickfont=dict(color="#cbd5e1", size=10),
        ),
        yaxis2=dict(
            title=dict(text="거래량", font=dict(size=10, color="#94a3b8")),
            showgrid=True,
            gridcolor="#1e293b",
            tickformat=",",
            tickfont=dict(color="#cbd5e1", size=9.5),
        ),
        yaxis3=dict(
            title=dict(text="Mansfield RS (%)", font=dict(size=10, color="#facc15")),
            showgrid=True,
            gridcolor="#1e293b",
            ticksuffix="%",
            tickformat=".1f",
            autorange=False,
            range=[mrs_y_min, mrs_y_max],
            tickfont=dict(color="#facc15", size=9.5),
        ),
    )
    return fig


# ==============================================================================
# 엑셀 내보내기 & 업로드 파싱
# ==============================================================================
def _export_records_to_xlsx(records: list[dict]) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "기업별_태그"
    ws.freeze_panes = "A2"

    headers = [
        "종목코드",
        "기업",
        "시장구분",
        "WishLists",
        "태그",
        "태그 설명",
        "일정",
        "투자아이디어",
        "BM",
        "밸류체인",
        "주요가격 급등락 원인",
        "PEERS",
        "FnGuide",
        "최종수정일시",
    ]

    thin_side = Side(border_style="thin", color="CBD5E1")
    med_bottom = Side(border_style="medium", color="334155")
    header_fill = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
    header_font = Font(name="맑은 고딕", size=10, bold=True, color="FFFFFF")

    ws.row_dimensions[1].height = 24
    for c_idx, h_text in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=c_idx, value=h_text)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=med_bottom)

    body_font = Font(name="맑은 고딕", size=10, color="111827")
    link_font = Font(name="맑은 고딕", size=10, bold=True, color="0369A1", underline="single")
    zebra_fill = PatternFill(start_color="F8FAFC", end_color="F8FAFC", fill_type="solid")

    for r_idx, rec in enumerate(records, start=2):
        code_val = str(rec.get("code") or "").strip()
        name_val = str(rec.get("name") or "").strip()
        mkt_val = str(rec.get("market") or "").strip()
        wish_val = str(rec.get("wishlists") or rec.get("industry") or "").strip()
        tags_str = ", ".join(rec.get("tags", []))
        descs_str = "\n".join(rec.get("tag_descriptions", []))
        sched_val = str(rec.get("schedule") or "").strip()
        idea_val = str(rec.get("idea") or "").strip()
        bm_val = str(rec.get("bm") or "").strip()
        vc_val = str(rec.get("value_chain") or "").strip()
        spike_val = str(rec.get("spike_reason") or "").strip()
        peers_val = str(rec.get("peers") or "").strip()
        updated_val = str(rec.get("updated_at") or "").strip()
        fg_url = _build_fnguide_url(code_val) if code_val else ""

        max_lines = max(
            1,
            wish_val.count("\n") + 1 if wish_val else 1,
            descs_str.count("\n") + 1 if descs_str else 1,
            sched_val.count("\n") + 1 if sched_val else 1,
            idea_val.count("\n") + 1 if idea_val else 1,
            bm_val.count("\n") + 1 if bm_val else 1,
            vc_val.count("\n") + 1 if vc_val else 1,
            spike_val.count("\n") + 1 if spike_val else 1,
            peers_val.count("\n") + 1 if peers_val else 1,
        )
        ws.row_dimensions[r_idx].height = max(22, min(140, max_lines * 16 + 6))

        row_vals = [
            code_val,
            name_val,
            mkt_val,
            wish_val,
            tags_str,
            descs_str,
            sched_val,
            idea_val,
            bm_val,
            vc_val,
            spike_val,
            peers_val,
            f"FnGuide-{name_val}" if code_val else "-",
            updated_val,
        ]

        for c_idx, val in enumerate(row_vals, start=1):
            cell = ws.cell(row=r_idx, column=c_idx, value=val)
            cell.font = body_font
            if r_idx % 2 == 0:
                cell.fill = zebra_fill
            cell.border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)

            if c_idx == 1:
                cell.alignment = Alignment(horizontal="center", vertical="top")
                cell.number_format = "@"
            elif c_idx in {2, 3, 14}:
                cell.alignment = Alignment(horizontal="left", vertical="top")
            elif c_idx in {4, 5, 6, 7, 8, 9, 10, 11, 12}:
                cell.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)
            elif c_idx == 13:
                cell.alignment = Alignment(horizontal="left", vertical="top")
                if fg_url:
                    cell.hyperlink = fg_url
                    cell.font = link_font

    col_widths = {
        1: 12,
        2: 18,
        3: 14,
        4: 34,
        5: 28,
        6: 36,
        7: 32,
        8: 40,
        9: 36,
        10: 38,
        11: 38,
        12: 30,
        13: 20,
        14: 20,
    }
    for c_idx, w in col_widths.items():
        ws.column_dimensions[get_column_letter(c_idx)].width = w

    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf.getvalue()


def _export_wishlists_to_xlsx(wishlist_rows: list[dict]) -> bytes:
    """WishLists가 있는 기업만 담은 엑셀(WishLists_오늘날짜.xlsx) 생성"""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "WishLists"
    ws.freeze_panes = "A2"

    headers = ["기업명", "WishLists"]
    thin_side = Side(border_style="thin", color="CBD5E1")
    med_bottom = Side(border_style="medium", color="334155")
    header_fill = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
    header_font = Font(name="맑은 고딕", size=10, bold=True, color="FFFFFF")

    ws.row_dimensions[1].height = 24
    for c_idx, h_text in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=c_idx, value=h_text)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=med_bottom)

    body_font = Font(name="맑은 고딕", size=10, color="111827")
    zebra_fill = PatternFill(start_color="F8FAFC", end_color="F8FAFC", fill_type="solid")

    for r_idx, row_item in enumerate(wishlist_rows, start=2):
        comp_val = str(row_item.get("기업명") or "").strip()
        wish_val = str(row_item.get("WishLists") or "").strip()

        line_cnt = max(1, wish_val.count("\n") + 1)
        ws.row_dimensions[r_idx].height = max(22, min(160, line_cnt * 16 + 6))

        c1 = ws.cell(row=r_idx, column=1, value=comp_val)
        c1.font = Font(name="맑은 고딕", size=10, bold=True, color="111827")
        c1.alignment = Alignment(horizontal="left", vertical="top")
        c1.border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)

        c2 = ws.cell(row=r_idx, column=2, value=wish_val)
        c2.font = body_font
        c2.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)
        c2.border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)

        if r_idx % 2 == 0:
            c1.fill = zebra_fill
            c2.fill = zebra_fill

    ws.column_dimensions["A"].width = 24
    ws.column_dimensions["B"].width = 64

    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf.getvalue()


def _parse_uploaded_xlsx_records(
    file_bytes: bytes,
    listing_df: pd.DataFrame,
    now_str: str,
) -> tuple[list[dict], list[str]]:
    """업로드된 엑셀 파일을 파싱하여 레코드 리스트로 변환"""
    errors: list[str] = []
    try:
        df = pd.read_excel(BytesIO(file_bytes), dtype=str).fillna("")
    except Exception as e:
        return [], [f"엑셀 파일을 읽는 중 오류가 발생했습니다: {e}"]

    if df.empty:
        return [], ["엑셀 파일에 데이터가 없습니다."]

    col_map: dict[str, str] = {}
    for col in df.columns:
        c_norm = re.sub(r"\s+", "", str(col)).lower()
        if c_norm in {"종목코드", "코드", "code", "ticker"}:
            col_map["code"] = col
        elif c_norm in {"기업", "기업명", "종목", "종목명", "company", "name"}:
            col_map["name"] = col
        elif c_norm in {"시장구분", "시장", "market"}:
            col_map["market"] = col
        elif c_norm in {"wishlists", "wishlist", "위시리스트", "산업", "업종", "industry", "sector"}:
            col_map["wishlists"] = col
        elif c_norm in {"태그", "tags", "tag"}:
            col_map["tags"] = col
        elif c_norm in {"태그설명", "설명", "tag_descriptions", "descriptions"}:
            col_map["tag_descriptions"] = col
        elif c_norm in {"일정", "주요일정", "schedule", "events"}:
            col_map["schedule"] = col
        elif c_norm in {"투자아이디어", "아이디어", "메모", "idea"}:
            col_map["idea"] = col
        elif c_norm in {"bm", "비즈니스모델", "수익모델", "business_model", "businessmodel"}:
            col_map["bm"] = col
        elif c_norm in {"밸류체인", "가치사슬", "value_chain", "valuechain"}:
            col_map["value_chain"] = col
        elif c_norm in {"주요가격급등락원인", "급등락원인", "가격급등락원인", "spike_reason", "price_driver"}:
            col_map["spike_reason"] = col
        elif c_norm in {"peers", "peer", "피어", "피어그룹", "경쟁사"}:
            col_map["peers"] = col
        elif c_norm in {"최종수정일시", "수정일시", "updated_at"}:
            col_map["updated_at"] = col

    if "name" not in col_map and "code" not in col_map:
        return [], ["필수 컬럼('기업' 또는 '종목코드')을 찾을 수 없습니다."]
    if "tags" not in col_map:
        return [], ["필수 컬럼('태그')을 찾을 수 없습니다."]

    parsed_list: list[dict] = []
    for row_idx, row in df.iterrows():
        raw_code = str(row[col_map["code"]]).strip() if "code" in col_map else ""
        raw_name = str(row[col_map["name"]]).strip() if "name" in col_map else ""
        raw_tags = str(row[col_map["tags"]]).strip() if "tags" in col_map else ""

        if not (raw_code or raw_name):
            continue

        tags = _parse_multi_items(raw_tags)
        if not tags:
            errors.append(f"{row_idx + 2}행 ({raw_name or raw_code}): 태그가 없어 건너뛰었습니다.")
            continue

        lookup_q = raw_code if raw_code else raw_name
        resolved_code, resolved_name, resolved_mkt = _resolve_company(lookup_q, listing_df)

        final_code = (
            raw_code.zfill(6)
            if (raw_code and raw_code.isdigit() and len(raw_code) <= 6)
            else (raw_code or resolved_code)
        )
        final_name = raw_name or resolved_name
        raw_mkt = str(row[col_map["market"]]).strip() if "market" in col_map else ""
        final_mkt = _normalize_market_label(raw_mkt) if raw_mkt else resolved_mkt

        raw_wish = str(row[col_map["wishlists"]]).strip() if "wishlists" in col_map else ""
        raw_descs = str(row[col_map["tag_descriptions"]]).strip() if "tag_descriptions" in col_map else ""
        raw_sched = str(row[col_map["schedule"]]).strip() if "schedule" in col_map else ""
        raw_idea = str(row[col_map["idea"]]).strip() if "idea" in col_map else ""
        raw_bm = str(row[col_map["bm"]]).strip() if "bm" in col_map else ""
        raw_vc = str(row[col_map["value_chain"]]).strip() if "value_chain" in col_map else ""
        raw_spike = str(row[col_map["spike_reason"]]).strip() if "spike_reason" in col_map else ""
        raw_peers = str(row[col_map["peers"]]).strip() if "peers" in col_map else ""
        raw_upd = str(row[col_map["updated_at"]]).strip() if "updated_at" in col_map else ""

        rec_id = final_code if final_code else final_name
        parsed_list.append({
            "id": rec_id,
            "code": final_code,
            "name": final_name,
            "market": final_mkt,
            "wishlists": raw_wish,
            "industry": raw_wish,
            "tags": tags,
            "tag_descriptions": _parse_multiline_items(raw_descs),
            "schedule": raw_sched,
            "idea": raw_idea,
            "bm": raw_bm,
            "value_chain": raw_vc,
            "spike_reason": raw_spike,
            "peers": raw_peers,
            "updated_at": raw_upd or now_str,
        })

    return parsed_list, errors


def _merge_or_replace_records(
    existing: list[dict],
    incoming: list[dict],
    mode: str = "merge",
) -> list[dict]:
    if mode == "replace":
        deduped: list[dict] = []
        seen_keys: set[str] = set()
        for item in incoming:
            key = (item.get("code") or item.get("name") or "").strip().lower()
            if key and key not in seen_keys:
                seen_keys.add(key)
                deduped.append(item)
        return deduped

    merged = [dict(r) for r in existing]
    for inc in incoming:
        inc_code = (inc.get("code") or "").strip()
        inc_name = (inc.get("name") or "").strip()
        match_idx = next(
            (
                i
                for i, r in enumerate(merged)
                if (inc_code and r.get("code") == inc_code)
                or (inc_name and r.get("name") == inc_name)
            ),
            None,
        )
        if match_idx is not None:
            cur = merged[match_idx]
            comb_tags = list(dict.fromkeys((cur.get("tags") or []) + (inc.get("tags") or [])))
            comb_descs = list(
                dict.fromkeys((cur.get("tag_descriptions") or []) + (inc.get("tag_descriptions") or []))
            )
            cur["code"] = inc.get("code") or cur.get("code") or ""
            cur["name"] = inc.get("name") or cur.get("name") or ""
            cur["market"] = inc.get("market") or cur.get("market") or "KRX"
            inc_wish = inc.get("wishlists") or inc.get("industry") or ""
            if inc_wish:
                cur["wishlists"] = inc_wish
                cur["industry"] = inc_wish
            cur["tags"] = comb_tags
            cur["tag_descriptions"] = comb_descs
            if inc.get("schedule"):
                cur["schedule"] = inc["schedule"]
            if inc.get("idea"):
                cur["idea"] = inc["idea"]
            if inc.get("bm"):
                cur["bm"] = inc["bm"]
            if inc.get("value_chain"):
                cur["value_chain"] = inc["value_chain"]
            if inc.get("spike_reason"):
                cur["spike_reason"] = inc["spike_reason"]
            if inc.get("peers"):
                cur["peers"] = inc["peers"]
            cur["updated_at"] = inc.get("updated_at") or cur.get("updated_at") or ""
        else:
            merged.insert(0, inc)
    return merged


def _render_wishlists_table_section(records: list[dict], file_date_str: str) -> None:
    """저장/수정 반영 버튼 아래에 WishLists가 있는 기업만 표로 나타내고 엑셀 다운로드 제공"""
    st.markdown("---")
    st.markdown("### 📝 WishLists 목록 (투자가능 기간 및 이유)")

    wishlist_entries: list[dict] = []
    for r in records:
        w_text = str(r.get("wishlists") or r.get("industry") or "").strip()
        if w_text:
            comp_name = str(r.get("name") or "").strip()
            comp_code = str(r.get("code") or "").strip()
            display_name = f"{comp_name} ({comp_code})" if comp_code else comp_name
            wishlist_entries.append({
                "기업명": display_name,
                "WishLists": w_text,
            })

    wish_xlsx_filename = f"WishLists_{file_date_str}.xlsx"
    wish_xlsx_bytes = _export_wishlists_to_xlsx(wishlist_entries)

    col_w_info, col_w_dl = st.columns([7.2, 2.8])
    with col_w_info:
        st.caption(f"WishLists가 작성된 기업만 표시됩니다 · 대상 기업: **{len(wishlist_entries)}개**")
    with col_w_dl:
        st.download_button(
            label=f"📥 {wish_xlsx_filename} 다운로드",
            data=wish_xlsx_bytes,
            file_name=wish_xlsx_filename,
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            use_container_width=True,
            disabled=len(wishlist_entries) == 0,
            key="nav_download_wishlists_xlsx_btn",
        )

    if not wishlist_entries:
        st.info("아직 WishLists 내용이 입력된 기업이 없습니다. 위 메모장에 투자가능 기간과 이유를 입력 후 저장해 보세요.")
        return

    wish_df = pd.DataFrame(wishlist_entries, columns=["기업명", "WishLists"])
    st.dataframe(wish_df, use_container_width=True, hide_index=True)


# ==============================================================================
# 03_search_naver_2.py 기반 블로그 검색 & 4단 차트(주가/거래량/RS/블로그검색량)
# ==============================================================================
def _nav_get_secret_or_env(key: str, default: str = "") -> str:
    try:
        if hasattr(st, "secrets") and key in st.secrets:
            val = str(st.secrets[key]).strip()
            if val:
                return val
    except Exception:
        pass
    env_val = str(os.environ.get(key, "")).strip()
    return env_val if env_val else default


def _nav_get_naver_credentials() -> tuple[str, str]:
    client_id = _nav_get_secret_or_env("NAVER_CLIENT_ID", "")
    client_secret = _nav_get_secret_or_env("NAVER_CLIENT_SECRET", "")
    return client_id, client_secret


def _nav_clean_html_text(text: str) -> str:
    if not text:
        return ""
    no_tags = re.sub(r"<.*?>", "", str(text))
    return html.unescape(no_tags).strip()


def _nav_title_contains_keyword(title: str, keyword: str) -> bool:
    if not title or not keyword:
        return False
    t_lower = title.lower()
    k_lower = keyword.lower()
    if k_lower in t_lower:
        return True
    t_nospace = re.sub(r"\s+", "", t_lower)
    k_nospace = re.sub(r"\s+", "", k_lower)
    return bool(k_nospace) and (k_nospace in t_nospace)


def _nav_extract_blog_key(row: pd.Series) -> str:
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


def _nav_search_naver_blog(query: str, client_id: str, client_secret: str, display: int = 100, start: int = 1) -> list[dict]:
    if not client_id or not client_secret:
        return []
    enc_text = urllib.parse.quote(query)
    url = (
        f"https://openapi.naver.com/v1/search/blog.json"
        f"?query={enc_text}&display={display}&start={start}&sort=date"
    )
    req = urllib.request.Request(url)
    req.add_header("X-Naver-Client-Id", client_id)
    req.add_header("X-Naver-Client-Secret", client_secret)
    try:
        resp = urllib.request.urlopen(req, timeout=12)
        if resp.getcode() == 200:
            return json.loads(resp.read().decode("utf-8")).get("items", [])
        return []
    except Exception:
        return []


@st.cache_data(ttl=1800, show_spinner=False)
def _nav_fetch_company_blogs(query: str, months: int = 6, max_fetch: int = 300, only_latest_per_blog: bool = True) -> pd.DataFrame:
    client_id, client_secret = _nav_get_naver_credentials()
    clean_kw = (query or "").strip()
    if not clean_kw or not client_id or not client_secret:
        return pd.DataFrame(columns=["날짜", "제목", "블로그링크"])

    now_kst = datetime.now(KST).replace(tzinfo=None)
    cutoff_ts = pd.Timestamp(now_kst) - pd.DateOffset(months=months)
    end_cutoff_ts = pd.Timestamp(now_kst.strftime("%Y-%m-%d"))

    collected: list[dict] = []
    seen_keys: set[str] = set()

    def _add(items: list[dict]) -> None:
        for it in items:
            link = str(it.get("link", "") or "").strip()
            title = str(it.get("title", "") or "").strip()
            pdate = str(it.get("postdate", "") or "").strip()
            k = link or f"{title}|{pdate}"
            if k not in seen_keys:
                seen_keys.add(k)
                collected.append(it)

    limit = min(max_fetch, 1000)
    for start in range(1, limit + 1, 100):
        disp = min(100, limit - start + 1)
        items = _nav_search_naver_blog(clean_kw, client_id, client_secret, display=disp, start=start)
        if not items:
            break
        _add(items)
        if len(items) < disp:
            break

    # 최근 2개월 구간 월별 보완
    cur = datetime(now_kst.year, now_kst.month, 1)
    for _ in range(min(3, months)):
        ym_dot = cur.strftime("%Y.%m")
        items = _nav_search_naver_blog(f"{clean_kw} {ym_dot}", client_id, client_secret, display=100, start=1)
        if items:
            _add(items)
        cur = datetime(cur.year - 1, 12, 1) if cur.month == 1 else datetime(cur.year, cur.month - 1, 1)

    if not collected:
        return pd.DataFrame(columns=["날짜", "제목", "블로그링크"])

    df = pd.DataFrame(collected)
    if "link" in df.columns:
        df = df.drop_duplicates(subset=["link"], keep="first")
    df["postDate"] = pd.to_datetime(df.get("postdate", ""), format="%Y%m%d", errors="coerce")
    df = df.dropna(subset=["postDate"])
    df = df[(df["postDate"] >= cutoff_ts) & (df["postDate"] <= end_cutoff_ts)]
    if df.empty:
        return pd.DataFrame(columns=["날짜", "제목", "블로그링크"])

    df["clean_title"] = df["title"].apply(_nav_clean_html_text)
    df = df[df["clean_title"].apply(lambda t: _nav_title_contains_keyword(t, clean_kw))]
    if df.empty:
        return pd.DataFrame(columns=["날짜", "제목", "블로그링크"])

    df = df.sort_values("postDate", ascending=False)
    if only_latest_per_blog:
        df["_blog_key"] = df.apply(_nav_extract_blog_key, axis=1)
        df = df.drop_duplicates(subset=["_blog_key"], keep="first")

    out = df[["postDate", "clean_title", "link"]].copy()
    out["날짜"] = out["postDate"].dt.strftime("%Y-%m-%d")
    out.rename(columns={"clean_title": "제목", "link": "블로그링크"}, inplace=True)
    return out[["날짜", "제목", "블로그링크"]].reset_index(drop=True)


def _nav_compute_vol_ratio_4w(vol_s: pd.Series) -> pd.Series:
    v_clean = pd.to_numeric(vol_s, errors="coerce").fillna(0.0)
    win_20 = v_clean.shift(1).rolling(window=20, min_periods=5).mean()
    win_4 = v_clean.shift(1).rolling(window=4, min_periods=1).mean()
    avg_prior = win_20.combine_first(win_4)
    ratio = np.where(avg_prior > 0, v_clean / avg_prior, 0.0)
    return pd.Series(ratio, index=v_clean.index, dtype=float)


def _nav_compute_mansfield_rs_daily(s_series: pd.Series, bench_series: pd.Series) -> pd.Series:
    s_clean = pd.to_numeric(s_series, errors="coerce").ffill().bfill()
    if bench_series is None or bench_series.empty:
        return pd.Series(0.0, index=s_series.index, dtype=float)
    b_clean = pd.to_numeric(bench_series, errors="coerce").ffill().bfill()
    bench_aligned = b_clean.reindex(s_series.index).ffill().bfill()
    rs_ratio = s_clean / bench_aligned.replace(0.0, np.nan)
    rs_ratio = rs_ratio.replace([np.inf, -np.inf], np.nan).ffill().bfill()
    rs_ma = rs_ratio.rolling(window=252, min_periods=40).mean()
    mrs = ((rs_ratio / rs_ma.replace(0.0, np.nan)) - 1.0) * 100.0
    return (
        mrs.replace([np.inf, -np.inf], np.nan)
        .interpolate(method="linear", limit_direction="both")
        .fillna(0.0)
    )

def _build_stage_blocks(index: pd.Index, stages) -> list[dict]:
    if index is None or len(index) == 0 or stages is None:
        return []

    stage_arr = np.asarray(stages)
    if stage_arr.ndim != 1 or len(stage_arr) == 0:
        return []

    n = min(len(index), len(stage_arr))
    idx = index[:n]
    stage_arr = stage_arr[:n]

    blocks: list[dict] = []
    start_idx = 0
    cur_stage = stage_arr[0]

    for i in range(1, n):
        if stage_arr[i] != cur_stage:
            blocks.append({
                "stage": cur_stage,
                "start_idx": start_idx,
                "end_idx": i - 1,
                "start_date": idx[start_idx],
                "end_date": idx[i - 1],
            })
            start_idx = i
            cur_stage = stage_arr[i]

    # 마지막 구간 추가 (범위 보장)
    if 0 <= start_idx < n:
        blocks.append({
            "stage": cur_stage,
            "start_idx": start_idx,
            "end_idx": n - 1,
            "start_date": idx[start_idx],
            "end_date": idx[n - 1],
        })

    return blocks

def _build_naver_style_4panel_chart(
    result_df: pd.DataFrame,
    ohlcv_df: pd.DataFrame,
    bench_series: pd.Series,
    bench_label: str,
    keyword: str,
    ticker: str,
    end_date: datetime,
) -> tuple[go.Figure, dict]:
    price_start_dt = pd.Timestamp(end_date) - timedelta(days=365)
    price_end_dt = pd.Timestamp(end_date)
    all_dates_idx = pd.date_range(start=price_start_dt.normalize(), end=price_end_dt.normalize(), freq="D")
    base_df = pd.DataFrame({"Date": all_dates_idx.strftime("%Y-%m-%d")})

    if result_df is not None and not result_df.empty and "날짜" in result_df.columns:
        blog_counts = result_df.groupby("날짜").size().reset_index(name="블로그건수").rename(columns={"날짜": "Date"})
    else:
        blog_counts = pd.DataFrame(columns=["Date", "블로그건수"])

    blog_merged = pd.merge(base_df, blog_counts, on="Date", how="left")
    blog_merged["블로그건수"] = blog_merged["블로그건수"].fillna(0).astype(int)
    blog_merged["dt"] = pd.to_datetime(blog_merged["Date"])

    brk_info = {
        "has_recent_breakout": False,
        "breakout_date": None,
        "breakout_date_str": "",
        "breakout_price": None,
        "breakout_vol_ratio_4w": 0.0,
        "breakout_rs": 0.0,
        "breakout_summary_text": "",
        "curr_vol_ratio_4w": 0.0,
        "curr_rs": 0.0,
    }

    fig = make_subplots(
        rows=4,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.085,
        row_heights=[0.42, 0.18, 0.18, 0.22],
        subplot_titles=(
            f"주가 차트 ({ticker} · 주가 / 이동평균선 / 주가 단계)",
            "거래량 (최근 4주 평균 대비 배수)",
            f"Mansfield RS (vs {bench_label}, %)",
            "블로그 검색량",
        ),
    )

    mrs_y_min, mrs_y_max = -15.0, 15.0

    if ohlcv_df is not None and not ohlcv_df.empty and "Close" in ohlcv_df.columns:
        df_s = ohlcv_df.copy()
        df_s.index = pd.to_datetime(df_s.index)
        df_s = df_s.sort_index()
        close_full = pd.to_numeric(df_s["Close"], errors="coerce").dropna()
        vol_full = pd.to_numeric(df_s.get("Volume", 0.0), errors="coerce").reindex(close_full.index).fillna(0.0)
        ma50_full = close_full.rolling(window=50, min_periods=10).mean()
        ma150_full = close_full.rolling(window=150, min_periods=30).mean()
        ma200_full = close_full.rolling(window=200, min_periods=40).mean()
        mrs_full = _nav_compute_mansfield_rs_daily(close_full, bench_series)

        mask = (close_full.index >= price_start_dt) & (close_full.index <= price_end_dt)
        s_close = close_full.loc[mask]
        s_vol = vol_full.loc[mask]
        s_ma50 = ma50_full.loc[mask]
        s_ma150 = ma150_full.loc[mask]
        s_ma200 = ma200_full.loc[mask]
        s_mrs = mrs_full.loc[mask]

        if not s_close.empty:
            s_vol_ratio_4w = _nav_compute_vol_ratio_4w(s_vol)
            ma_ref = s_ma150.combine_first(s_ma50)
            stages = _classify_stage_sequence(s_close, ma_ref, slope_lookback=20)
            stage_series = pd.Series(stages, index=s_close.index, dtype=str)
            stage_blocks = _build_stage_blocks(s_close.index, stages)

            # 최근 돌파(150일선/50일선 상향돌파 + 4주 평균 대비 거래량 2배 이상) 탐지
            recent_brk = _find_most_recent_breakout(
                s_close, ma_ref, s_vol, vol_lookback=20, vol_mult=2.0
            )
            if not recent_brk.get("has_recent_breakout"):
                recent_brk = _find_most_recent_breakout(
                    s_close, ma_ref, s_vol, vol_lookback=4, vol_mult=1.5
                )

            for blk in stage_blocks:
                st_lbl = blk["stage"]
                style = STAGE_VISUAL_STYLE.get(st_lbl, STAGE_VISUAL_STYLE["데이터 부족"])
                fig.add_vrect(
                    x0=blk["start_date"],
                    x1=blk["end_date"],
                    fillcolor=style["fill"],
                    line_width=0,
                    layer="below",
                    row=1,
                    col=1,
                )
                if (blk["end_idx"] - blk["start_idx"] + 1) >= 20:
                    mid_dt = blk["start_date"] + (blk["end_date"] - blk["start_date"]) / 2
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
                seg = s_close.iloc[s_i : e_i + 1]
                if seg.empty:
                    continue
                st_lbl = blk["stage"]
                style = STAGE_VISUAL_STYLE.get(st_lbl, STAGE_VISUAL_STYLE["데이터 부족"])
                show_leg = st_lbl not in seen_stages
                seen_stages.add(st_lbl)
                fig.add_trace(
                    go.Scatter(
                        x=seg.index,
                        y=seg.values,
                        mode="lines",
                        name=st_lbl,
                        legendgroup=st_lbl,
                        showlegend=show_leg,
                        line=dict(color=style["line"], width=2.2),
                        customdata=stage_series.iloc[s_i : e_i + 1].tolist(),
                        hovertemplate="날짜: %{x|%Y-%m-%d}<br>주가: %{y:,.0f}원<br>단계: %{customdata}<extra></extra>",
                    ),
                    row=1,
                    col=1,
                )

            for m_s, m_lbl, m_col, m_dash in [
                (s_ma150, "150일선", "#f97316", "dash"),
                (s_ma50, "50일선", "#38bdf8", "dot"),
                (s_ma200, "200일선", "#a855f7", "dashdot"),
            ]:
                if m_s.notna().any():
                    fig.add_trace(
                        go.Scatter(
                            x=m_s.index,
                            y=m_s.values,
                            mode="lines",
                            name=m_lbl,
                            line=dict(color=m_col, width=1.6, dash=m_dash),
                            hovertemplate=f"날짜: %{{x|%Y-%m-%d}}<br>{m_lbl}: %{{y:,.0f}}원<extra></extra>",
                        ),
                        row=1,
                        col=1,
                    )

            close_arr = s_close.to_numpy(dtype=float)
            prev_arr = np.roll(close_arr, 1)
            prev_arr[0] = close_arr[0]
            vol_colors = ["#22c55e" if c >= p else "#ef4444" for c, p in zip(close_arr, prev_arr)]

            fig.add_trace(
                go.Bar(
                    x=s_vol.index,
                    y=s_vol.to_numpy(dtype=float),
                    name="거래량 (4주평균비)",
                    marker=dict(color=vol_colors, opacity=0.75),
                    customdata=s_vol_ratio_4w.to_numpy(dtype=float),
                    hovertemplate="날짜: %{x|%Y-%m-%d}<br>거래량: %{y:,.0f}주<br>최근 4주 평균 대비: %{customdata:.2f}배<extra></extra>",
                ),
                row=2,
                col=1,
            )

            mrs_arr = s_mrs.to_numpy(dtype=float)
            mrs_finite = mrs_arr[np.isfinite(mrs_arr)]
            if mrs_finite.size > 0:
                abs_b = max(abs(float(np.min(mrs_finite))), abs(float(np.max(mrs_finite))), 5.0)
                mrs_y_min, mrs_y_max = -abs_b * 1.15, abs_b * 1.15
                fig.add_hrect(y0=0.0, y1=mrs_y_max, fillcolor="rgba(16, 185, 129, 0.08)", line_width=0, row=3, col=1)
                fig.add_hrect(y0=mrs_y_min, y1=0.0, fillcolor="rgba(239, 68, 68, 0.08)", line_width=0, row=3, col=1)
                fig.add_hline(y=0.0, line=dict(color="#38bdf8", width=1.1, dash="solid"), row=3, col=1)

            fig.add_trace(
                go.Scatter(
                    x=s_mrs.index,
                    y=mrs_arr,
                    mode="lines",
                    name=f"Mansfield RS ({bench_label})",
                    line=dict(color="#eab308", width=2.0),
                    hovertemplate=f"날짜: %{{x|%Y-%m-%d}}<br>Mansfield RS ({bench_label}): %{{y:+.2f}}%<extra></extra>",
                ),
                row=3,
                col=1,
            )

            brk_info["curr_vol_ratio_4w"] = float(s_vol_ratio_4w.iloc[-1]) if not s_vol_ratio_4w.empty else 0.0
            brk_info["curr_rs"] = float(s_mrs.iloc[-1]) if not s_mrs.empty else 0.0

            # 최근 돌파일 세로선(4개 패널 전체) + 주가 차트 삼각형 마커 + 범례/배지
            if recent_brk.get("has_recent_breakout") and recent_brk.get("latest_breakout_date") is not None:
                brk_ts = pd.Timestamp(recent_brk["latest_breakout_date"])
                brk_dt_val = brk_ts.to_pydatetime()
                brk_date_str = str(recent_brk.get("latest_breakout_date_str") or brk_ts.strftime("%Y-%m-%d"))
                brk_px = float(recent_brk.get("latest_breakout_price") or s_close.loc[brk_ts])

                nearest_pos = int(np.argmin(np.abs(s_close.index - brk_ts)))
                brk_vol_ratio = float(s_vol_ratio_4w.iloc[nearest_pos]) if len(s_vol_ratio_4w) > nearest_pos else float(recent_brk.get("vol_ratio_4w", 0.0))
                brk_rs_val = float(s_mrs.iloc[nearest_pos]) if len(s_mrs) > nearest_pos else 0.0

                brk_legend_label = f"최근돌파: {brk_date_str}, {brk_vol_ratio:.2f}배, RS {brk_rs_val:+.2f}%"
                brk_info.update({
                    "has_recent_breakout": True,
                    "breakout_date": brk_ts,
                    "breakout_date_str": brk_date_str,
                    "breakout_price": brk_px,
                    "breakout_vol_ratio_4w": brk_vol_ratio,
                    "breakout_rs": brk_rs_val,
                    "breakout_summary_text": brk_legend_label,
                })

                # 1) 주가 차트 해당일 삼각형 마커 (범례에도 표시)
                fig.add_trace(
                    go.Scatter(
                        x=[brk_dt_val],
                        y=[brk_px],
                        mode="markers",
                        name=brk_legend_label,
                        marker=dict(
                            symbol="triangle-up",
                            size=15,
                            color="#facc15",
                            line=dict(color="#0f172a", width=1.5),
                        ),
                        hovertemplate=(
                            f"최근 돌파일: {brk_date_str}<br>"
                            f"돌파 종가: {brk_px:,.0f}원<br>"
                            f"거래량(4주비): {brk_vol_ratio:.2f}배<br>"
                            f"Mansfield RS: {brk_rs_val:+.2f}%<extra></extra>"
                        ),
                    ),
                    row=1,
                    col=1,
                )

                # 2) 4개 패널(주가, 거래량, Mansfield RS, 블로그 검색량) 모두에 점선 세로선 추가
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
                        line=dict(color="#facc15", width=1.4, dash="dot"),
                        opacity=0.9,
                        layer="above",
                    )

                # 3) 주가 차트 좌측 상단 요약 배지
                fig.add_annotation(
                    x=0.012,
                    y=0.95,
                    xref="x domain",
                    yref="y domain",
                    text=f"<b>최근돌파: {brk_date_str}, {brk_vol_ratio:.2f}배, RS {brk_rs_val:+.2f}%</b>",
                    showarrow=False,
                    xanchor="left",
                    yanchor="top",
                    bgcolor="rgba(146, 64, 14, 0.92)",
                    bordercolor="#facc15",
                    borderwidth=1.2,
                    borderpad=4,
                    font=dict(size=11, color="#fef9c3"),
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

    fig.update_layout(
        title=dict(
            text=f"<b>📈 {keyword} — 주가 · 거래량(4주비) · Mansfield RS · 블로그 검색량</b>",
            font=dict(size=14, color="#f8fafc"),
            x=0.01,
            y=0.988,
        ),
        template="plotly_dark",
        paper_bgcolor="#0b1120",
        plot_bgcolor="#0f172a",
        height=880,
        margin=dict(l=55, r=20, t=132, b=50),
        hovermode="x unified",
        legend=dict(orientation="h", yanchor="bottom", y=1.05, xanchor="left", x=0.0, font=dict(size=9.5)),
    )
    for r_idx in (1, 2, 3, 4):
        fig.update_xaxes(type="date", range=[price_start_dt, price_end_dt], showgrid=True, gridcolor="rgba(148, 163, 184, 0.12)", row=r_idx, col=1)
    fig.update_yaxes(title_text="주가 (원)", tickformat=",", row=1, col=1)
    fig.update_yaxes(title_text="거래량 (주)", tickformat=",", row=2, col=1)
    fig.update_yaxes(title_text="RS (%)", ticksuffix="%", tickformat=".1f", autorange=False, range=[mrs_y_min, mrs_y_max], row=3, col=1)
    max_cnt = max(int(blog_merged["블로그건수"].max()), 1)
    fig.update_yaxes(title_text="검색량 (건)", range=[0, max_cnt * 1.25], dtick=max(1, max_cnt // 4), row=4, col=1)

    return fig, brk_info


# ==============================================================================
# 메인 렌더링
# ==============================================================================
def render():
    now = datetime.now(KST)
    file_date_str = now.strftime("%Y%m%d")
    now_str = now.strftime("%Y-%m-%d %H:%M:%S")
    xlsx_filename = f"기업별_태그_{file_date_str}.xlsx"

    if "nav_records" not in st.session_state or "nav_storage_status" not in st.session_state:
        loaded_recs, loaded_status = _load_records()
        st.session_state["nav_records"] = loaded_recs
        st.session_state["nav_storage_status"] = loaded_status
    if "nav_selected_tag" not in st.session_state:
        st.session_state["nav_selected_tag"] = "전체"
    if "nav_selected_record_id" not in st.session_state:
        st.session_state["nav_selected_record_id"] = None
    if "nav_expand_filter" not in st.session_state:
        st.session_state["nav_expand_filter"] = None
    if "nav_edit_target_id" not in st.session_state:
        st.session_state["nav_edit_target_id"] = None
    if "nav_new_form_ver" not in st.session_state:
        st.session_state["nav_new_form_ver"] = 0
    if "nav_flash_msg" not in st.session_state:
        st.session_state["nav_flash_msg"] = None
    if "nav_saved_blog_links" not in st.session_state:
        st.session_state["nav_saved_blog_links"] = _load_saved_blog_links()

    records: list[dict] = st.session_state["nav_records"]
    storage_status: str = st.session_state.get("nav_storage_status", "")

    col_title, col_dl = st.columns([7.2, 2.8])
    with col_title:
        st.markdown("## 🧭 기업별 태그 & 투자아이디어 Navigator")
        st.caption(
            f"저장 상태: **{storage_status}** | 로컬 캐시: `{STORAGE_FILE}` | 등록 기업: **{len(records)}개**"
        )
    with col_dl:
        st.markdown("<div style='height:12px;'></div>", unsafe_allow_html=True)
        xlsx_bytes = _export_records_to_xlsx(records)
        st.download_button(
            label=f"📥 {xlsx_filename} 다운로드",
            data=xlsx_bytes,
            file_name=xlsx_filename,
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            use_container_width=True,
            type="primary",
            disabled=len(records) == 0,
            key="nav_download_xlsx_btn",
        )

    if "Firebase 미설정" in storage_status:
        st.warning(
            "Streamlit Cloud 재실행·슬립 복귀 시 로컬 파일이 초기화될 수 있습니다. "
            "영구 보관을 원하시면 Secrets에 `FIREBASE_DB_URL`을 설정하거나, "
            "우측 상단 버튼으로 **엑셀 파일(.xlsx)**을 백업해 두세요."
        )

    flash_msg = st.session_state.pop("nav_flash_msg", None)
    if flash_msg:
        st.success(flash_msg)

    # --------------------------------------------------------------------------
    # 1. 입력 / 수정 및 엑셀 업로드 복원 영역 (접이식)
    # --------------------------------------------------------------------------
    edit_id = st.session_state.get("nav_edit_target_id")
    editing_rec = next((r for r in records if r["id"] == edit_id), None)

    with st.expander(
        f"✏️ 기업별 태그 등록 / 수정 & 엑셀 업로드 {'(수정 모드: ' + editing_rec['name'] + ')' if editing_rec else ''}",
        expanded=(len(records) == 0 or editing_rec is not None or bool(flash_msg)),
    ):
        st.markdown("#### 📂 다운로드 받은 엑셀 파일 업로드 (입력 반영)")
        up_col1, up_col2, up_col3 = st.columns([5.2, 2.6, 2.2])
        with up_col1:
            uploaded_xlsx = st.file_uploader(
                "엑셀 파일 선택 (.xlsx)",
                type=["xlsx"],
                key="nav_upload_xlsx_file",
                label_visibility="collapsed",
            )
        with up_col2:
            upload_mode_label = st.radio(
                "반영 방식",
                options=["기존 자료에 병합", "기존 자료 덮어쓰기"],
                index=0,
                horizontal=True,
                key="nav_upload_mode_radio",
            )
        with up_col3:
            apply_upload_clicked = st.button(
                "📤 엑셀 내용 반영",
                use_container_width=True,
                disabled=(uploaded_xlsx is None),
                key="nav_apply_upload_btn",
            )

        if apply_upload_clicked and uploaded_xlsx is not None:
            listing_df = _load_krx_listing()
            incoming_recs, parse_errs = _parse_uploaded_xlsx_records(
                uploaded_xlsx.getvalue(),
                listing_df=listing_df,
                now_str=now_str,
            )
            if parse_errs:
                for err_msg in parse_errs:
                    st.warning(err_msg)
            if incoming_recs:
                mode_key = "replace" if upload_mode_label == "기존 자료 덮어쓰기" else "merge"
                updated_recs = _merge_or_replace_records(records, incoming_recs, mode=mode_key)
                save_msg = _save_records(updated_recs)
                st.session_state["nav_records"] = updated_recs
                st.session_state["nav_selected_record_id"] = incoming_recs[0]["id"]
                st.session_state["nav_flash_msg"] = (
                    f"✅ 엑셀에서 **{len(incoming_recs)}개** 기업 항목을 반영했습니다 "
                    f"(총 {len(updated_recs)}개 기업 · {save_msg})."
                )
                st.rerun()

        st.markdown("---")
        st.markdown("#### ✍️ 기업별 태그 직접 입력 / 수정")

        if records:
            edit_options = ["➕ 신규 등록"] + [
                f"{r['name']} ({r['code'] or '코드미상'}) — [{', '.join(r['tags'][:3])}]"
                for r in records
            ]
            default_edit_idx = 0
            if editing_rec is not None:
                for idx_r, r in enumerate(records, start=1):
                    if r["id"] == editing_rec["id"]:
                        default_edit_idx = idx_r
                        break

            chosen_edit_label = st.selectbox(
                "등록된 기업 불러와서 수정하기",
                options=edit_options,
                index=default_edit_idx,
                key="nav_edit_selector_box",
            )
            if chosen_edit_label == "➕ 신규 등록":
                if st.session_state["nav_edit_target_id"] is not None:
                    st.session_state["nav_edit_target_id"] = None
                    st.session_state["nav_new_form_ver"] += 1
                    st.rerun()
            else:
                sel_idx = edit_options.index(chosen_edit_label) - 1
                target_rec = records[sel_idx]
                if st.session_state["nav_edit_target_id"] != target_rec["id"]:
                    st.session_state["nav_edit_target_id"] = target_rec["id"]
                    st.rerun()

        init_company = (
            f"{editing_rec['name']} ({editing_rec['code']})"
            if (editing_rec and editing_rec.get("code"))
            else (editing_rec["name"] if editing_rec else "")
        )
        init_wishlists = (
            (editing_rec.get("wishlists") or editing_rec.get("industry") or "")
            if editing_rec
            else ""
        )
        init_tags = "\n".join(editing_rec.get("tags", [])) if editing_rec else ""
        init_descs = "\n".join(editing_rec.get("tag_descriptions", [])) if editing_rec else ""
        init_schedule = editing_rec.get("schedule", "") if editing_rec else ""
        init_idea = editing_rec.get("idea", "") if editing_rec else ""
        init_bm = editing_rec.get("bm", "") if editing_rec else ""
        init_value_chain = editing_rec.get("value_chain", "") if editing_rec else ""
        init_spike = editing_rec.get("spike_reason", "") if editing_rec else ""
        init_peers = editing_rec.get("peers", "") if editing_rec else ""

        form_key = (
            f"nav_entry_form_edit_{edit_id}"
            if edit_id
            else f"nav_entry_form_new_{st.session_state['nav_new_form_ver']}"
        )

        with st.form(key=form_key, clear_on_submit=False):
            c_in1, c_in2 = st.columns([1.0, 1.3])
            with c_in1:
                in_company = st.text_input(
                    "기업 (필수) — 기업명 또는 종목코드",
                    value=init_company,
                    placeholder="예: 한미반도체 또는 042700",
                )
            with c_in2:
                in_wishlists = st.text_area(
                    "WishLists (선택 · 메모장 형태 — 투자가능 기간 및 이유)",
                    value=init_wishlists,
                    height=95,
                    placeholder="예:\n- 투자가능 기간: 6개월~1년\n- 이유: HBM4 본더 수주 모멘텀 및 150일선 안착 구간",
                )

            c_in3, c_in4, c_in5, c_in6, c_in7, c_in8, c_in9, c_in10 = st.columns(
                [0.8, 0.95, 0.85, 1.0, 1.0, 1.0, 1.05, 0.85]
            )
            with c_in3:
                in_tags = st.text_area(
                    "태그 (필수 · 다수입력가능 · 쉼표/줄바꿈 구분)",
                    value=init_tags,
                    height=140,
                    placeholder="예:\nHBM\nTC본더\n실적턴어라운드",
                )
            with c_in4:
                in_tag_descs = st.text_area(
                    "태그 설명 (선택 · 다수입력가능 · 줄바꿈 구분)",
                    value=init_descs,
                    height=140,
                    placeholder="예:\nHBM4용 듀얼 TC본더 납품 확대\n북미 빅테크 고객사 CAPA 증설 수혜",
                )
            with c_in5:
                in_schedule = st.text_area(
                    "일정 (선택 · 메모장 형태)",
                    value=init_schedule,
                    height=140,
                    placeholder="예:\n- 1Q27 신규 라인 가동 예정\n- 2027.03 실적 발표 / 고객사 퀄 테스트 완료",
                )
            with c_in6:
                in_idea = st.text_area(
                    "투자아이디어 (선택 · 메모장 형태)",
                    value=init_idea,
                    height=140,
                    placeholder="핵심 투자 포인트, 밸류에이션, 리스크 요인 등을 자유롭게 메모하세요.",
                )
            with c_in7:
                in_bm = st.text_area(
                    "BM (선택 · 메모장 형태)",
                    value=init_bm,
                    height=140,
                    placeholder="예:\n- 장비 판매 + 소모품/유지보수 수익\n- 고객사 양산 라인 증설 연동 구조",
                )
            with c_in8:
                in_value_chain = st.text_area(
                    "밸류체인 (선택 · 메모장 형태 — 전방/당사/후방)",
                    value=init_value_chain,
                    height=140,
                    placeholder="예:\n- 전방: 메모리 IDM / 파운드리\n- 당사: TC본더 장비 공급\n- 후방: 정밀가공·전장·광학 부품 협력사",
                )
            with c_in9:
                in_spike = st.text_area(
                    "주요가격 급등락 원인 (선택 · 메모장 형태)",
                    value=init_spike,
                    height=140,
                    placeholder="예:\n- 2026.11 대규모 수주 공시로 급등\n- 차익실현 매물 출회 및 경쟁사 이슈로 단기 조정",
                )
            with c_in10:
                in_peers = st.text_area(
                    "PEERS (선택 · 메모장 형태)",
                    value=init_peers,
                    height=140,
                    placeholder="예:\n- 국내: 한미반도체, 세메스\n- 해외: ASMPT, Besi\n- 밸류에이션 비교 메모",
                )

            b_col1, b_col2, _ = st.columns([2.2, 1.8, 6.0])
            with b_col1:
                submitted = st.form_submit_button(
                    "💾 저장 / 수정 반영",
                    type="primary",
                    use_container_width=True,
                )
            with b_col2:
                delete_clicked = (
                    st.form_submit_button("🗑️ 현재 항목 삭제", use_container_width=True)
                    if editing_rec is not None
                    else False
                )

        if delete_clicked and editing_rec is not None:
            deleted_name = editing_rec["name"]
            records = [r for r in records if r["id"] != editing_rec["id"]]
            save_msg = _save_records(records)
            st.session_state["nav_records"] = records
            st.session_state["nav_edit_target_id"] = None
            st.session_state["nav_new_form_ver"] += 1
            if st.session_state.get("nav_selected_record_id") == editing_rec["id"]:
                st.session_state["nav_selected_record_id"] = None
            st.session_state["nav_flash_msg"] = f"🗑️ '{deleted_name}' 항목을 삭제했습니다 ({save_msg})."
            st.rerun()

        if submitted:
            raw_comp = (in_company or "").strip()
            m_paren = re.match(r"^(.+?)\s*\(([0-9A-Za-z]{6})\)$", raw_comp)
            lookup_query = m_paren.group(2) if m_paren else raw_comp
            parsed_tags = _parse_multi_items(in_tags)

            if not lookup_query:
                st.error("기업명 또는 종목코드를 입력해 주세요.")
            elif not parsed_tags:
                st.error("최소 1개 이상의 태그를 입력해 주세요.")
            else:
                listing_df = _load_krx_listing()
                code, resolved_name, market = _resolve_company(lookup_query, listing_df)
                if m_paren and not code:
                    resolved_name = m_paren.group(1).strip()

                parsed_descs = _parse_multiline_items(in_tag_descs)
                clean_wish = (in_wishlists or "").strip()
                clean_sched = (in_schedule or "").strip()
                clean_idea = (in_idea or "").strip()
                clean_bm = (in_bm or "").strip()
                clean_vc = (in_value_chain or "").strip()
                clean_spike = (in_spike or "").strip()
                clean_peers = (in_peers or "").strip()

                target_id = editing_rec["id"] if editing_rec else (code if code else resolved_name)
                existing_idx = next(
                    (
                        i
                        for i, r in enumerate(records)
                        if r["id"] == target_id
                        or (code and r.get("code") == code)
                        or (not code and r.get("name") == resolved_name)
                    ),
                    None,
                )

                new_entry = {
                    "id": target_id,
                    "code": code,
                    "name": resolved_name,
                    "market": market,
                    "wishlists": clean_wish,
                    "industry": clean_wish,
                    "tags": parsed_tags,
                    "tag_descriptions": parsed_descs,
                    "schedule": clean_sched,
                    "idea": clean_idea,
                    "bm": clean_bm,
                    "value_chain": clean_vc,
                    "spike_reason": clean_spike,
                    "peers": clean_peers,
                    "updated_at": now_str,
                }

                if existing_idx is not None:
                    new_entry["id"] = records[existing_idx]["id"]
                    records[existing_idx] = new_entry
                else:
                    records.insert(0, new_entry)

                save_msg = _save_records(records)
                st.session_state["nav_records"] = records
                st.session_state["nav_selected_record_id"] = new_entry["id"]
                st.session_state["nav_edit_target_id"] = None
                st.session_state["nav_new_form_ver"] += 1
                st.session_state["nav_flash_msg"] = (
                    f"✅ **{resolved_name}** ({code or '코드미상'}) 태그 정보가 저장되었습니다 ({save_msg})."
                )
                st.rerun()

        # 저장/수정 반영 버튼 바로 아래 WishLists 목록 표 및 엑셀 다운로드
        _render_wishlists_table_section(records, file_date_str)

    if not records:
        st.info("상단의 **'✏️ 기업별 태그 등록 / 수정 & 엑셀 업로드'**에서 기업을 등록하거나 엑셀 파일을 올려보세요.")
        return

    # --------------------------------------------------------------------------
    # 2. 상단: 지금까지 입력된 모든 태그 클릭 버튼 영역 + 태그 구글뉴스 검색
    # --------------------------------------------------------------------------
    st.markdown("---")
    st.markdown("### 🏷️ 등록된 태그 선택 및 검색")

    tag_counts: dict[str, int] = {}
    for rec in records:
        for tg in rec.get("tags", []):
            tag_counts[tg] = tag_counts.get(tg, 0) + 1

    sorted_tags = sorted(tag_counts.items(), key=lambda x: (-x[1], x[0]))

    c_search, c_period, c_reset = st.columns([5.5, 2.2, 2.3])
    with c_search:
        keyword_search = st.text_input(
            "키워드 직접 검색 (태그, 기업명, WishLists, 태그설명, 일정, 투자아이디어, BM, 밸류체인, 급등락원인, PEERS 통합 검색)",
            value="",
            placeholder="검색어를 입력하거나 아래 태그 버튼을 클릭하세요...",
            key="nav_keyword_search_box",
        )
    with c_period:
        period_options = {
            "최근 1주일 (qdr:w)": "qdr:w",
            "최근 1개월 (qdr:m)": "qdr:m",
            "최근 24시간 (qdr:d)": "qdr:d",
            "전체 기간": "",
        }
        chosen_period_lbl = st.selectbox(
            "구글 검색 기간",
            options=list(period_options.keys()),
            index=0,
            key="nav_google_period_select",
        )
        period_code = period_options[chosen_period_lbl]
    with c_reset:
        st.markdown("<div style='height:28px;'></div>", unsafe_allow_html=True)
        if st.button("🔄 전체 보기 / 확장 초기화", use_container_width=True, key="nav_reset_filter_btn"):
            st.session_state["nav_selected_tag"] = "전체"
            st.session_state["nav_expand_filter"] = None
            st.rerun()

    all_tag_buttons: list[tuple[str, str]] = [("전체", f"전체 ({len(records)})")] + [
        (tg, f"#{tg} ({cnt})") for tg, cnt in sorted_tags
    ]
    current_selected_tag = st.session_state.get("nav_selected_tag", "전체")
    if current_selected_tag != "전체" and current_selected_tag not in tag_counts:
        current_selected_tag = "전체"
        st.session_state["nav_selected_tag"] = "전체"

    cols_per_row = 8
    for row_start in range(0, len(all_tag_buttons), cols_per_row):
        row_items = all_tag_buttons[row_start : row_start + cols_per_row]
        btn_cols = st.columns(cols_per_row)
        for idx_c, (tg_key, tg_label) in enumerate(row_items):
            is_active = current_selected_tag == tg_key
            with btn_cols[idx_c]:
                if st.button(
                    tg_label,
                    key=f"nav_tag_pill_{row_start}_{idx_c}_{tg_key}",
                    type="primary" if is_active else "secondary",
                    use_container_width=True,
                ):
                    st.session_state["nav_selected_tag"] = tg_key
                    st.session_state["nav_expand_filter"] = None
                    st.rerun()

    google_target_query = (
        current_selected_tag
        if current_selected_tag != "전체"
        else (keyword_search.strip() if keyword_search else "")
    )
    if google_target_query:
        g_news_url = _build_google_search_url(google_target_query, period_code=period_code)
        st.markdown(
            f"""
            <div style="display:flex;align-items:center;flex-wrap:wrap;gap:10px;background-color:rgba(56,189,248,0.08);border:1px solid rgba(56,189,248,0.28);padding:8px 12px;border-radius:8px;margin-top:8px;">
                <span style="font-size:13px;color:#e2e8f0;font-weight:600;">🌐 태그 <b>#{google_target_query}</b> 구글 뉴스검색 ({chosen_period_lbl}):</span>
                <a href="{g_news_url}" target="_blank" rel="noopener noreferrer" style="color:#38bdf8;background-color:#0f172a;border:1px solid #38bdf8;padding:3px 10px;border-radius:6px;font-size:12px;font-weight:700;text-decoration:none;">📰 구글 뉴스검색 열기 ↗</a>
            </div>
            """,
            unsafe_allow_html=True,
        )

    filtered_records = records
    if current_selected_tag != "전체":
        filtered_records = [
            r for r in filtered_records if current_selected_tag in r.get("tags", [])
        ]

    kw = (keyword_search or "").strip().lower()
    if kw:
        filtered_records = [
            r
            for r in filtered_records
            if kw in r.get("name", "").lower()
            or kw in r.get("code", "").lower()
            or kw in (r.get("wishlists") or r.get("industry") or "").lower()
            or any(kw in t.lower() for t in r.get("tags", []))
            or any(kw in d.lower() for d in r.get("tag_descriptions", []))
            or kw in r.get("schedule", "").lower()
            or kw in r.get("idea", "").lower()
            or kw in r.get("bm", "").lower()
            or kw in r.get("value_chain", "").lower()
            or kw in r.get("spike_reason", "").lower()
            or kw in r.get("peers", "").lower()
        ]

    st.caption(
        f"현재 필터: **{'전체' if current_selected_tag == '전체' else '#' + current_selected_tag}** "
        f"| 검색 결과: **{len(filtered_records)}개 기업**"
    )

    if not filtered_records:
        st.warning("선택한 조건과 일치하는 기업이 없습니다.")
        return

    valid_ids = {r["id"] for r in filtered_records}
    if st.session_state.get("nav_selected_record_id") not in valid_ids:
        st.session_state["nav_selected_record_id"] = filtered_records[0]["id"]

    # --------------------------------------------------------------------------
    # 3. 하단 2단 분할: 좌측(검색 결과 & 클릭 확장 탐색) / 우측(13_RS 주가 차트)
    # --------------------------------------------------------------------------
    st.markdown("---")
    left_col, right_col = st.columns([4.7, 5.3], gap="large")

    with left_col:
        st.markdown(f"### 📋 연결 기업 및 태그 상세 ({len(filtered_records)}건)")
        st.caption("기업·WishLists·태그·태그설명·일정·투자아이디어·BM·밸류체인·급등락원인·PEERS를 클릭하면 차트 및 연관 자료가 확장됩니다.")

        for rec in filtered_records:
            rec_id = rec["id"]
            rec_wish = (rec.get("wishlists") or rec.get("industry") or "").strip()
            rec_vc = (rec.get("value_chain") or "").strip()
            is_sel = st.session_state.get("nav_selected_record_id") == rec_id
            border_color = "#38bdf8" if is_sel else "#334155"
            bg_color = "rgba(56, 189, 248, 0.08)" if is_sel else "rgba(15, 23, 42, 0.35)"

            with st.container():
                st.markdown(
                    f'<div style="border-left:4px solid {border_color};background-color:{bg_color};'
                    f'padding:6px 10px;border-radius:6px;margin-bottom:4px;">'
                    f'<span style="font-size:12px;color:#94a3b8;">'
                    f"{'📍 현재 차트 선택됨' if is_sel else '클릭하여 우측 차트 조회'}</span></div>",
                    unsafe_allow_html=True,
                )

                r_c1, r_c2, r_c3 = st.columns([4.5, 3.8, 1.7])
                with r_c1:
                    comp_label = f"🏢 {rec['name']} ({rec['code']})" if rec.get("code") else f"🏢 {rec['name']}"
                    if st.button(
                        comp_label,
                        key=f"nav_card_comp_{rec_id}",
                        type="primary" if is_sel else "secondary",
                        use_container_width=True,
                    ):
                        st.session_state["nav_selected_record_id"] = rec_id
                        st.session_state["nav_expand_filter"] = {
                            "type": "company",
                            "value": rec["name"],
                            "code": rec.get("code", ""),
                        }
                        st.rerun()

                with r_c2:
                    wish_short = rec_wish.replace("\n", " ")
                    wish_short = wish_short[:22] + "..." if len(wish_short) > 22 else (wish_short or "WishLists 미입력")
                    if st.button(
                        f"📝 {wish_short}",
                        key=f"nav_card_wish_{rec_id}",
                        disabled=not bool(rec_wish),
                        use_container_width=True,
                    ):
                        st.session_state["nav_selected_record_id"] = rec_id
                        st.session_state["nav_expand_filter"] = {
                            "type": "wishlists",
                            "value": rec_wish,
                            "source_company": rec["name"],
                        }
                        st.rerun()

                with r_c3:
                    if st.button("✏️ 수정", key=f"nav_card_edit_{rec_id}", use_container_width=True):
                        st.session_state["nav_edit_target_id"] = rec_id
                        st.rerun()

                rec_tags = rec.get("tags", [])
                if rec_tags:
                    t_cols = st.columns(min(4, len(rec_tags)))
                    for t_idx, tg in enumerate(rec_tags):
                        with t_cols[t_idx % len(t_cols)]:
                            if st.button(
                                f"#{tg}",
                                key=f"nav_card_tag_{rec_id}_{t_idx}_{tg}",
                                use_container_width=True,
                            ):
                                st.session_state["nav_selected_tag"] = tg
                                st.session_state["nav_selected_record_id"] = rec_id
                                st.session_state["nav_expand_filter"] = {
                                    "type": "tag",
                                    "value": tg,
                                }
                                st.rerun()

                    link_chunks = []
                    for tg in rec_tags:
                        q_url = _build_google_search_url(tg, period_code=period_code)
                        link_chunks.append(
                            f'<a href="{q_url}" target="_blank" rel="noopener noreferrer" '
                            f'style="color:#38bdf8;font-size:11.5px;text-decoration:none;">📰 #{tg} 뉴스 ↗</a>'
                        )
                    st.markdown(
                        f'<div style="margin:3px 0 5px 2px;">{" &nbsp;·&nbsp; ".join(link_chunks)}</div>',
                        unsafe_allow_html=True,
                    )

                rec_descs = rec.get("tag_descriptions", [])
                for d_idx, desc_txt in enumerate(rec_descs):
                    short_desc = desc_txt if len(desc_txt) <= 48 else desc_txt[:48] + "..."
                    if st.button(
                        f"📌 설명: {short_desc}",
                        key=f"nav_card_desc_{rec_id}_{d_idx}",
                        use_container_width=True,
                    ):
                        st.session_state["nav_selected_record_id"] = rec_id
                        st.session_state["nav_expand_filter"] = {
                            "type": "desc",
                            "value": desc_txt,
                            "source_company": rec["name"],
                        }
                        st.rerun()

                sched_txt = rec.get("schedule", "")
                if sched_txt:
                    short_sched = sched_txt.replace("\n", " ")
                    short_sched = short_sched if len(short_sched) <= 50 else short_sched[:50] + "..."
                    if st.button(
                        f"📅 일정: {short_sched}",
                        key=f"nav_card_sched_{rec_id}",
                        use_container_width=True,
                    ):
                        st.session_state["nav_selected_record_id"] = rec_id
                        st.session_state["nav_expand_filter"] = {
                            "type": "schedule",
                            "value": sched_txt,
                            "source_company": rec["name"],
                        }
                        st.rerun()

                idea_txt = rec.get("idea", "")
                if idea_txt:
                    short_idea = idea_txt.replace("\n", " ")
                    short_idea = short_idea if len(short_idea) <= 52 else short_idea[:52] + "..."
                    if st.button(
                        f"💡 아이디어: {short_idea}",
                        key=f"nav_card_idea_{rec_id}",
                        use_container_width=True,
                    ):
                        st.session_state["nav_selected_record_id"] = rec_id
                        st.session_state["nav_expand_filter"] = {
                            "type": "idea",
                            "value": idea_txt,
                            "source_company": rec["name"],
                        }
                        st.rerun()

                bm_txt = rec.get("bm", "")
                if bm_txt:
                    short_bm = bm_txt.replace("\n", " ")
                    short_bm = short_bm if len(short_bm) <= 52 else short_bm[:52] + "..."
                    if st.button(
                        f"📊 BM: {short_bm}",
                        key=f"nav_card_bm_{rec_id}",
                        use_container_width=True,
                    ):
                        st.session_state["nav_selected_record_id"] = rec_id
                        st.session_state["nav_expand_filter"] = {
                            "type": "bm",
                            "value": bm_txt,
                            "source_company": rec["name"],
                        }
                        st.rerun()

                if rec_vc:
                    short_vc = rec_vc.replace("\n", " ")
                    short_vc = short_vc if len(short_vc) <= 52 else short_vc[:52] + "..."
                    if st.button(
                        f"🔗 밸류체인: {short_vc}",
                        key=f"nav_card_vc_{rec_id}",
                        use_container_width=True,
                    ):
                        st.session_state["nav_selected_record_id"] = rec_id
                        st.session_state["nav_expand_filter"] = {
                            "type": "value_chain",
                            "value": rec_vc,
                            "source_company": rec["name"],
                        }
                        st.rerun()

                spike_txt = rec.get("spike_reason", "")
                if spike_txt:
                    short_spike = spike_txt.replace("\n", " ")
                    short_spike = short_spike if len(short_spike) <= 50 else short_spike[:50] + "..."
                    if st.button(
                        f"⚡ 급등락 원인: {short_spike}",
                        key=f"nav_card_spike_{rec_id}",
                        use_container_width=True,
                    ):
                        st.session_state["nav_selected_record_id"] = rec_id
                        st.session_state["nav_expand_filter"] = {
                            "type": "spike_reason",
                            "value": spike_txt,
                            "source_company": rec["name"],
                        }
                        st.rerun()

                peers_txt = rec.get("peers", "")
                if peers_txt:
                    short_peers = peers_txt.replace("\n", " ")
                    short_peers = short_peers if len(short_peers) <= 50 else short_peers[:50] + "..."
                    if st.button(
                        f"🤝 PEERS: {short_peers}",
                        key=f"nav_card_peers_{rec_id}",
                        use_container_width=True,
                    ):
                        st.session_state["nav_selected_record_id"] = rec_id
                        st.session_state["nav_expand_filter"] = {
                            "type": "peers",
                            "value": peers_txt,
                            "source_company": rec["name"],
                        }
                        st.rerun()

                st.markdown("<hr style='margin:8px 0;border-color:#1e293b;'>", unsafe_allow_html=True)

        exp_state = st.session_state.get("nav_expand_filter")
        if isinstance(exp_state, dict) and exp_state.get("value"):
            exp_type = exp_state.get("type")
            exp_val = str(exp_state.get("value", "")).strip()

            st.markdown("#### 🔍 선택한 항목 연관 내용 확장 보기")
            if exp_type == "wishlists":
                st.info(f"**[{exp_state.get('source_company', '')}] WishLists 전문:**\n\n{exp_val}")
                kw_tokens = [w for w in re.split(r"[\s,/()·\-:]+", exp_val) if len(w) >= 2][:6]
                related = [
                    r
                    for r in records
                    if r.get("name") != exp_state.get("source_company")
                    and (r.get("wishlists") or r.get("industry"))
                    and any(
                        tok.lower() in (r.get("wishlists") or r.get("industry") or "").lower()
                        for tok in kw_tokens
                    )
                ]
                if related:
                    st.markdown(f"**연관 WishLists 키워드 기업 ({len(related)}개):**")
                    for rel in related:
                        st.markdown(
                            f"- **{rel['name']}** ({rel.get('code') or '-'}) | "
                            f"WishLists: {rel.get('wishlists') or rel.get('industry') or '-'}"
                        )
            elif exp_type == "tag":
                related = [r for r in records if exp_val in r.get("tags", [])]
                tag_news_url = _build_google_search_url(exp_val, period_code=period_code)
                st.info(
                    f"**태그 `#{exp_val}` 공유 기업 ({len(related)}개)** — "
                    f"[🌐 구글 뉴스검색 바로가기 ↗]({tag_news_url})"
                )
                for rel in related:
                    rel_w = rel.get("wishlists") or rel.get("industry") or "WishLists 미입력"
                    st.markdown(
                        f"- **{rel['name']}** ({rel_w}) — "
                        f"설명: {' / '.join(rel.get('tag_descriptions', [])) or '-'}"
                    )
            elif exp_type == "desc":
                kw_tokens = [w for w in re.split(r"[\s,/()·]+", exp_val) if len(w) >= 2]
                related = [
                    r
                    for r in records
                    if any(
                        tok.lower()
                        in " ".join(
                            r.get("tag_descriptions", [])
                            + r.get("tags", [])
                            + [
                                r.get("wishlists") or r.get("industry") or "",
                                r.get("schedule", ""),
                                r.get("idea", ""),
                                r.get("bm", ""),
                                r.get("value_chain", ""),
                                r.get("spike_reason", ""),
                                r.get("peers", ""),
                            ]
                        ).lower()
                        for tok in kw_tokens
                    )
                ]
                st.info(f"**선택한 태그 설명 원문:**\n\n> {exp_val}")
                if related:
                    st.markdown(f"**연관 키워드 포함 기업 ({len(related)}개):**")
                    for rel in related:
                        st.markdown(
                            f"- **{rel['name']}** (`{', '.join(rel.get('tags', []))}`): "
                            f"{' / '.join(rel.get('tag_descriptions', [])) or '-'}"
                        )
            elif exp_type == "schedule":
                st.info(f"**[{exp_state.get('source_company', '')}] 일정 메모 전문:**\n\n{exp_val}")
                kw_tokens = [w for w in re.split(r"[\s,/()·\-]+", exp_val) if len(w) >= 2][:6]
                related = [
                    r
                    for r in records
                    if r.get("name") != exp_state.get("source_company")
                    and any(
                        tok.lower()
                        in " ".join(
                            r.get("tags", [])
                            + [
                                r.get("wishlists") or r.get("industry") or "",
                                r.get("schedule", ""),
                                r.get("idea", ""),
                                r.get("bm", ""),
                                r.get("value_chain", ""),
                                r.get("spike_reason", ""),
                                r.get("peers", ""),
                            ]
                        ).lower()
                        for tok in kw_tokens
                    )
                ]
                if related:
                    st.markdown(f"**연관 일정/키워드 기업 ({len(related)}개):**")
                    for rel in related:
                        st.markdown(
                            f"- **{rel['name']}** | 일정: {rel.get('schedule') or '-'}"
                        )
            elif exp_type == "idea":
                st.info(f"**[{exp_state.get('source_company', '')}] 투자아이디어 전문:**\n\n{exp_val}")
                kw_tokens = [w for w in re.split(r"[\s,/()·]+", exp_val) if len(w) >= 2][:6]
                related = [
                    r
                    for r in records
                    if r.get("name") != exp_state.get("source_company")
                    and any(
                        tok.lower()
                        in " ".join(
                            r.get("tags", [])
                            + [
                                r.get("wishlists") or r.get("industry") or "",
                                r.get("schedule", ""),
                                r.get("idea", ""),
                                r.get("bm", ""),
                                r.get("value_chain", ""),
                                r.get("spike_reason", ""),
                                r.get("peers", ""),
                            ]
                        ).lower()
                        for tok in kw_tokens
                    )
                ]
                if related:
                    st.markdown(f"**유사 키워드 연관 기업 ({len(related)}개):**")
                    for rel in related:
                        st.markdown(
                            f"- **{rel['name']}** | 태그: `{', '.join(rel.get('tags', []))}`"
                        )
            elif exp_type == "bm":
                st.info(f"**[{exp_state.get('source_company', '')}] BM 메모 전문:**\n\n{exp_val}")
                kw_tokens = [w for w in re.split(r"[\s,/()·\-:]+", exp_val) if len(w) >= 2][:6]
                related = [
                    r
                    for r in records
                    if r.get("name") != exp_state.get("source_company")
                    and any(
                        tok.lower()
                        in " ".join(
                            r.get("tags", [])
                            + [
                                r.get("bm", ""),
                                r.get("value_chain", ""),
                                r.get("idea", ""),
                                r.get("spike_reason", ""),
                                r.get("peers", ""),
                            ]
                        ).lower()
                        for tok in kw_tokens
                    )
                ]
                if related:
                    st.markdown(f"**유사 BM 키워드 연관 기업 ({len(related)}개):**")
                    for rel in related:
                        st.markdown(
                            f"- **{rel['name']}** | BM: {rel.get('bm') or '-'}"
                        )
            elif exp_type == "value_chain":
                st.info(f"**[{exp_state.get('source_company', '')}] 밸류체인(전방/당사/후방) 전문:**\n\n{exp_val}")
                kw_tokens = [w for w in re.split(r"[\s,/()·\-:]+", exp_val) if len(w) >= 2][:8]
                related = [
                    r
                    for r in records
                    if r.get("name") != exp_state.get("source_company")
                    and any(
                        tok.lower()
                        in " ".join(
                            [
                                r.get("name", ""),
                                r.get("value_chain", ""),
                                r.get("bm", ""),
                                r.get("peers", ""),
                            ]
                            + r.get("tags", [])
                        ).lower()
                        for tok in kw_tokens
                    )
                ]
                if related:
                    st.markdown(f"**연관 밸류체인/후보 기업 ({len(related)}개):**")
                    for rel in related:
                        st.markdown(
                            f"- **{rel['name']}** ({rel.get('code') or '-'}) | "
                            f"밸류체인: {rel.get('value_chain') or '-'}"
                        )
            elif exp_type == "spike_reason":
                st.info(f"**[{exp_state.get('source_company', '')}] 주요가격 급등락 원인 전문:**\n\n{exp_val}")
                kw_tokens = [w for w in re.split(r"[\s,/()·\-:]+", exp_val) if len(w) >= 2][:6]
                related = [
                    r
                    for r in records
                    if r.get("name") != exp_state.get("source_company")
                    and any(
                        tok.lower()
                        in " ".join(
                            r.get("tags", [])
                            + [
                                r.get("spike_reason", ""),
                                r.get("idea", ""),
                                r.get("bm", ""),
                                r.get("value_chain", ""),
                                r.get("peers", ""),
                            ]
                        ).lower()
                        for tok in kw_tokens
                    )
                ]
                if related:
                    st.markdown(f"**유사 급등락 요인 연관 기업 ({len(related)}개):**")
                    for rel in related:
                        st.markdown(
                            f"- **{rel['name']}** | 급등락 원인: {rel.get('spike_reason') or '-'}"
                        )
            elif exp_type == "peers":
                st.info(f"**[{exp_state.get('source_company', '')}] PEERS 메모 전문:**\n\n{exp_val}")
                kw_tokens = [w for w in re.split(r"[\s,/()·\-:]+", exp_val) if len(w) >= 2][:8]
                related = [
                    r
                    for r in records
                    if r.get("name") != exp_state.get("source_company")
                    and any(
                        tok.lower()
                        in " ".join(
                            [
                                r.get("name", ""),
                                r.get("peers", ""),
                                r.get("value_chain", ""),
                                r.get("idea", ""),
                                r.get("bm", ""),
                                r.get("spike_reason", ""),
                            ]
                            + r.get("tags", [])
                        ).lower()
                        for tok in kw_tokens
                    )
                ]
                if related:
                    st.markdown(f"**등록된 연관/PEER 후보 기업 ({len(related)}개):**")
                    for rel in related:
                        st.markdown(
                            f"- **{rel['name']}** ({rel.get('code') or '-'}) | "
                            f"PEERS: {rel.get('peers') or '-'}"
                        )
            elif exp_type == "company":
                sel_obj = next((r for r in records if r["name"] == exp_val), None)
                if sel_obj:
                    sel_w = sel_obj.get("wishlists") or sel_obj.get("industry") or "-"
                    st.info(
                        f"**{sel_obj['name']} ({sel_obj.get('code') or '-'}) 전체 정리**\n\n"
                        f"- **WishLists:** {sel_w}\n"
                        f"- **태그:** {', '.join('#' + t for t in sel_obj.get('tags', []))}\n"
                        f"- **태그 설명:** {' / '.join(sel_obj.get('tag_descriptions', [])) or '-'}\n"
                        f"- **일정:** {sel_obj.get('schedule') or '-'}\n"
                        f"- **투자아이디어:** {sel_obj.get('idea') or '-'}\n"
                        f"- **BM:** {sel_obj.get('bm') or '-'}\n"
                        f"- **밸류체인:** {sel_obj.get('value_chain') or '-'}\n"
                        f"- **주요가격 급등락 원인:** {sel_obj.get('spike_reason') or '-'}\n"
                        f"- **PEERS:** {sel_obj.get('peers') or '-'}"
                    )

    # --------------------------------------------------------------------------
    # 우측: 선택된 기업의 13_RS.py 기반 주가 차트 & FnGuide 재무제표 링크
    # --------------------------------------------------------------------------
    with right_col:
        selected_rec = next(
            (r for r in filtered_records if r["id"] == st.session_state.get("nav_selected_record_id")),
            filtered_records[0],
        )
        sel_code = str(selected_rec.get("code") or "").strip()
        sel_name = str(selected_rec.get("name") or "").strip()
        sel_market = str(selected_rec.get("market") or "KRX").strip()
        sel_wish = str(selected_rec.get("wishlists") or selected_rec.get("industry") or "").strip()

        c_rhead, c_rtf = st.columns([6.5, 3.5])
        with c_rhead:
            st.markdown(f"### 📈 {sel_name} ({sel_code or '코드미상'})")
        with c_rtf:
            chart_tf = st.radio(
                "차트 주기",
                options=["일봉", "주봉"],
                index=1,
                horizontal=True,
                key="nav_right_chart_timeframe",
            )

        st.markdown(
            f"**태그:** {' '.join(f'`#{t}`' for t in selected_rec.get('tags', []))}"
        )
        if sel_wish:
            st.success(f"📝 **WishLists:**\n\n{sel_wish}")
        if selected_rec.get("tag_descriptions"):
            st.caption("📌 " + " / ".join(selected_rec["tag_descriptions"]))
        if selected_rec.get("schedule"):
            st.warning(f"📅 **일정:**\n\n{selected_rec['schedule']}")
        if selected_rec.get("idea"):
            st.info(f"💡 **투자아이디어:**\n\n{selected_rec['idea']}")
        if selected_rec.get("bm"):
            st.info(f"📊 **BM:**\n\n{selected_rec['bm']}")
        if selected_rec.get("value_chain"):
            st.info(f"🔗 **밸류체인 (전방/당사/후방):**\n\n{selected_rec['value_chain']}")
        if selected_rec.get("spike_reason"):
            st.warning(f"⚡ **주요가격 급등락 원인:**\n\n{selected_rec['spike_reason']}")
        if selected_rec.get("peers"):
            st.success(f"🤝 **PEERS:**\n\n{selected_rec['peers']}")

        if not sel_code:
            listing_df = _load_krx_listing()
            resolved_c, _, resolved_m = _resolve_company(sel_name, listing_df)
            sel_code = resolved_c
            if resolved_m:
                sel_market = resolved_m

        if not sel_code:
            st.warning(f"'{sel_name}'의 6자리 종목코드를 찾지 못해 주가 차트를 표시할 수 없습니다. 수정에서 종목코드를 입력해 주세요.")
        else:
            with st.spinner(f"{sel_name} ({chart_tf}) 주가 및 Mansfield RS 분석 중..."):
                kospi_daily = _fetch_index_history("KS11", "^KS11")
                kosdaq_daily = _fetch_index_history("KQ11", "^KQ11")
                ohlcv_df = _fetch_stock_ohlcv_history(sel_code, sel_market)
                chart_item = _prepare_company_item(
                    code=sel_code,
                    name=sel_name,
                    market=sel_market,
                    ohlcv_df=ohlcv_df,
                    kospi_daily=kospi_daily,
                    kosdaq_daily=kosdaq_daily,
                    timeframe=chart_tf,
                )

            now_kst_chart = datetime.now(KST).replace(tzinfo=None)
            bench_series_daily = (
                kosdaq_daily if _is_kosdaq_market(sel_market) else kospi_daily
            )
            bench_lbl_daily = "KOSDAQ" if _is_kosdaq_market(sel_market) else "KOSPI"

            c_b1, c_b2 = st.columns([1.4, 1.0])
            with c_b1:
                blog_months = st.selectbox(
                    "블로그 수집 기간",
                    options=[3, 6, 12],
                    index=1,
                    format_func=lambda m: f"최근 {m}개월",
                    key=f"nav_blog_months_{sel_code}",
                )
            with c_b2:
                blog_only_latest = st.checkbox(
                    "블로그별 최신 1건",
                    value=True,
                    key=f"nav_blog_latest_{sel_code}",
                )

            blog_df = _nav_fetch_company_blogs(
                query=sel_name,
                months=blog_months,
                max_fetch=300,
                only_latest_per_blog=blog_only_latest,
            )

            if chart_item is not None:
                _render_company_header(chart_item)

            fig_4p, brk_4p = _build_naver_style_4panel_chart(
                result_df=blog_df,
                ohlcv_df=ohlcv_df,
                bench_series=bench_series_daily,
                bench_label=bench_lbl_daily,
                keyword=sel_name,
                ticker=sel_code,
                end_date=now_kst_chart,
            )
            st.plotly_chart(
                fig_4p,
                use_container_width=True,
                key=f"nav_4panel_chart_{sel_code}_{blog_months}_{blog_only_latest}",
            )

            st.markdown("---")
            st.subheader(f"📋 블로그 검색 결과 (수집결과목록 · {len(blog_df)}건)")
            client_id_chk, client_secret_chk = _nav_get_naver_credentials()
            if not client_id_chk or not client_secret_chk:
                st.info(
                    "네이버 블로그 API 키(`NAVER_CLIENT_ID`, `NAVER_CLIENT_SECRET`)가 설정되지 않아 "
                    "수집결과목록이 비어 있습니다. Secrets 또는 환경변수에 키를 등록해 주세요."
                )
            elif blog_df.empty:
                st.info(f"최근 {blog_months}개월 내 '{sel_name}' 제목 일치 블로그 검색 결과가 없습니다.")
            else:
                # 블로그 검색 결과: 블로그링크 오른쪽에 저장 체크박스 적용
                h_col1, h_col2, h_col3, h_col4 = st.columns([1.3, 4.7, 1.8, 1.0])
                h_col1.markdown("**날짜**")
                h_col2.markdown("**제목**")
                h_col3.markdown("**블로그링크**")
                h_col4.markdown("**저장**")

                raw_saved_links_map = _fetch_raw_saved_links_from_firebase()
                saved_urls: set[str] = set()
                for sl in raw_saved_links_map.values():
                    if isinstance(sl, dict):
                        u_val = str(sl.get("url") or sl.get("블로그링크") or sl.get("link") or "").strip()
                        if u_val:
                            saved_urls.add(u_val)

                checked_blog_rows: list[dict] = []

                with st.container(height=360):
                    for idx_b, row_b in blog_df.iterrows():
                        b_date = str(row_b.get("날짜") or "").strip()
                        b_title = str(row_b.get("제목") or "").strip()
                        b_url = str(row_b.get("블로그링크") or "").strip()
                        already_saved = bool(b_url and b_url in saved_urls)

                        rc1, rc2, rc3, rc4 = st.columns([1.3, 4.7, 1.8, 1.0])
                        rc1.caption(b_date)
                        rc2.write(b_title)
                        if b_url:
                            rc3.link_button("링크 이동", b_url, use_container_width=True)
                        else:
                            rc3.caption("-")

                        cb_key = f"nav_blog_save_cb_{sel_code}_{idx_b}_{abs(hash(b_url)) % 1000000}"
                        is_checked = rc4.checkbox(
                            "저장",
                            value=False,
                            key=cb_key,
                            label_visibility="collapsed",
                            disabled=already_saved,
                            help="이미 저장된 링크입니다." if already_saved else "선택한 블로그 링크를 저장합니다.",
                        )
                        if already_saved:
                            rc4.caption("저장됨")
                        elif is_checked:
                            checked_blog_rows.append({
                                "날짜": b_date,
                                "제목": b_title,
                                "블로그링크": b_url,
                            })

                if st.button(
                    f"💾 선택 블로그 링크 Firebase 저장 ({len(checked_blog_rows)}건)",
                    key=f"nav_save_blog_links_btn_{sel_code}_{blog_months}_{blog_only_latest}",
                    type="primary",
                    use_container_width=True,
                    disabled=len(checked_blog_rows) == 0,
                ):
                    ok_save, save_msg, added_cnt = _save_blog_links_to_firebase(
                        entries=checked_blog_rows,
                        company_name=sel_name,
                        company_code=sel_code,
                        now_kst=now,
                    )
                    if ok_save:
                        st.session_state["nav_flash_msg"] = (
                            f"✅ **{sel_name}** 블로그 링크 **{added_cnt}건**을 Firebase(`{FIREBASE_BLOG_LINKS_PATH}`)에 저장했습니다 ({save_msg})."
                        )
                    else:
                        st.session_state["nav_flash_msg"] = (
                            f"⚠️ **{sel_name}** 블로그 링크 저장 경고: {save_msg}"
                        )
                    st.rerun()

                # 선택 블로그 링크 저장 버튼 아래: Firebase에서 불러온 해당 기업 저장 블로그 링크 전체 표
                saved_comp_blogs = _load_company_blog_links_from_firebase(sel_code, sel_name)
                st.markdown(f"#### 🗂️ Firebase 저장 블로그 목록 ({sel_name} · {len(saved_comp_blogs)}건)")
                if not saved_comp_blogs:
                    st.caption("Firebase에 저장된 블로그 링크가 아직 없습니다.")
                else:
                    saved_table_rows = [
                        {
                            "날짜": it.get("date", ""),
                            "제목": it.get("title", ""),
                            "블로그링크": it.get("url", ""),
                            "저장일시": it.get("saved_at", ""),
                        }
                        for it in saved_comp_blogs
                    ]
                    st.dataframe(
                        pd.DataFrame(saved_table_rows, columns=["날짜", "제목", "블로그링크", "저장일시"]),
                        use_container_width=True,
                        hide_index=True,
                        column_config={
                            "블로그링크": st.column_config.LinkColumn("블로그링크", display_text="링크 열기"),
                        },
                    )
