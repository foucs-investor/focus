import io
import re
import urllib.parse
from datetime import datetime
import matplotlib.font_manager as fm
import matplotlib.pyplot as plt
import pandas as pd
import requests
import streamlit as st
import FinanceDataReader as fdr
import yfinance as yf

try:
  import plotly.graph_objects as go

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
def create_naver_news_url(keyword, date):
  date_str = date.strftime('%Y.%m.%d')
  encoded_kw = urllib.parse.quote(keyword)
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
  """FinanceDataReader 실패 시 yfinance로 자동 이중화 수집하는 안전 함수"""
  clean_code = str(symbol or '').strip().upper()
  is_index = clean_code in {'KS11', 'KQ11', '^KS11', '^KQ11'}

  if clean_code == '^KS11':
    clean_code = 'KS11'
  elif clean_code == '^KQ11':
    clean_code = 'KQ11'

  try:
    df = fdr.DataReader(clean_code, start_date, end_date)
    if isinstance(df, pd.DataFrame) and not df.empty and 'Close' in df.columns:
      df.index = pd.to_datetime(df.index)
      return df[['Close']].dropna()
  except Exception:
    pass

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
        df = df[['Close']].dropna()
        df.index = pd.to_datetime(df.index)
        if not df.empty:
          return df
    except Exception:
      continue

  return pd.DataFrame()


# ==============================================================================
# 4. 엑셀 보고서 생성 함수 (하이퍼링크 지원)
# ==============================================================================
def create_excel_report(table_data, ticker, company_name):
  output = io.BytesIO()
  if HAS_OPENPYXL:
    wb = Workbook()
    ws = wb.active
    ws.title = '급등락 뉴스'

    headers = ['날짜', '증감율', '네이버 뉴스']
    for col, header in enumerate(headers, 1):
      cell = ws.cell(row=1, column=col, value=header)
      cell.font = Font(bold=True)

    for r_idx, row_data in enumerate(table_data, 2):
      date_str, change, url = row_data
      change_text = (
          f'상승 {change:.2f}%' if change > 0 else f'하락 {abs(change):.2f}%'
      )

      ws.cell(row=r_idx, column=1, value=date_str)
      ws.cell(row=r_idx, column=2, value=change_text)

      link_cell = ws.cell(row=r_idx, column=3, value='네이버 뉴스 보기')
      link_cell.hyperlink = url
      link_cell.font = Font(color='0000FF', underline='single')

    ws.column_dimensions['A'].width = 15
    ws.column_dimensions['B'].width = 15
    ws.column_dimensions['C'].width = 25

    wb.save(output)
    output.seek(0)
  else:
    df_export = pd.DataFrame(table_data, columns=['날짜', '증감율', 'URL'])
    df_export['증감율'] = df_export['증감율'].apply(
        lambda x: f'상승 {x:.2f}%' if x > 0 else f'하락 {abs(x):.2f}%'
    )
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
  """급등/급락 포인트를 클릭하면 해당일 네이버 뉴스 링크가 바로 작동하는 차트 렌더링"""
  if not HAS_PLOTLY:
    fig, ax1 = plt.subplots(figsize=(10, 4.5))
    if not index_data.empty:
      ax1.plot(index_data.index, index_data['Close'], label=index_name, color='black', alpha=0.6)
      ax1.set_xlabel('날짜')
      ax1.set_ylabel(f'{index_name} 종가', color='black')
    ax2 = ax1.twinx() if not index_data.empty else ax1
    ax2.plot(stock_data.index, stock_data['Close'], label=company_name, color='#1f77b4', linewidth=1.2)
    ax2.set_ylabel(f'{company_name} 종가', color='#1f77b4')
    if len(up_days) > 0:
      ax2.scatter(up_days, stock_data.loc[up_days]['Close'], color='red', s=45, label=f'급등 (≥+{threshold}%)', zorder=5)
    if len(down_days) > 0:
      ax2.scatter(down_days, stock_data.loc[down_days]['Close'], color='blue', s=45, label=f'급락 (≤-{threshold}%)', zorder=5)
    plt.title(f'{company_name} ({ticker}) vs {index_name} ({start_year} ~ {end_year})', fontsize=12)
    if not index_data.empty:
      lines1, labels1 = ax1.get_legend_handles_labels()
      lines2, labels2 = ax2.get_legend_handles_labels()
      ax1.legend(lines1 + lines2, labels1 + labels2, loc='upper left')
    else:
      ax2.legend(loc='upper left')
    plt.tight_layout()
    st.pyplot(fig)
    return

  from plotly.subplots import make_subplots

  has_idx = isinstance(index_data, pd.DataFrame) and not index_data.empty and 'Close' in index_data.columns
  fig = make_subplots(specs=[[{'secondary_y': has_idx}]])

  if has_idx:
    fig.add_trace(
        go.Scatter(
            x=index_data.index,
            y=index_data['Close'],
            name=index_name,
            mode='lines',
            line=dict(color='rgba(100, 116, 139, 0.75)', width=1.6),
            hovertemplate=f'{index_name}: %{{y:,.0f}}<br>날짜: %{{x|%Y-%m-%d}}<extra></extra>',
        ),
        secondary_y=False,
    )

  fig.add_trace(
      go.Scatter(
          x=stock_data.index,
          y=stock_data['Close'],
          name=company_name,
          mode='lines',
          line=dict(color='#2563eb', width=2.0),
          hovertemplate=f'{company_name} 종가: %{{y:,.0f}}원<br>날짜: %{{x|%Y-%m-%d}}<extra></extra>',
      ),
      secondary_y=has_idx,
  )

  if len(up_days) > 0:
    up_df = stock_data.loc[up_days]
    up_dates_str = [d.strftime('%Y-%m-%d') for d in up_days]
    up_rets = [float(r * 100) for r in up_df['Return']]
    up_urls = [create_naver_news_url(kw_to_use, d) for d in up_days]
    fig.add_trace(
        go.Scatter(
            x=up_days,
            y=up_df['Close'],
            name=f'급등 (≥+{threshold}%) — 클릭 시 뉴스 열기',
            mode='markers',
            marker=dict(color='#ef4444', size=10, line=dict(color='#ffffff', width=1.2)),
            customdata=list(zip(up_dates_str, up_rets, up_urls)),
            hovertemplate=(
                '<b>🔺 급등일 (클릭하여 뉴스 이동)</b><br>'
                '날짜: %{customdata[0]}<br>'
                '종가: %{y:,.0f}원 (%{customdata[1]:+.2f}%)<extra></extra>'
            ),
        ),
        secondary_y=has_idx,
    )

  if len(down_days) > 0:
    down_df = stock_data.loc[down_days]
    down_dates_str = [d.strftime('%Y-%m-%d') for d in down_days]
    down_rets = [float(r * 100) for r in down_df['Return']]
    down_urls = [create_naver_news_url(kw_to_use, d) for d in down_days]
    fig.add_trace(
        go.Scatter(
            x=down_days,
            y=down_df['Close'],
            name=f'급락 (≤-{threshold}%) — 클릭 시 뉴스 열기',
            mode='markers',
            marker=dict(color='#3b82f6', size=10, line=dict(color='#ffffff', width=1.2)),
            customdata=list(zip(down_dates_str, down_rets, down_urls)),
            hovertemplate=(
                '<b>🔹 급락일 (클릭하여 뉴스 이동)</b><br>'
                '날짜: %{customdata[0]}<br>'
                '종가: %{y:,.0f}원 (%{customdata[1]:+.2f}%)<extra></extra>'
            ),
        ),
        secondary_y=has_idx,
    )

  fig.update_layout(
      title=f'{company_name} ({ticker}) vs {index_name} ({start_year} ~ {end_year})',
      height=460,
      hovermode='closest',
      legend=dict(orientation='h', yanchor='bottom', y=1.02, xanchor='left', x=0),
      margin=dict(l=40, r=40, t=65, b=40),
  )
  if has_idx:
    fig.update_yaxes(title_text=f'{index_name} 종가', secondary_y=False)
    fig.update_yaxes(title_text=f'{company_name} 종가 (원)', secondary_y=True)
  else:
    fig.update_yaxes(title_text=f'{company_name} 종가 (원)', secondary_y=False)

  st.caption('💡 차트의 빨간색(급등) 또는 파란색(급락) 점을 클릭하면 해당 날짜의 네이버 뉴스 링크가 아래에 바로 활성화됩니다.')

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

    if isinstance(pt_custom, (list, tuple)) and len(pt_custom) >= 3:
      d_str, ret_val, news_url = pt_custom[0], float(pt_custom[1]), str(pt_custom[2])
    elif pt_x:
      ts = pd.to_datetime(pt_x)
      d_str = ts.strftime('%Y-%m-%d')
      ret_val = float(stock_data.loc[ts]['Return'] * 100) if ts in stock_data.index and pd.notna(stock_data.loc[ts]['Return']) else 0.0
      news_url = create_naver_news_url(kw_to_use, ts)
    else:
      return

    badge = '🔺 급등' if ret_val >= 0 else '🔹 급락'
    st.success(
        f'**{badge} 선택일: {d_str}** ({ret_val:+.2f}%) — '
        f'[📰 {d_str} 네이버 뉴스 바로 열기 ↗]({news_url})'
    )
    safe_url = news_url.replace("'", "%27")
    st.components.v1.html(
        f"""
        <script>
          (function() {{
            const targetUrl = '{safe_url}';
            if (window.__lastOpenedSpikeUrl !== targetUrl) {{
              window.__lastOpenedSpikeUrl = targetUrl;
              window.open(targetUrl, '_blank', 'noopener,noreferrer');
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
      ' **급등락한 날짜의 네이버 뉴스**를 빠르게 조회합니다.'
  )

  st.subheader('📌 분석 조건 설정')

  col1, col2, col3 = st.columns([1.5, 1, 1])

  with col1:
    company_input = st.text_input(
        '기업명 또는 종목코드',
        value='삼성전자',
        placeholder='예: 삼성전자, 카페24, 005930',
    ).strip()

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
        value=company_input,
        help='기본값은 입력하신 기업명입니다.',
    )

  if st.button('🚀 가격 분석 실행', type='primary', use_container_width=True):
    st.session_state['price_analysis_active'] = True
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
  search_keyword = str(params.get('search_keyword') or company_input)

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

  st.success(
      f'선택 종목: **{company_name}** ({ticker}) | 시장: **{market}** | 비교'
      f' 지수: **{index_name}** | 변동률 기준: **±{threshold}%**'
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

  up_days = stock_data[stock_data['Return'] >= threshold / 100].index
  down_days = stock_data[stock_data['Return'] <= -threshold / 100].index

  st.markdown('---')
  st.subheader('📊 주가 & 지수 추이 및 급등락 포인트')

  kw_to_use = search_keyword if search_keyword else company_name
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
      daily_change = stock_data.loc[date]['Return'] * 100
      url = create_naver_news_url(kw_to_use, date)
      table_data.append([date.strftime('%Y-%m-%d'), daily_change, url])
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

  df = pd.DataFrame(table_data, columns=['날짜', '변동률_raw', '네이버 뉴스'])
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

  show_df = df[['날짜', '증감율', '네이버 뉴스']].copy()
  st.dataframe(
      show_df,
      column_config={
          '날짜': st.column_config.TextColumn('날짜', width='small'),
          '증감율': st.column_config.TextColumn('증감율', width='medium'),
          '네이버 뉴스': st.column_config.LinkColumn(
              '네이버 뉴스', display_text='해당일 뉴스 보기'
          ),
      },
      hide_index=True,
      use_container_width=True,
  )


if __name__ == '__main__':
  render()
