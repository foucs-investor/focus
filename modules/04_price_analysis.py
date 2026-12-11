import io
import re
import urllib.parse
from datetime import datetime
import matplotlib.font_manager as fm
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import requests
import streamlit as st
import FinanceDataReader as fdr
import yfinance as yf

try:
  import plotly.graph_objects as go
  from plotly.subplots import make_subplots

  HAS_PLOTLY = True
except ImportError:
  HAS_PLOTLY = False

# openpyxl 예외 처리 (미설치 시 엑셀 다운로드 fallback 대처)
try:
  from openpyxl import Workbook
  from openpyxl.styles import Font

  HAS_OPENPYXL = True
except ImportError:
  HAS_OPENPYXL = False

# ==============================================================================
# 1. 메뉴명 정의 (자동 로더 인식용)
# ==============================================================================
MENU_NAME = '가격분석'


# ==============================================================================
# 2. 한글 폰트 설정 (OS별 자동 대처)
# ==============================================================================
def set_korean_font():
  import platform

  system_name = platform.system()
  if system_name == 'Windows':
    plt.rc('font', family='Malgun Gothic')
  elif system_name == 'Darwin':  # macOS
    plt.rc('font', family='AppleGothic')
  else:  # Linux / Streamlit Cloud
    font_path = '/usr/share/fonts/truetype/nanum/NanumGothic.ttf'
    try:
      font_name = fm.FontProperties(fname=font_path).get_name()
      plt.rc('font', family=font_name)
    except Exception:
      pass
  plt.rc('axes', unicode_minus=False)


# ==============================================================================
# 3. 데이터 및 티커 탐색 유틸리티 함수
# ==============================================================================
def normalize_naver_news_keyword(keyword: str) -> str:
  """'카페24,메타'처럼 쉼표/공백으로 구분된 키워드를 네이버 뉴스 검색용 공백 구분 문자열로 정리"""
  raw = str(keyword or '').strip()
  if not raw:
    return ''
  parts = [p.strip() for p in re.split(r'[,\n]+', raw) if p.strip()]
  if parts:
    return re.sub(r'\s+', ' ', ' '.join(parts)).strip()
  return re.sub(r'\s+', ' ', raw).strip()


def create_naver_news_url(keyword, date):
  date_str = date.strftime('%Y.%m.%d')
  normalized_kw = normalize_naver_news_keyword(keyword)
  encoded_kw = urllib.parse.quote(normalized_kw)
  return f'https://search.naver.com/search.naver?where=news&query={encoded_kw}&sm=tab_opt&sort=0&photo=0&field=0&pd=3&ds={date_str}&de={date_str}'


def _normalize_market(raw_market: str) -> str:
  m = str(raw_market or '').strip().upper()
  if 'KOSDAQ' in m or '코스닥' in m or m in {'KQ', 'KOSDAQ GLOBAL'}:
    return 'KOSDAQ'
  if 'KOSPI' in m or '코스피' in m or m in {'KS', 'STK', '유가증권'}:
    return 'KOSPI'
  return raw_market.strip() if raw_market else 'KOSPI'


def _normalize_text(val: str) -> str:
  return re.sub(r'\s+', '', str(val or '')).strip().lower()


@st.cache_data(ttl=3600)
def get_krx_listing():
  """KRX 전체 상장 종목 목록 가져오기 (컬럼명 표준화)"""
  try:
    df = fdr.StockListing('KRX')
    if isinstance(df, pd.DataFrame) and not df.empty:
      rename_map = {}
      for col in df.columns:
        c_low = str(col).strip().lower()
        if c_low in {'code', 'symbol', '종목코드'} and 'Code' not in df.columns:
          rename_map[col] = 'Code'
        elif c_low in {'name', '종목명', '기업명'} and 'Name' not in df.columns:
          rename_map[col] = 'Name'
        elif c_low in {'market', '시장구분', '시장'} and 'Market' not in df.columns:
          rename_map[col] = 'Market'
      if rename_map:
        df = df.rename(columns=rename_map)
      if 'Code' in df.columns:
        df['Code'] = df['Code'].astype(str).str.strip().str.zfill(6)
      if 'Name' in df.columns:
        df['Name'] = df['Name'].astype(str).str.strip()
      if 'Market' in df.columns:
        df['Market'] = df['Market'].astype(str).apply(_normalize_market)
      return df
    return pd.DataFrame()
  except Exception:
    return pd.DataFrame()


def _search_naver_autocomplete(query: str, headers: dict):
  """네이버 주식 자동완성 API를 통한 종목 조회"""
  q = str(query or '').strip()
  if not q:
    return None
  try:
    resp = requests.get(
        'https://ac.stock.naver.com/ac',
        params={'q': q, 'target': 'stock'},
        headers=headers,
        timeout=5,
    )
    resp.raise_for_status()
    data = resp.json()
    items = data.get('items') if isinstance(data, dict) else []
    if not isinstance(items, list) or not items:
      return None

    q_norm = _normalize_text(q)
    for it in items:
      code = str(it.get('code', '')).strip().upper()
      name = str(it.get('name', '')).strip()
      mkt = _normalize_market(str(it.get('typeCode', '') or it.get('market', '')))
      if len(code) == 6 and code.isalnum() and name:
        if _normalize_text(name) == q_norm or code.lower() == q_norm:
          return code, name, mkt

    for it in items:
      code = str(it.get('code', '')).strip().upper()
      name = str(it.get('name', '')).strip()
      mkt = _normalize_market(str(it.get('typeCode', '') or it.get('market', '')))
      if len(code) == 6 and code.isalnum() and name:
        return code, name, mkt
  except Exception:
    pass
  return None


@st.cache_data(ttl=3600)
def get_ticker_by_name(company_input: str):
  """기업명 또는 종목코드를 받아 (ticker, formal_name, market) 튜플을 반환합니다."""
  clean_input = str(company_input or '').strip()
  if not clean_input:
    return None, None, 'KOSPI'

  if clean_input.isdigit() and len(clean_input) == 6:
    ticker = clean_input
    name, market = get_company_info(ticker)
    return ticker, name, market

  headers = {
      'User-Agent': (
          'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
          'AppleWebKit/537.36 (KHTML, like Gecko) '
          'Chrome/124.0.0.0 Safari/537.36'
      ),
      'Referer': 'https://m.stock.naver.com/',
  }

  ac_found = _search_naver_autocomplete(clean_input, headers)
  if ac_found:
    return ac_found

  try:
    df_krx = get_krx_listing()
    if not df_krx.empty and 'Code' in df_krx.columns and 'Name' in df_krx.columns:
      norm_input = _normalize_text(clean_input)
      norm_names = df_krx['Name'].astype(str).apply(_normalize_text)

      exact_match = df_krx[norm_names == norm_input]
      if not exact_match.empty:
        row = exact_match.iloc[0]
        market = _normalize_market(row['Market'] if 'Market' in row else 'KOSPI')
        return str(row['Code']).strip(), str(row['Name']).strip(), market

      contains_match = df_krx[
          norm_names.str.contains(re.escape(norm_input), case=False, na=False)
      ]
      if not contains_match.empty:
        row = contains_match.iloc[0]
        market = _normalize_market(row['Market'] if 'Market' in row else 'KOSPI')
        return str(row['Code']).strip(), str(row['Name']).strip(), market
  except Exception:
    pass

  try:
    search_url = f'https://search.naver.com/search.naver?query={urllib.parse.quote(clean_input)}'
    res = requests.get(search_url, headers=headers, timeout=5)

    for pattern in [r'code=([0-9A-Za-z]{6})', r'item/([0-9A-Za-z]{6})', r'/stock/([0-9A-Za-z]{6})']:
      match = re.search(pattern, res.text)
      if match:
        ticker = match.group(1).upper()
        name, market = get_company_info(ticker)
        if name == f'종목_{ticker}':
          name = clean_input
        return ticker, name, market
  except Exception:
    pass

  return None, None, 'KOSPI'


def get_company_info(ticker):
  """티커 6자리로 회사명과 시장 구분 반환"""
  t_clean = str(ticker or '').strip().upper()
  df = get_krx_listing()
  if not df.empty and 'Code' in df.columns:
    match = df[df['Code'].astype(str).str.upper() == t_clean]
    if not match.empty:
      name = str(match['Name'].values[0]).strip() if 'Name' in match.columns else f'종목_{t_clean}'
      market = _normalize_market(
          match['Market'].values[0] if 'Market' in match.columns else 'KOSPI'
      )
      return name, market

  headers = {
      'User-Agent': (
          'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
          'AppleWebKit/537.36 (KHTML, like Gecko) '
          'Chrome/124.0.0.0 Safari/537.36'
      ),
      'Referer': 'https://m.stock.naver.com/',
  }
  ac_found = _search_naver_autocomplete(t_clean, headers)
  if ac_found:
    _, ac_name, ac_mkt = ac_found
    return ac_name, ac_mkt

  return f'종목_{t_clean}', 'KOSPI'


def fetch_price_data(symbol: str, start_date: str, end_date: str):
  """FinanceDataReader 실패 시 yfinance로 자동 이중화 수집하는 안전 함수 (Close, Volume 반환)"""
  clean_code = str(symbol or '').strip().upper()
  is_index = clean_code in {'KS11', 'KQ11', '^KS11', '^KQ11'}

  if clean_code == '^KS11':
    clean_code = 'KS11'
  elif clean_code == '^KQ11':
    clean_code = 'KQ11'

  # 1차 시도: FinanceDataReader
  try:
    df = fdr.DataReader(clean_code, start_date, end_date)
    if isinstance(df, pd.DataFrame) and not df.empty and 'Close' in df.columns:
      df.index = pd.to_datetime(df.index)
      out = pd.DataFrame({'Close': pd.to_numeric(df['Close'], errors='coerce')})
      if 'Volume' in df.columns:
        out['Volume'] = pd.to_numeric(df['Volume'], errors='coerce').fillna(0.0)
      else:
        out['Volume'] = 0.0
      out = out.dropna(subset=['Close'])
      if not out.empty:
        return out
  except Exception:
    pass

  # 2차 시도: yfinance 우회 수집
  yf_candidates = []
  if is_index:
    yf_candidates = ['^KS11'] if clean_code == 'KS11' else ['^KQ11']
  else:
    yf_candidates = [f'{clean_code}.KQ', f'{clean_code}.KS']

  for yf_ticker in yf_candidates:
    try:
      df = yf.download(
          yf_ticker, start=start_date, end=end_date, progress=False
      )
      if df.empty:
        continue

      if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)

      if 'Close' in df.columns:
        df.index = pd.to_datetime(df.index)
        out = pd.DataFrame({'Close': pd.to_numeric(df['Close'], errors='coerce')})
        if 'Volume' in df.columns:
          out['Volume'] = pd.to_numeric(df['Volume'], errors='coerce').fillna(0.0)
        else:
          out['Volume'] = 0.0
        out = out.dropna(subset=['Close'])
        if not out.empty:
          return out
    except Exception:
      continue

  return pd.DataFrame(columns=['Close', 'Volume'])


def _compute_vol_ratio_vs_4w(vol_series: pd.Series, target_date: pd.Timestamp) -> float:
  """해당일 거래량이 직전 4주 평균 거래량 대비 몇 배인지 계산 (일봉 기준 직전 20거래일)"""
  if vol_series is None or vol_series.empty or target_date not in vol_series.index:
    return 0.0
  s = pd.to_numeric(vol_series, errors='coerce').fillna(0.0)
  pos = s.index.get_loc(target_date)
  if isinstance(pos, slice):
    pos = pos.stop - 1
  if isinstance(pos, (np.ndarray, list)):
    pos = int(pos[-1])
  if pos <= 0:
    return 0.0
  curr_vol = float(s.iloc[pos])
  lookback = min(20, pos)
  prior_slice = s.iloc[pos - lookback : pos]
  avg_prior = float(prior_slice.mean()) if not prior_slice.empty else 0.0
  if avg_prior <= 0:
    return 0.0
  return curr_vol / avg_prior


def _compute_rs_series(close_s: pd.Series, index_data: pd.DataFrame) -> pd.Series:
  """시장지수 대비 상대강도(RS, 시작일=100 기준 상대강도 지수) 산출"""
  s_close = pd.to_numeric(close_s, errors='coerce').dropna()
  if s_close.empty:
    return pd.Series(dtype=float)

  s_rel = s_close / float(s_close.iloc[0])
  if isinstance(index_data, pd.DataFrame) and not index_data.empty and 'Close' in index_data.columns:
    idx_s = pd.to_numeric(index_data['Close'], errors='coerce').dropna()
    idx_aligned = idx_s.reindex(s_close.index).ffill().bfill()
    idx_aligned = idx_aligned.replace(0, np.nan)
    if idx_aligned.notna().any():
      idx_first = float(idx_aligned.dropna().iloc[0])
      idx_rel = idx_aligned / idx_first
      rs_vals = (s_rel / idx_rel) * 100.0
      return rs_vals.ffill().bfill()

  return (s_rel * 100.0).ffill().bfill()


def _detect_breakouts_200ma(
    price_s: pd.Series,
    vol_s: pd.Series,
    ma_win: int = 200,
    ma_min: int = 40,
    vol_mult: float = 2.0,
):
  """200MA 상향 돌파 + 직전 4주(20일) 평균 거래량 대비 vol_mult배 이상 돌파 지점 탐지"""
  ma_s = price_s.rolling(window=ma_win, min_periods=ma_min).mean()
  brk_dates = []
  brk_prices = []
  brk_ratios = []

  for pos in range(1, len(price_s)):
    c_prev = float(price_s.iloc[pos - 1])
    c_curr = float(price_s.iloc[pos])
    m_prev = float(ma_s.iloc[pos - 1]) if pd.notna(ma_s.iloc[pos - 1]) else np.nan
    m_curr = float(ma_s.iloc[pos]) if pd.notna(ma_s.iloc[pos]) else np.nan

    if not (np.isfinite(m_prev) and np.isfinite(m_curr)):
      continue
    crossed_up = (c_prev <= m_prev) and (c_curr >= m_curr)
    if not crossed_up:
      continue

    dt_curr = pd.Timestamp(price_s.index[pos])
    ratio = _compute_vol_ratio_vs_4w(vol_s, dt_curr)
    if ratio >= vol_mult:
      brk_dates.append(dt_curr)
      brk_prices.append(c_curr)
      brk_ratios.append(ratio)

  return ma_s, pd.DatetimeIndex(brk_dates), brk_prices, brk_ratios


# ==============================================================================
# 4. 엑셀 보고서 생성 함수 (하이퍼링크 지원)
# ==============================================================================
def create_excel_report(table_data, ticker, company_name):
  output = io.BytesIO()
  if HAS_OPENPYXL:
    wb = Workbook()
    ws = wb.active
    ws.title = '급등락 뉴스'

    headers = ['날짜', '증감율', '네이버 뉴스', '거래량(4주평균비)']
    for col, header in enumerate(headers, 1):
      cell = ws.cell(row=1, column=col, value=header)
      cell.font = Font(bold=True)

    for r_idx, row_data in enumerate(table_data, 2):
      date_str, change, url, vol_ratio_str = row_data
      change_text = (
          f'상승 {change:.2f}%' if change > 0 else f'하락 {abs(change):.2f}%'
      )

      ws.cell(row=r_idx, column=1, value=date_str)
      ws.cell(row=r_idx, column=2, value=change_text)

      link_cell = ws.cell(row=r_idx, column=3, value='네이버 뉴스 보기')
      link_cell.hyperlink = url
      link_cell.font = Font(color='0000FF', underline='single')

      ws.cell(row=r_idx, column=4, value=vol_ratio_str)

    ws.column_dimensions['A'].width = 15
    ws.column_dimensions['B'].width = 16
    ws.column_dimensions['C'].width = 25
    ws.column_dimensions['D'].width = 20

    wb.save(output)
    output.seek(0)
  else:
    df_export = pd.DataFrame(
        table_data, columns=['날짜', '변동률_raw', 'URL', '거래량(4주평균비)']
    )
    df_export['증감율'] = df_export['변동률_raw'].apply(
        lambda x: f'상승 {x:.2f}%' if x > 0 else f'하락 {abs(x):.2f}%'
    )
    df_export = df_export[['날짜', '증감율', 'URL', '거래량(4주평균비)']]
    with pd.ExcelWriter(output) as writer:
      df_export.to_excel(writer, index=False, sheet_name='급등락 뉴스')
    output.seek(0)
  return output


def _render_clickable_spike_chart(
    stock_data: pd.DataFrame,
    index_data: pd.DataFrame,
    up_days: pd.DatetimeIndex,
    down_days: pd.DatetimeIndex,
    company_name: str,
    ticker: str,
    index_name: str,
    start_year: int,
    end_year: int,
    threshold: float,
    kw_to_use: str,
):
  """200MA 돌파 + 최근 돌파일(전 구간 수직선·별도 범례) + 급등/급락 클릭 링크 + 거래량 + RS 차트"""
  close_s = pd.to_numeric(stock_data['Close'], errors='coerce').dropna()
  vol_s = (
      pd.to_numeric(stock_data['Volume'], errors='coerce').reindex(close_s.index).fillna(0.0)
      if 'Volume' in stock_data.columns
      else pd.Series(0.0, index=close_s.index)
  )
  vol_ma20 = vol_s.rolling(window=20, min_periods=1).mean()
  rs_s = _compute_rs_series(close_s, index_data)
  rs_ma50 = rs_s.rolling(window=50, min_periods=10).mean()

  ma_s, brk_dates, brk_prices, brk_ratios = _detect_breakouts_200ma(
      close_s, vol_s, ma_win=200, ma_min=40, vol_mult=2.0
  )

  has_recent_brk = len(brk_dates) > 0
  recent_brk_dt = pd.Timestamp(brk_dates[-1]) if has_recent_brk else None
  recent_brk_str = recent_brk_dt.strftime('%Y-%m-%d') if recent_brk_dt is not None else ''
  recent_brk_px = float(brk_prices[-1]) if has_recent_brk else None
  recent_brk_ratio = float(brk_ratios[-1]) if has_recent_brk else 0.0
  recent_brk_rs = (
      float(rs_s.loc[recent_brk_dt])
      if (has_recent_brk and recent_brk_dt is not None and recent_brk_dt in rs_s.index)
      else None
  )

  prev_brk_dates = brk_dates[:-1] if len(brk_dates) > 1 else pd.DatetimeIndex([])
  prev_brk_prices = brk_prices[:-1] if len(brk_prices) > 1 else []
  prev_brk_ratios = brk_ratios[:-1] if len(brk_ratios) > 1 else []

  prev_close = close_s.shift(1)
  is_up_bar = close_s >= prev_close.fillna(close_s)
  bar_colors_plotly = ['rgba(239, 68, 68, 0.78)' if u else 'rgba(59, 130, 246, 0.78)' for u in is_up_bar]
  bar_colors_mpl = ['#ef4444' if u else '#3b82f6' for u in is_up_bar]

  if not HAS_PLOTLY:
    fig, (ax1, ax_vol, ax_rs) = plt.subplots(
        3,
        1,
        figsize=(10, 7.6),
        sharex=True,
        gridspec_kw={'height_ratios': [3.0, 1.1, 1.3]},
    )
    if not index_data.empty:
      ax1.plot(index_data.index, index_data['Close'], label=index_name, color='black', alpha=0.6)
      ax1.set_ylabel(f'{index_name} 종가', color='black')
    ax2 = ax1.twinx() if not index_data.empty else ax1
    ax2.plot(close_s.index, close_s, label=company_name, color='#1f77b4', linewidth=1.2)
    if not ma_s.dropna().empty:
      ax2.plot(ma_s.index, ma_s, label='200일선 (200MA)', color='#f97316', linestyle='--', linewidth=1.3)
    ax2.set_ylabel(f'{company_name} 종가', color='#1f77b4')
    if len(up_days) > 0:
      ax2.scatter(up_days, stock_data.loc[up_days]['Close'], color='red', s=45, label=f'급등 (≥+{threshold}%)', zorder=5)
    if len(down_days) > 0:
      ax2.scatter(down_days, stock_data.loc[down_days]['Close'], color='blue', s=45, label=f'급락 (≤-{threshold}%)', zorder=5)
    if len(prev_brk_dates) > 0:
      ax2.scatter(prev_brk_dates, prev_brk_prices, marker='^', color='#fde047', edgecolors='#0f172a', s=75, label='돌파 (200MA+거래량≥2배)', zorder=6)
    if has_recent_brk and recent_brk_dt is not None and recent_brk_px is not None:
      ax2.scatter([recent_brk_dt], [recent_brk_px], marker='*', color='#f59e0b', edgecolors='#ffffff', s=180, label=f'최근 돌파일 ({recent_brk_str})', zorder=7)
      for ax_sub in (ax1, ax_vol, ax_rs):
        ax_sub.axvline(recent_brk_dt, color='#f59e0b', linestyle='--', linewidth=1.4)
    ax1.set_title(f'{company_name} ({ticker}) vs {index_name} ({start_year} ~ {end_year})', fontsize=12)
    if not index_data.empty:
      lines1, labels1 = ax1.get_legend_handles_labels()
      lines2, labels2 = ax2.get_legend_handles_labels()
      ax1.legend(lines1 + lines2, labels1 + labels2, loc='upper left')
    else:
      ax2.legend(loc='upper left')

    ax_vol.bar(vol_s.index, vol_s.values, color=bar_colors_mpl, alpha=0.75, width=1.0, label='거래량')
    ax_vol.plot(vol_ma20.index, vol_ma20.values, color='#f59e0b', linewidth=1.2, label='4주(20일) 평균')
    ax_vol.set_ylabel('거래량')
    ax_vol.legend(loc='upper left')

    if not rs_s.empty:
      ax_rs.plot(rs_s.index, rs_s.values, color='#a855f7', linewidth=1.5, label=f'RS (vs {index_name})')
      if not rs_ma50.dropna().empty:
        ax_rs.plot(rs_ma50.index, rs_ma50.values, color='#38bdf8', linestyle='--', linewidth=1.1, label='RS 50일선')
      if has_recent_brk and recent_brk_dt is not None and recent_brk_rs is not None:
        ax_rs.scatter([recent_brk_dt], [recent_brk_rs], marker='*', color='#f59e0b', edgecolors='#ffffff', s=140, zorder=7)
    ax_rs.set_ylabel('RS')
    ax_rs.set_xlabel('날짜')
    ax_rs.legend(loc='upper left')

    plt.tight_layout()
    st.pyplot(fig)
    return

  has_idx = isinstance(index_data, pd.DataFrame) and not index_data.empty and 'Close' in index_data.columns
  fig = make_subplots(
      rows=3,
      cols=1,
      shared_xaxes=True,
      vertical_spacing=0.045,
      row_heights=[0.54, 0.21, 0.25],
      specs=[
          [{'secondary_y': has_idx}],
          [{'secondary_y': False}],
          [{'secondary_y': False}],
      ],
  )

  # 1행: 지수 + 종목 주가 + 200MA + 돌파 + 최근 돌파일(별도 범례) + 급등/급락
  if has_idx:
    fig.add_trace(
        go.Scatter(
            x=index_data.index,
            y=index_data['Close'],
            name=index_name,
            mode='lines',
            line=dict(color='rgba(148, 163, 184, 0.75)', width=1.6),
            hovertemplate=f'{index_name}: %{{y:,.0f}}<br>날짜: %{{x|%Y-%m-%d}}<extra></extra>',
        ),
        row=1,
        col=1,
        secondary_y=False,
    )

  fig.add_trace(
      go.Scatter(
          x=close_s.index,
          y=close_s,
          name=company_name,
          mode='lines',
          line=dict(color='#38bdf8', width=2.0),
          hovertemplate=f'{company_name} 종가: %{{y:,.0f}}원<br>날짜: %{{x|%Y-%m-%d}}<extra></extra>',
      ),
      row=1,
      col=1,
      secondary_y=has_idx,
  )

  if not ma_s.dropna().empty:
    fig.add_trace(
        go.Scatter(
            x=ma_s.index,
            y=ma_s,
            name='200일선 (200MA)',
            mode='lines',
            line=dict(color='#f97316', width=1.7, dash='dash'),
            hovertemplate='날짜: %{x|%Y-%m-%d}<br>200일선(200MA): %{y:,.0f}원<extra></extra>',
        ),
        row=1,
        col=1,
        secondary_y=has_idx,
    )

  if len(prev_brk_dates) > 0:
    prev_brk_strs = [d.strftime('%Y-%m-%d') for d in prev_brk_dates]
    prev_brk_ratio_txts = [f'{r:.1f}배' for r in prev_brk_ratios]
    fig.add_trace(
        go.Scatter(
            x=prev_brk_dates,
            y=prev_brk_prices,
            name='돌파 (200MA 돌파 & 거래량≥2.0배)',
            mode='markers',
            marker=dict(
                symbol='triangle-up',
                size=12,
                color='#fde047',
                line=dict(color='#0f172a', width=1.2),
            ),
            customdata=list(zip(prev_brk_strs, prev_brk_ratio_txts)),
            hovertemplate=(
                '<b>⚡ 200MA 돌파</b><br>'
                '날짜: %{customdata[0]}<br>'
                '종가: %{y:,.0f}원<br>'
                '거래량(4주평균비): %{customdata[1]}<extra></extra>'
            ),
        ),
        row=1,
        col=1,
        secondary_y=has_idx,
    )

  if has_recent_brk and recent_brk_dt is not None and recent_brk_px is not None:
    recent_x_py = recent_brk_dt.to_pydatetime()
    recent_legend_name = f'최근 돌파일 ({recent_brk_str})'
    fig.add_trace(
        go.Scatter(
            x=[recent_x_py],
            y=[recent_brk_px],
            name=recent_legend_name,
            mode='markers',
            marker=dict(
                symbol='star',
                size=17,
                color='#f59e0b',
                line=dict(color='#fef08a', width=1.5),
            ),
            customdata=[[recent_brk_str, f'{recent_brk_ratio:.1f}배']],
            hovertemplate=(
                '<b>🌟 최근 돌파일 (200MA + 거래량≥2.0배)</b><br>'
                '최근 돌파일: %{customdata[0]}<br>'
                '돌파 시점 종가: %{y:,.0f}원<br>'
                '거래량(4주평균비): %{customdata[1]}<extra></extra>'
            ),
        ),
        row=1,
        col=1,
        secondary_y=has_idx,
    )

    # 1행(가격), 2행(거래량), 3행(RS) 세 차트 모두에 최근 돌파일 수직선 관통 표기
    for y_dom in ('y domain', 'y3 domain', 'y4 domain'):
      fig.add_shape(
          type='line',
          x0=recent_x_py,
          x1=recent_x_py,
          y0=0,
          y1=1,
          xref='x',
          yref=y_dom,
          line=dict(color='#f59e0b', width=1.6, dash='dash'),
          opacity=0.92,
          layer='above',
      )

    fig.add_annotation(
        x=0.015,
        y=0.96,
        xref='x domain',
        yref='y domain',
        text=f'<b>최근 돌파일 · {recent_brk_str} ({recent_brk_ratio:.1f}배)</b>',
        showarrow=False,
        xanchor='left',
        yanchor='top',
        bgcolor='#f59e0b',
        bordercolor='#fef08a',
        borderwidth=1.2,
        borderpad=4,
        font=dict(size=11.5, color='#0f172a'),
    )

  if len(up_days) > 0:
    up_df = stock_data.loc[up_days]
    up_dates_str = [d.strftime('%Y-%m-%d') for d in up_days]
    up_rets = [float(r * 100) for r in up_df['Return']]
    up_ratios = [f'{_compute_vol_ratio_vs_4w(vol_s, d):.1f}배' for d in up_days]
    up_urls = [create_naver_news_url(kw_to_use, d) for d in up_days]
    fig.add_trace(
        go.Scatter(
            x=up_days,
            y=up_df['Close'],
            name=f'급등 (≥+{threshold}%) — 클릭 시 뉴스 이동',
            mode='markers',
            marker=dict(color='#ef4444', size=11, line=dict(color='#ffffff', width=1.4)),
            customdata=list(zip(up_dates_str, up_rets, up_urls, up_ratios)),
            hovertemplate=(
                '<b>🔺 급등일 (클릭하여 뉴스 이동)</b><br>'
                '날짜: %{customdata[0]}<br>'
                '종가: %{y:,.0f}원 (%{customdata[1]:+.2f}%)<br>'
                '거래량(4주평균비): %{customdata[3]}<extra></extra>'
            ),
        ),
        row=1,
        col=1,
        secondary_y=has_idx,
    )

  if len(down_days) > 0:
    down_df = stock_data.loc[down_days]
    down_dates_str = [d.strftime('%Y-%m-%d') for d in down_days]
    down_rets = [float(r * 100) for r in down_df['Return']]
    down_ratios = [f'{_compute_vol_ratio_vs_4w(vol_s, d):.1f}배' for d in down_days]
    down_urls = [create_naver_news_url(kw_to_use, d) for d in down_days]
    fig.add_trace(
        go.Scatter(
            x=down_days,
            y=down_df['Close'],
            name=f'급락 (≤-{threshold}%) — 클릭 시 뉴스 이동',
            mode='markers',
            marker=dict(color='#3b82f6', size=11, line=dict(color='#ffffff', width=1.4)),
            customdata=list(zip(down_dates_str, down_rets, down_urls, down_ratios)),
            hovertemplate=(
                '<b>🔹 급락일 (클릭하여 뉴스 이동)</b><br>'
                '날짜: %{customdata[0]}<br>'
                '종가: %{y:,.0f}원 (%{customdata[1]:+.2f}%)<br>'
                '거래량(4주평균비): %{customdata[3]}<extra></extra>'
            ),
        ),
        row=1,
        col=1,
        secondary_y=has_idx,
    )

  # 2행: 거래량 막대 + 4주(20일) 평균 거래량선
  fig.add_trace(
      go.Bar(
          x=vol_s.index,
          y=vol_s.values,
          name='거래량',
          marker_color=bar_colors_plotly,
          hovertemplate='날짜: %{x|%Y-%m-%d}<br>거래량: %{y:,.0f}주<extra></extra>',
      ),
      row=2,
      col=1,
  )
  fig.add_trace(
      go.Scatter(
          x=vol_ma20.index,
          y=vol_ma20.values,
          name='4주(20일) 평균 거래량',
          mode='lines',
          line=dict(color='#facc15', width=1.4),
          hovertemplate='날짜: %{x|%Y-%m-%d}<br>4주(20일) 평균: %{y:,.0f}주<extra></extra>',
      ),
      row=2,
      col=1,
  )

  # 3행: RS (상대강도 지수)
  if not rs_s.empty:
    fig.add_trace(
        go.Scatter(
            x=rs_s.index,
            y=rs_s.values,
            name=f'RS (vs {index_name})',
            mode='lines',
            line=dict(color='#c084fc', width=1.8),
            hovertemplate='날짜: %{x|%Y-%m-%d}<br>RS: %{y:.2f}<extra></extra>',
        ),
        row=3,
        col=1,
    )
    if not rs_ma50.dropna().empty:
      fig.add_trace(
          go.Scatter(
              x=rs_ma50.index,
              y=rs_ma50.values,
              name='RS 50일선',
              mode='lines',
              line=dict(color='#38bdf8', width=1.2, dash='dot'),
              hovertemplate='날짜: %{x|%Y-%m-%d}<br>RS 50일선: %{y:.2f}<extra></extra>',
          ),
          row=3,
          col=1,
      )
    if has_recent_brk and recent_brk_dt is not None and recent_brk_rs is not None:
      fig.add_trace(
          go.Scatter(
              x=[recent_brk_dt.to_pydatetime()],
              y=[recent_brk_rs],
              name=f'최근 돌파일 RS ({recent_brk_str})',
              mode='markers',
              showlegend=False,
              marker=dict(
                  symbol='star',
                  size=14,
                  color='#f59e0b',
                  line=dict(color='#fef08a', width=1.3),
              ),
              hovertemplate=(
                  '<b>🌟 최근 돌파일 RS</b><br>'
                  f'날짜: {recent_brk_str}<br>'
                  'RS: %{y:.2f}<extra></extra>'
              ),
          ),
          row=3,
          col=1,
      )

  brk_summary = (
      f' | 최근 돌파일: {recent_brk_str} ({recent_brk_ratio:.1f}배)'
      if has_recent_brk
      else ' | 기간 내 200MA 돌파 미발생'
  )

  fig.update_layout(
      title=dict(
          text=f'<b>{company_name} ({ticker})</b> vs {index_name} ({start_year} ~ {end_year}){brk_summary}',
          font=dict(color='#f8fafc', size=14),
      ),
      paper_bgcolor='#0f172a',
      plot_bgcolor='#0f172a',
      font=dict(color='#e2e8f0'),
      height=760,
      hovermode='closest',
      bargap=0.15,
      legend=dict(
          orientation='h',
          yanchor='bottom',
          y=1.02,
          xanchor='left',
          x=0,
          font=dict(color='#f8fafc', size=11),
      ),
      margin=dict(l=45, r=45, t=86, b=40),
  )
  fig.update_xaxes(showgrid=True, gridcolor='#1e293b', tickfont=dict(color='#cbd5e1'), row=1, col=1)
  fig.update_xaxes(showgrid=True, gridcolor='#1e293b', tickfont=dict(color='#cbd5e1'), row=2, col=1)
  fig.update_xaxes(showgrid=True, gridcolor='#1e293b', tickfont=dict(color='#cbd5e1'), row=3, col=1)
  if has_idx:
    fig.update_yaxes(
        title_text=f'{index_name} 종가',
        row=1,
        col=1,
        secondary_y=False,
        showgrid=True,
        gridcolor='#1e293b',
        tickfont=dict(color='#cbd5e1'),
    )
    fig.update_yaxes(
        title_text=f'{company_name} 종가 (원)',
        row=1,
        col=1,
        secondary_y=True,
        showgrid=False,
        tickfont=dict(color='#38bdf8'),
    )
  else:
    fig.update_yaxes(
        title_text=f'{company_name} 종가 (원)',
        row=1,
        col=1,
        secondary_y=False,
        showgrid=True,
        gridcolor='#1e293b',
        tickfont=dict(color='#38bdf8'),
    )
  fig.update_yaxes(
      title_text='거래량',
      row=2,
      col=1,
      showgrid=True,
      gridcolor='#1e293b',
      tickfont=dict(color='#cbd5e1'),
  )
  fig.update_yaxes(
      title_text='RS',
      row=3,
      col=1,
      showgrid=True,
      gridcolor='#1e293b',
      tickfont=dict(color='#c084fc'),
  )

  st.caption(
      '💡 차트의 빨간색(급등) 또는 파란색(급락) 점을 클릭할 때마다 아래 선택 카드가 갱신되며, '
      '노란색 점선 세로선과 별표(★)는 <b>최근 돌파일</b>을 가격·거래량·RS 차트에 함께 표기합니다.'
  )

  chart_key = f'spike_chart_{ticker}_{start_year}_{end_year}_{threshold}'
  try:
    event = st.plotly_chart(
        fig,
        use_container_width=True,
        on_select='rerun',
        selection_mode=('points',),
        key=chart_key,
    )
  except TypeError:
    st.plotly_chart(fig, use_container_width=True, key=f'{chart_key}_static')
    return

  selected_points = []
  if event and isinstance(event, dict):
    selected_points = event.get('selection', {}).get('points', []) or []
  elif event is not None and hasattr(event, 'selection'):
    selected_points = getattr(event.selection, 'points', []) or []

  if selected_points:
    pt = selected_points[0]
    pt_x = pt.get('x') if isinstance(pt, dict) else getattr(pt, 'x', None)
    pt_custom = pt.get('customdata') if isinstance(pt, dict) else getattr(pt, 'customdata', None)

    if isinstance(pt_custom, (list, tuple)) and len(pt_custom) >= 4:
      d_str, ret_val, news_url, vol_r_str = (
          pt_custom[0],
          float(pt_custom[1]),
          str(pt_custom[2]),
          str(pt_custom[3]),
      )
    elif isinstance(pt_custom, (list, tuple)) and len(pt_custom) >= 3:
      d_str, ret_val, news_url = pt_custom[0], float(pt_custom[1]), str(pt_custom[2])
      ts_tmp = pd.to_datetime(d_str)
      vol_r_str = f'{_compute_vol_ratio_vs_4w(vol_s, ts_tmp):.1f}배'
    elif pt_x:
      ts = pd.to_datetime(pt_x)
      d_str = ts.strftime('%Y-%m-%d')
      ret_val = (
          float(stock_data.loc[ts]['Return'] * 100)
          if ts in stock_data.index and pd.notna(stock_data.loc[ts]['Return'])
          else 0.0
      )
      vol_r_str = f'{_compute_vol_ratio_vs_4w(vol_s, ts):.1f}배'
      news_url = create_naver_news_url(kw_to_use, ts)
    else:
      return

    click_seq = int(st.session_state.get('spike_click_seq', 0)) + 1
    st.session_state['spike_click_seq'] = click_seq
    st.session_state['last_clicked_spike'] = {
        'seq': click_seq,
        'date': d_str,
        'ret': ret_val,
        'vol_ratio': vol_r_str,
        'url': news_url,
    }

  last_spike = st.session_state.get('last_clicked_spike')
  if isinstance(last_spike, dict) and last_spike.get('date'):
    d_str = last_spike['date']
    ret_val = float(last_spike.get('ret', 0.0))
    vol_r_str = str(last_spike.get('vol_ratio', '0.0배'))
    news_url = str(last_spike.get('url', ''))
    seq_num = int(last_spike.get('seq', 1))

    is_up = ret_val >= 0
    badge_txt = '🔺 급등일 선택' if is_up else '🔹 급락일 선택'
    accent_color = '#f87171' if is_up else '#60a5fa'
    border_color = '#ef4444' if is_up else '#3b82f6'

    st.markdown(
        f"""
        <div style="
            background-color:#111827;
            border:2px solid {border_color};
            border-radius:10px;
            padding:12px 16px;
            margin-top:6px;
            margin-bottom:8px;
            display:flex;
            justify-content:space-between;
            align-items:center;
            flex-wrap:wrap;
            gap:10px;
        ">
            <div style="color:#f9fafb;font-size:14px;line-height:1.5;">
                <span style="color:{accent_color};font-weight:800;">[{badge_txt} #{seq_num}]</span>
                <b>{d_str}</b> &nbsp;|&nbsp;
                변동률: <b style="color:{accent_color};">{ret_val:+.2f}%</b> &nbsp;|&nbsp;
                거래량(4주평균비): <b style="color:#facc15;">{vol_r_str}</b>
            </div>
            <a href="{news_url}" target="_blank" rel="noopener noreferrer" style="
                background-color:#2563eb;
                color:#ffffff;
                padding:6px 14px;
                border-radius:7px;
                font-size:13px;
                font-weight:700;
                text-decoration:none;
                border:1px solid #93c5fd;
            ">📰 {d_str} 네이버 뉴스 열기 ↗</a>
        </div>
        """,
        unsafe_allow_html=True,
    )

    safe_url = news_url.replace("'", "%27")
    st.components.v1.html(
        f"""
        <script>
          (function() {{
            const targetUrl = '{safe_url}';
            const seqToken = '{seq_num}_{d_str}';
            if (window.__lastOpenedSpikeToken !== seqToken) {{
              window.__lastOpenedSpikeToken = seqToken;
              try {{
                window.open(targetUrl, '_blank', 'noopener,noreferrer');
              }} catch (e) {{}}
            }}
          }})();
        </script>
        """,
        height=0,
    )


# ==============================================================================
# 5. Streamlit 화면 메인 랜더링 함수
# ==============================================================================
def render():
  set_korean_font()

  st.title('📈 개별 종목 vs 시장지수 가격 분석 & 급등락 뉴스')
  st.markdown(
      '개별 종목과 지수(KOSPI/KOSDAQ)의 수익률을 비교하고, 설정한 기준 이상으로'
      ' **급등락한 날짜의 네이버 뉴스**와 **4주 평균 대비 거래량 배수**를 조회합니다.'
  )

  st.subheader('📌 분석 조건 설정')

  col1, col2, col3 = st.columns([1.5, 1, 1])

  with col1:
    company_input = st.text_input(
        '기업명 또는 종목코드',
        value='삼성전자',
        key='pa_company_input',
        placeholder='예: 삼성전자, 카페24, 005930',
    ).strip()

  prev_company = st.session_state.get('pa_prev_company_input')
  if prev_company != company_input:
    st.session_state['pa_prev_company_input'] = company_input
    st.session_state['pa_search_keyword_input'] = company_input
  elif 'pa_search_keyword_input' not in st.session_state:
    st.session_state['pa_search_keyword_input'] = company_input

  current_year = datetime.now().year
  with col2:
    start_year = st.number_input(
        '시작 년도', min_value=2000, max_value=current_year, value=2020
    )

  with col3:
    end_year = st.number_input(
        '종료 년도',
        min_value=2000,
        max_value=current_year,
        value=current_year,
    )

  col4, col5 = st.columns([1.5, 1.5])
  with col4:
    threshold = st.number_input(
        '급등락 기준 변동률 (%)',
        min_value=0.5,
        max_value=30.0,
        value=5.0,
        step=0.5,
        help='예: 5.0 선택 시 하루 +5% 이상 상승 또는 -5% 이하 하락한 날을 탐색합니다.',
    )

  with col5:
    search_keyword = st.text_input(
        '네이버 뉴스 검색 키워드',
        key='pa_search_keyword_input',
        help='예: 카페24,메타 처럼 입력하면 해당 키워드로 네이버 뉴스 검색 URL이 생성됩니다.',
    )

  if st.button('🚀 가격 분석 실행', type='primary', use_container_width=True):
    st.session_state['price_analysis_active'] = True
    st.session_state['last_clicked_spike'] = None
    st.session_state['price_analysis_params'] = {
        'company_input': company_input,
        'start_year': int(start_year),
        'end_year': int(end_year),
        'threshold': float(threshold),
        'search_keyword': search_keyword,
    }

  if not st.session_state.get('price_analysis_active'):
    return

  params = st.session_state.get('price_analysis_params') or {}
  company_input = str(params.get('company_input') or '').strip()
  start_year = int(params.get('start_year') or 2020)
  end_year = int(params.get('end_year') or current_year)
  threshold = float(params.get('threshold') or 5.0)
  active_keyword = (
      str(search_keyword).strip()
      if str(search_keyword).strip()
      else str(params.get('search_keyword') or company_input).strip()
  )

  if not company_input:
    st.error('⚠️ 기업명 또는 종목코드를 입력해주세요.')
    return

  if start_year > end_year:
    st.error('⚠️ 시작 년도가 종료 년도보다 클 수 없습니다.')
    return

  with st.spinner(f"'{company_input}' 종목 정보를 조회 중..."):
    ticker, formal_name, market = get_ticker_by_name(company_input)

  if not ticker:
    st.error(
        f"❌ '{company_input}'에 대한 종목코드를 찾을 수 없습니다."
        ' 정확한 기업명이나 6자리 종목코드를 입력해주세요.'
    )
    return

  company_name = formal_name if formal_name else company_input
  start_date = f'{start_year}-01-01'
  end_date = f'{end_year}-12-31'

  index_ticker = 'KS11' if 'KOSDAQ' not in str(market).upper() else 'KQ11'
  index_name = 'KOSPI' if index_ticker == 'KS11' else 'KOSDAQ'

  kw_to_use = active_keyword if active_keyword else company_name
  normalized_kw_display = normalize_naver_news_keyword(kw_to_use)

  st.success(
      f'선택 종목: **{company_name}** ({ticker}) | 시장: **{market}** | 비교'
      f' 지수: **{index_name}** | 변동률 기준: **±{threshold}%** | 뉴스 키워드:'
      f' **{normalized_kw_display}**'
  )

  with st.spinner('주가 및 시장 지수 데이터를 가져오는 중...'):
    stock_data = fetch_price_data(ticker, start_date, end_date)
    index_data = fetch_price_data(index_ticker, start_date, end_date)

  if stock_data.empty:
    st.error(
        f'❌ [{company_name}({ticker})] 종목의 주가 데이터를 불러오지'
        ' 못했습니다. 종목코드를 다시 확인해 주세요.'
    )
    return

  if index_data.empty:
    st.warning(
        f'⚠️ {index_name} 지수 데이터를 불러오지 못해 종목 차트만'
        ' 표시합니다.'
    )

  stock_data = stock_data.copy()
  stock_data['Return'] = stock_data['Close'].pct_change()
  vol_series = (
      pd.to_numeric(stock_data['Volume'], errors='coerce').fillna(0.0)
      if 'Volume' in stock_data.columns
      else pd.Series(0.0, index=stock_data.index)
  )

  up_days = stock_data[stock_data['Return'] >= threshold / 100].index
  down_days = stock_data[stock_data['Return'] <= -threshold / 100].index

  st.markdown('---')
  st.subheader('📊 주가 & 지수 추이 · 돌파(200MA) · 급등락 · 거래량 · RS')

  _render_clickable_spike_chart(
      stock_data=stock_data,
      index_data=index_data,
      up_days=up_days,
      down_days=down_days,
      company_name=company_name,
      ticker=ticker,
      index_name=index_name,
      start_year=start_year,
      end_year=end_year,
      threshold=threshold,
      kw_to_use=kw_to_use,
  )

  table_data = []
  for date in list(up_days) + list(down_days):
    try:
      daily_change = float(stock_data.loc[date]['Return']) * 100
      url = create_naver_news_url(kw_to_use, pd.Timestamp(date))
      vol_ratio_val = _compute_vol_ratio_vs_4w(vol_series, pd.Timestamp(date))
      vol_ratio_str = f'{vol_ratio_val:.1f}배'
      table_data.append([
          pd.Timestamp(date).strftime('%Y-%m-%d'),
          daily_change,
          url,
          vol_ratio_str,
      ])
    except Exception:
      continue

  st.markdown('---')
  st.subheader(
      f'🔔 급등락 날짜 및 네이버 뉴스 검색 ({len(table_data)}건)'
  )

  if not table_data:
    st.info(
        f'선택한 기간 동안 변동률 ±{threshold}% 이상의 급등락 발생일이'
        ' 없습니다.'
    )
    return

  df = pd.DataFrame(
      table_data, columns=['날짜', '변동률_raw', '네이버 뉴스', '거래량(4주평균비)']
  )
  df = df.sort_values(by='날짜', ascending=False)
  df['증감율'] = df['변동률_raw'].apply(
      lambda x: f'🔺 상승 {x:.2f}%' if x > 0 else f'🔹 하락 {abs(x):.2f}%'
  )

  excel_bytes = create_excel_report(table_data, ticker, company_name)
  download_filename = f'stock_news_{ticker}_{start_year}_{end_year}.xlsx'

  st.download_button(
      label='📥 엑셀 파일 다운로드 (하이퍼링크 포함)',
      data=excel_bytes,
      file_name=download_filename,
      mime=(
          'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
      ),
      type='primary',
  )

  st.write('')

  show_df = df[['날짜', '증감율', '네이버 뉴스', '거래량(4주평균비)']].copy()
  st.dataframe(
      show_df,
      column_config={
          '날짜': st.column_config.TextColumn('날짜', width='small'),
          '증감율': st.column_config.TextColumn('증감율', width='medium'),
          '네이버 뉴스': st.column_config.LinkColumn(
              '네이버 뉴스', display_text='해당일 뉴스 보기'
          ),
          '거래량(4주평균비)': st.column_config.TextColumn(
              '거래량(4주평균비)', width='small'
          ),
      },
      hide_index=True,
      use_container_width=True,
  )


if __name__ == '__main__':
  render()
