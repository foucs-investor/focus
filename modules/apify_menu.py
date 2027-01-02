# modules/apify_menu.py
from __future__ import annotations

from datetime import datetime, timedelta
import json
import os
import re
import urllib.request
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

MENU_NAME = "apify"
KST = ZoneInfo("Asia/Seoul")

APIFY_MCP_URL = (
    "https://mcp.apify.com/?tools=actors,docs,oneonlee/korea-stock-themes,apify/web-fetch,apify/web-search"
)
ACTOR_ID = "oneonlee~korea-stock-themes"


def _get_apify_api_key() -> str:
    """Streamlit Secrets의 apify_api 키를 우선 조회하고, 없으면 환경변수로 폴백합니다."""
    try:
        if hasattr(st, "secrets") and "apify_api" in st.secrets:
            val = str(st.secrets["apify_api"] or "").strip()
            if val:
                return val
    except Exception:
        pass
    return (
        os.getenv("apify_api")
        or os.getenv("APIFY_TOKEN")
        or os.getenv("APIFY_API_TOKEN")
        or ""
    ).strip()


def _parse_sse_or_json(raw_txt: str) -> list[object]:
    """SSE(data: ...) 및 일반 JSON 응답을 리스트로 정규화합니다."""
    items: list[object] = []
    for line in (raw_txt or "").splitlines():
        if line.startswith("data:"):
            chunk = line[5:].strip()
            if chunk and chunk != "[DONE]":
                try:
                    items.append(json.loads(chunk))
                except Exception:
                    items.append(chunk)
    if not items and (raw_txt or "").strip():
        try:
            items.append(json.loads(raw_txt.strip()))
        except Exception:
            items.append(raw_txt.strip())
    return items


def _flatten_records(payload: object) -> list[dict]:
    """테마/섹터/종목 응답을 테이블용 레코드 리스트로 변환합니다."""
    rows: list[dict] = []

    def _walk(obj: object, parent_theme: str = "") -> None:
        if isinstance(obj, dict):
            # JSON-RPC content 래퍼 처리
            if "content" in obj and isinstance(obj["content"], list):
                for c in obj["content"]:
                    if isinstance(c, dict) and c.get("type") == "text":
                        txt = str(c.get("text") or "").strip()
                        if txt.startswith(("{", "[")):
                            try:
                                _walk(json.loads(txt), parent_theme)
                                continue
                            except Exception:
                                pass
                        if txt:
                            rows.append({"구분": "텍스트응답", "테마_섹터": parent_theme or "-", "내용": txt[:1000]})
                return

            theme_name = (
                obj.get("theme")
                or obj.get("sector")
                or obj.get("name")
                or obj.get("title")
                or parent_theme
            )
            has_metric = any(k in obj for k in ("changeRate", "change_rate", "returnPct", "return_pct", "leaders", "stocks", "tickers"))
            if has_metric:
                leaders = obj.get("leaders") or obj.get("stocks") or obj.get("tickers") or []
                if isinstance(leaders, list):
                    leaders_str = ", ".join(
                        x.get("name", str(x)) if isinstance(x, dict) else str(x)
                        for x in leaders[:8]
                    )
                else:
                    leaders_str = str(leaders)
                period_val = (
                    obj.get("date")
                    or obj.get("asOf")
                    or obj.get("period")
                    or obj.get("timestamp")
                    or obj.get("updatedAt")
                    or "-"
                )
                rows.append({
                    "기간_기준일": str(period_val),
                    "테마_섹터": str(theme_name or "-"),
                    "등락률(%)": obj.get("changeRate") if obj.get("changeRate") is not None else obj.get("change_rate"),
                    "거래대금": obj.get("turnover") or obj.get("volume") or obj.get("tradingValue"),
                    "주도주_구성종목": leaders_str or "-",
                    "요약": str(obj.get("summary") or obj.get("description") or "")[:300],
                })
            for k, v in obj.items():
                if isinstance(v, (list, dict)) and k not in ("content",):
                    _walk(v, str(theme_name or parent_theme))
        elif isinstance(obj, list):
            for item in obj:
                _walk(item, parent_theme)

    _walk(payload)
    return rows


@st.cache_data(ttl=900, show_spinner=False)
def call_apify_mcp_tool(tool_name: str, arguments: dict, api_key: str, mcp_url: str) -> tuple[list[object], str]:
    """Apify MCP HTTP 엔드포인트에 JSON-RPC tools/call을 요청합니다."""
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "User-Agent": "Mozilla/5.0",
    }
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    rpc_payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {
            "name": tool_name,
            "arguments": arguments,
        },
    }
    req = urllib.request.Request(
        mcp_url,
        data=json.dumps(rpc_payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=25) as resp:
        raw_txt = resp.read().decode("utf-8", errors="ignore")
    return _parse_sse_or_json(raw_txt), raw_txt


@st.cache_data(ttl=900, show_spinner=False)
def call_apify_actor_rest(arguments: dict, api_key: str) -> tuple[list[object], str]:
    """Apify Actor REST API(run-sync-get-dataset-items)로 테마 데이터를 조회합니다."""
    if not api_key:
        return [], ""
    url = f"https://api.apify.com/v2/acts/{ACTOR_ID}/run-sync-get-dataset-items?token={api_key}"
    req = urllib.request.Request(
        url,
        data=json.dumps(arguments).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": "Mozilla/5.0"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        raw_txt = resp.read().decode("utf-8", errors="ignore")
    parsed = json.loads(raw_txt) if raw_txt.strip() else []
    return (parsed if isinstance(parsed, list) else [parsed]), raw_txt



def _filter_last_month(df: pd.DataFrame) -> tuple[pd.DataFrame, str]:
    """기간 컬럼이 있으면 최근 1개월(KST 기준) 데이터만 필터링합니다."""
    if df is None or df.empty:
        return df, "기간 컬럼 없음 (전체 표시)"
    date_cols = [
        c for c in df.columns
        if any(k in str(c).lower() for k in ("date", "time", "날짜", "일자", "기준일", "period", "timestamp"))
    ]
    if not date_cols:
        return df, "기간 컬럼 없음 (전체 섹터 표시)"

    now_dt = datetime.now(KST).replace(tzinfo=None)
    cutoff_dt = now_dt - timedelta(days=31)
    col = date_cols[0]
    parsed = pd.to_datetime(df[col], errors="coerce")
    valid = parsed.notna()
    if not valid.any():
        return df, f"'{col}' 날짜 파싱 불가 (전체 표시)"

    mask = valid & (parsed >= cutoff_dt) & (parsed <= now_dt + timedelta(days=1))
    filtered = df.loc[mask].copy()
    if filtered.empty:
        return df, f"최근 1개월({cutoff_dt.strftime('%Y-%m-%d')}~) 해당 없음 · 전체 표시"
    return filtered, f"최근 1개월({cutoff_dt.strftime('%Y-%m-%d')} ~ {now_dt.strftime('%Y-%m-%d')}, 기준: {col})"


def render() -> None:
    st.markdown(f"## 🌐 {MENU_NAME}")
    st.caption("Apify MCP (`oneonlee/korea-stock-themes`, `apify/web-search`, `apify/web-fetch`) 기반 KRX 테마·섹터 조회 및 다운로드 모듈")

    now_kst = datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S KST")
    api_key = _get_apify_api_key()

    with st.expander("MCP / API 설정", expanded=not bool(api_key)):
        mcp_url = st.text_input("MCP Server URL", value=APIFY_MCP_URL, key="apify_mcp_url")
        tool_choice = st.selectbox(
            "실행 도구",
            options=[
                "oneonlee/korea-stock-themes",
                "apify/web-search",
                "apify/web-fetch",
            ],
            index=0,
            key="apify_tool_choice",
        )
        col1, col2 = st.columns(2)
        with col1:
            query_val = st.text_input("검색어 / 테마 필터 / URL (비워두면 전체 섹터)", value="", key="apify_query_val")
        with col2:
            limit_val = st.number_input("최대 결과 수 (0=전체)", min_value=0, max_value=500, value=0, key="apify_limit_val")
        use_rest_fallback = st.checkbox("테마 조회 시 Apify Actor REST API 폴백 사용", value=True, key="apify_rest_fb")

    if not api_key:
        st.warning("Streamlit Secrets의 `apify_api` 키가 설정되지 않았습니다. (환경변수 `apify_api` 또는 `APIFY_TOKEN`도 지원)")

    run_btn = st.button("🚀 Apify 조회 실행", type="primary", use_container_width=True, key="apify_run_btn")

    if run_btn:
        eff_limit = int(limit_val) if int(limit_val) > 0 else 500
        if tool_choice == "oneonlee/korea-stock-themes":
            args = {"query": query_val.strip(), "allSectors": not bool(query_val.strip()), "limit": eff_limit}
        elif tool_choice == "apify/web-search":
            args = {"query": query_val.strip() or "KRX stock themes", "maxResults": eff_limit}
        else:
            args = {"url": query_val.strip() or "https://finance.naver.com/sise/sise_group.naver?type=theme"}

        parsed_items: list[object] = []
        raw_txt = ""
        source_used = f"MCP ({tool_choice})"
        err_msg = ""

        try:
            parsed_items, raw_txt = call_apify_mcp_tool(tool_choice, args, api_key, mcp_url)
        except Exception as e:
            err_msg = str(e)
            if tool_choice == "oneonlee/korea-stock-themes" and use_rest_fallback and api_key:
                try:
                    parsed_items, raw_txt = call_apify_actor_rest(args, api_key)
                    source_used = f"REST ({ACTOR_ID})"
                    err_msg = ""
                except Exception as e2:
                    err_msg = f"MCP: {err_msg} / REST: {e2}"

        st.session_state["apify_last_result"] = {
            "time": now_kst,
            "source": source_used,
            "tool": tool_choice,
            "args": args,
            "items": parsed_items,
            "raw": raw_txt,
            "error": err_msg,
        }

    last = st.session_state.get("apify_last_result")
    if not last:
        st.info("설정을 확인한 뒤 **🚀 Apify 조회 실행** 버튼을 눌러 주세요.")
        return

    if last.get("error"):
        st.error(f"조회 실패: {last['error']}")

    st.caption(f"출처: `{last['source']}` · 조회시각: `{last['time']}`")

    rows = _flatten_records(last.get("items"))
    df_raw = pd.DataFrame(rows) if rows else pd.DataFrame([{"상태": "응답 데이터 없음", "원문길이": len(last.get("raw") or "")}])
    df_out, period_status = _filter_last_month(df_raw)

    only_last_month = st.checkbox("기간별 자료는 최근 1개월만 표시", value=True, key="apify_1m_filter")
    if not only_last_month:
        df_out = df_raw
        period_status = "전체 기간 표시"

    st.caption(f"표시 범위: `{period_status}` · 총 `{len(df_out)}`개 섹터/항목")
    st.markdown("### 조회 결과 (전체 섹터)")
    st.dataframe(df_out, use_container_width=True, hide_index=True)

    with st.expander("원문 응답 (JSON / SSE)", expanded=False):
        st.code(last.get("raw") or "(빈 응답)", language="json")

    # 다운로드 섹션
    csv_bytes = df_out.to_csv(index=False).encode("utf-8-sig")
    json_payload = {
        "menu_name": MENU_NAME,
        "fetched_at": last["time"],
        "source": last["source"],
        "tool": last["tool"],
        "arguments": last["args"],
        "records": rows,
        "raw": last.get("raw") or "",
    }
    json_bytes = json.dumps(json_payload, ensure_ascii=False, indent=2).encode("utf-8")

    stamp = datetime.now(KST).strftime("%Y%m%d_%H%M%S")
    c1, c2 = st.columns(2)
    with c1:
        st.download_button(
            label="📥 CSV 다운로드 (.csv)",
            data=csv_bytes,
            file_name=f"{MENU_NAME}_themes_{stamp}.csv",
            mime="text/csv",
            use_container_width=True,
            key="apify_dl_csv",
        )
    with c2:
        st.download_button(
            label="📥 JSON 다운로드 (.json)",
            data=json_bytes,
            file_name=f"{MENU_NAME}_themes_{stamp}.json",
            mime="application/json",
            use_container_width=True,
            key="apify_dl_json",
        )


if __name__ == "__main__":
    st.set_page_config(page_title=MENU_NAME, layout="wide")
    render()
