from datetime import datetime
import io
import re
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

MENU_NAME = "전종목 WICS"
KST = ZoneInfo("Asia/Seoul")

# WI26 (WiseIndex 26개 산업분류) 표준 섹터 정의
# (코드, 대분류, 대표 중분류, 대표 소분류, 매칭 키워드)
WI26_SECTORS = [
    ("WI26_01", "에너지", "에너지장비및서비스", "석유가스탐사생산", ["에너지", "정유", "석유", "가스", "태양광", "풍력", "신재생"]),
    ("WI26_02", "화학", "기초화학", "정밀화학", ["화학", "소재", "비료", "페인트", "도료", "고무", "플라스틱", "석유화학"]),
    ("WI26_03", "비철금속", "비철금속", "귀금속및광물", ["비철", "알루미늄", "아연", "동", "니켈", "리튬", "광물"]),
    ("WI26_04", "철강", "철강", "특수강및금속제품", ["철강", "제철", "강관", "스테인리스", "금속"]),
    ("WI26_05", "건설", "건설및엔지니어링", "주택건축", ["건설", "건축", "토목", "시멘트", "레미콘", "건자재", "인테리어"]),
    ("WI26_06", "기계", "기계", "산업기계및공작기계", ["기계", "로봇", "공작기계", "베어링", "농기계", "산업재"]),
    ("WI26_07", "조선", "조선", "선박건조및해양", ["조선", "선박", "해양플랜트", "기자재"]),
    ("WI26_08", "상사·자본재", "무역과상사", "종합상사", ["상사", "무역", "자본재", "유통장비"]),
    ("WI26_09", "운송", "항공화물및물류", "해운및육상운송", ["운송", "물류", "택배", "해운", "항공", "철도", "항만"]),
    ("WI26_10", "자동차", "자동차", "자동차부품", ["자동차", "차량", "타이어", "전장", "모빌리티"]),
    ("WI26_11", "섬유·의복", "섬유의류및신발", "의류및패션잡화", ["섬유", "의복", "의류", "패션", "신발", "피혁"]),
    ("WI26_12", "내구소비재·의류", "가정용품", "가전및생활용품", ["가전", "가구", "주방", "생활용품", "내구소비재"]),
    ("WI26_13", "호텔·레저", "호텔레스토랑및레저", "카지노및여행", ["호텔", "레저", "여행", "카지노", "리조트", "골프"]),
    ("WI26_14", "미디어·엔터", "미디어", "엔터테인먼트", ["미디어", "방송", "영화", "엔터", "음악", "게임", "광고", "콘텐츠"]),
    ("WI26_15", "소매", "백화점및일반소매", "온라인쇼핑", ["소매", "유통", "백화점", "마트", "홈쇼핑", "이커머스"]),
    ("WI26_16", "필수소비재", "식품", "음료및생활필수품", ["식품", "음료", "주류", "제과", "낙농", "필수소비재", "담배"]),
    ("WI26_17", "건강관리", "제약과생물공학", "의료기기및서비스", ["제약", "바이오", "건강관리", "헬스케어", "의료기기", "병원", "진단"]),
    ("WI26_18", "은행", "은행", "상업은행", ["은행", "금융지주"]),
    ("WI26_19", "증권", "증권", "투자은행및중개", ["증권", "선물"]),
    ("WI26_20", "보험", "보험", "생명및손해보험", ["보험", "손해보험", "생명보험"]),
    ("WI26_21", "기타금융", "다각화된금융", "캐피탈및자산운용", ["금융", "캐피탈", "카드", "저축은행", "창투", "리츠", "부동산신탁"]),
    ("WI26_22", "소프트웨어", "소프트웨어", "IT서비스및보안", ["소프트웨어", "SW", "SI", "IT서비스", "클라우드", "보안", "AI", "플랫폼"]),
    ("WI26_23", "IT하드웨어", "컴퓨터및주변기기", "전자부품및장비", ["IT", "전자부품", "디스플레이", "PCB", "카메라모듈", "통신장비", "하드웨어"]),
    ("WI26_24", "반도체", "반도체와반도체장비", "메모리및파운드리", ["반도체", "파운드리", "패키징", "웨이퍼", "소부장"]),
    ("WI26_25", "통신서비스", "통신서비스", "유무선통신", ["통신", "이동통신", "인터넷서비스"]),
    ("WI26_26", "유틸리티", "전력및가스유틸리티", "수도및환경", ["유틸리티", "전력", "전기", "가스공급", "상수도", "환경", "폐기물"]),
]

WI26_BY_CODE = {item[0]: item for item in WI26_SECTORS}
WI26_BY_LARGE = {item[1]: item for item in WI26_SECTORS}


def _normalize_code(val) -> str:
    s = str(val or "").strip()
    if s.endswith(".0"):
        s = s[:-2]
    s = re.sub(r"[^0-9A-Za-z]", "", s)
    return s.zfill(6) if s else ""


def _normalize_market(raw_val: str) -> str:
    v = str(raw_val or "").strip().upper()
    if v in ("1", "KOSPI", "유가증권", "코스피", "STK") or "KOSPI" in v or "유가" in v or "코스피" in v:
        return "KOSPI"
    if v in ("2", "KOSDAQ", "코스닥", "KSQ") or "KOSDAQ" in v or "코스닥" in v:
        return "KOSDAQ"
    if "KONEX" in v or "코넥스" in v:
        return "KONEX"
    return v or "기타"


def _read_table_file(uploaded_file) -> pd.DataFrame:
    name = uploaded_file.name.lower()
    if name.endswith(".csv"):
        return pd.read_csv(uploaded_file, dtype=str)
    return pd.read_excel(uploaded_file, dtype=str)


def _read_base_stocks(uploaded_file) -> pd.DataFrame:
    df = _read_table_file(uploaded_file)
    if df is None or df.empty:
        return pd.DataFrame()

    cols = list(df.columns)
    code_col = next((c for c in cols if "종목코드" in str(c) or "코드" in str(c)), cols[0])
    name_col = next((c for c in cols if "종목명" in str(c) or "기업명" in str(c)), cols[1] if len(cols) > 1 else cols[0])
    mkt_col = next((c for c in cols if "시장구분" in str(c) or "시장" in str(c)), cols[2] if len(cols) > 2 else None)
    sector_col = next(
        (c for c in cols if any(k in str(c) for k in ("섹터", "업종", "WICS", "WI26", "대분류"))),
        cols[3] if len(cols) > 3 else None,
    )

    out = pd.DataFrame()
    out["종목코드"] = df[code_col].apply(_normalize_code)
    out["종목명"] = df[name_col].fillna("").astype(str).str.strip()
    out["시장구분"] = df[mkt_col].fillna("").astype(str).str.strip().apply(_normalize_market) if mkt_col else "기타"
    out["원본_섹터"] = df[sector_col].fillna("").astype(str).str.strip() if sector_col else ""

    for ec in [c for c in cols if c not in {code_col, name_col, mkt_col, sector_col}]:
        out[ec] = df[ec].fillna("").astype(str).str.strip()

    return out[out["종목코드"] != ""].drop_duplicates(subset=["종목코드"], keep="first").reset_index(drop=True)


def _read_wi26_master(uploaded_file) -> dict[str, dict]:
    df = _read_table_file(uploaded_file)
    if df is None or df.empty:
        return {}
    cols = list(df.columns)
    code_col = next((c for c in cols if "종목코드" in str(c) or "코드" in str(c)), cols[0])
    code_wi_col = next((c for c in cols if "WI26" in str(c) and "코드" in str(c)), None)
    l_col = next((c for c in cols if "대분류" in str(c) or "섹터" in str(c)), None)
    m_col = next((c for c in cols if "중분류" in str(c)), None)
    s_col = next((c for c in cols if "소분류" in str(c)), None)

    mapping: dict[str, dict] = {}
    for _, row in df.iterrows():
        code = _normalize_code(row[code_col])
        if not code:
            continue
        mapping[code] = {
            "WI26_코드": str(row[code_wi_col]).strip() if code_wi_col else "",
            "대분류": str(row[l_col]).strip() if l_col else "",
            "중분류": str(row[m_col]).strip() if m_col else "",
            "소분류": str(row[s_col]).strip() if s_col else "",
        }
    return mapping


def _infer_wi26_from_text(name: str, raw_sector: str) -> tuple[str, str, str, str, str]:
    """
    업로드된 종목명과 원본 섹터 텍스트를 WI26 26개 산업분류에 매칭합니다.
    반환: (wi26_코드, 대분류, 중분류, 소분류, 분류출처)
    """
    sec_clean = re.sub(r"^WICS\s*", "", str(raw_sector or ""), flags=re.IGNORECASE).strip()
    haystack = f"{sec_clean} {name}".lower()

    # 1) 정확 대분류명 일치
    if sec_clean in WI26_BY_LARGE:
        wi_code, large, mid, small, _ = WI26_BY_LARGE[sec_clean]
        return wi_code, large, mid, small, "WI26_직접매칭"

    # 2) 키워드 기반 WI26 섹터 매칭
    best_match = None
    best_score = 0
    for wi_code, large, mid, small, keywords in WI26_SECTORS:
        score = sum(1 for kw in keywords if kw.lower() in haystack)
        if score > best_score:
            best_score = score
            best_match = (wi_code, large, mid, small)

    if best_match and best_score > 0:
        wi_code, large, mid, small = best_match
        return wi_code, large, mid, small, "WI26_추정"

    # 3) 매칭 실패 시 원본 섹터 보존
    fallback_large = sec_clean or "미분류"
    return "WI26_미분류", fallback_large, "미분류", "미분류", "원본보존"


def apply_wi26_classification(df_base: pd.DataFrame, master_map: dict[str, dict]) -> pd.DataFrame:
    rows = []
    for _, row in df_base.iterrows():
        code = row["종목코드"]
        name = str(row.get("종목명", "")).strip()
        mkt = _normalize_market(row.get("시장구분", ""))
        raw_sector = str(row.get("원본_섹터", "")).strip()

        m = master_map.get(code)
        if m and (m.get("대분류") or m.get("중분류") or m.get("소분류")):
            large_cat = m.get("대분류") or "미분류"
            wi_meta = WI26_BY_LARGE.get(large_cat)
            wi_code = m.get("WI26_코드") or (wi_meta[0] if wi_meta else "WI26_마스터")
            mid_cat = m.get("중분류") or (wi_meta[2] if wi_meta else "미분류")
            small_cat = m.get("소분류") or (wi_meta[3] if wi_meta else mid_cat)
            source = "WI26_마스터"
        else:
            wi_code, large_cat, mid_cat, small_cat, source = _infer_wi26_from_text(name, raw_sector)

        rec = {
            "종목코드": code,
            "종목명": name,
            "시장구분": mkt,
            "대분류": large_cat,
            "중분류": mid_cat,
            "소분류": small_cat,
            "WI26_코드": wi_code,
            "분류출처": source,
            "원본_섹터": raw_sector,
        }
        for col in df_base.columns:
            if col not in rec:
                rec[col] = row[col]
        rows.append(rec)

    return pd.DataFrame(rows)


def to_excel_bytes(df: pd.DataFrame, sheet_name: str = "전종목_WICS_WI26") -> io.BytesIO:
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name=sheet_name)
        ws = writer.sheets[sheet_name]

        from openpyxl.styles import Alignment, Font, PatternFill

        header_fill = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
        header_font = Font(color="FFFFFF", bold=True)
        for cell in ws[1]:
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center")

        widths = {
            "A": 12,  # 종목코드
            "B": 26,  # 종목명
            "C": 12,  # 시장구분
            "D": 18,  # 대분류
            "E": 24,  # 중분류
            "F": 24,  # 소분류
            "G": 14,  # WI26_코드
            "H": 14,  # 분류출처
            "I": 16,  # 원본_섹터
        }
        for col_idx in range(1, ws.max_column + 1):
            col_letter = ws.cell(row=1, column=col_idx).column_letter
            ws.column_dimensions[col_letter].width = widths.get(col_letter, 16)

        for r in range(2, ws.max_row + 1):
            ws.cell(row=r, column=1).number_format = "@"

        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions

    output.seek(0)
    return output


def render():
    st.title(f"🏷️ {MENU_NAME}")
    st.caption(
        "업로드한 전종목 엑셀(A: 종목코드, B: 종목명, C: 시장구분, D: 섹터)을 기준으로 "
        "**WI26 산업분류 체계**에 맞춰 **대분류 · 중분류 · 소분류**를 채우고 "
        "`전종목_WICS_오늘날짜.xlsx`로 다운로드합니다."
    )

    u1, u2 = st.columns(2)
    with u1:
        base_file = st.file_uploader(
            "기본 전종목 엑셀/CSV 업로드 (필수)",
            type=["xlsx", "xls", "csv"],
            key="wi26_base_file",
        )
    with u2:
        master_file = st.file_uploader(
            "WI26 공식 마스터 파일 업로드 (선택: 최우선 적용)",
            type=["xlsx", "xls", "csv"],
            key="wi26_master_file",
        )

    if base_file is None:
        st.info("기본 전종목 엑셀(.xlsx) 또는 CSV 파일을 업로드해 주세요.")
        with st.expander("WI26 26개 산업분류 기준표 보기"):
            ref_df = pd.DataFrame(
                [(c, l, m, s) for c, l, m, s, _ in WI26_SECTORS],
                columns=["WI26_코드", "대분류", "대표_중분류", "대표_소분류"],
            )
            st.dataframe(ref_df, use_container_width=True, height=360)
        return

    df_base = _read_base_stocks(base_file)
    if df_base.empty:
        st.error("업로드 파일에서 종목 데이터를 읽지 못했습니다.")
        return

    master_map = _read_wi26_master(master_file) if master_file is not None else {}
    df_result = apply_wi26_classification(df_base, master_map)

    # 필터 UI
    f1, f2, f3 = st.columns(3)
    with f1:
        sel_mkt = st.selectbox("시장구분", ["전체"] + sorted(df_result["시장구분"].unique().tolist()))
    with f2:
        sel_src = st.selectbox("분류출처", ["전체"] + sorted(df_result["분류출처"].unique().tolist()))
    with f3:
        kw = st.text_input("종목코드 / 종목명 / 분류 검색", placeholder="예: 삼성전자, 반도체, 제약")

    filtered = df_result.copy()
    if sel_mkt != "전체":
        filtered = filtered[filtered["시장구분"] == sel_mkt]
    if sel_src != "전체":
        filtered = filtered[filtered["분류출처"] == sel_src]
    if kw.strip():
        q = kw.strip()
        mask = (
            filtered["종목코드"].str.contains(q, case=False, na=False)
            | filtered["종목명"].str.contains(q, case=False, na=False)
            | filtered["대분류"].str.contains(q, case=False, na=False)
            | filtered["중분류"].str.contains(q, case=False, na=False)
            | filtered["소분류"].str.contains(q, case=False, na=False)
        )
        filtered = filtered[mask]

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("전체 종목수", f"{len(df_result):,}개")
    m2.metric("WI26 마스터 확정", f"{(df_result['분류출처'] == 'WI26_마스터').sum():,}개")
    m3.metric("WI26 매칭/추정", f"{df_result['분류출처'].isin(['WI26_직접매칭', 'WI26_추정']).sum():,}개")
    m4.metric("원본보존(검수대상)", f"{(df_result['분류출처'] == '원본보존').sum():,}개")

    today_str = datetime.now(KST).strftime("%Y%m%d")
    excel_filename = f"전종목_WICS_{today_str}.xlsx"
    st.download_button(
        label=f"📥 엑셀 다운로드 ({excel_filename})",
        data=to_excel_bytes(filtered),
        file_name=excel_filename,
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        type="primary",
    )

    st.dataframe(filtered, use_container_width=True, height=560)


if __name__ == "__main__":
    st.set_page_config(page_title=MENU_NAME, layout="wide")
    render()
