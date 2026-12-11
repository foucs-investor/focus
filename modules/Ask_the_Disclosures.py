import json
import re
import pandas as pd
import requests
import streamlit as st

# ==============================================================================
# 1. 메뉴명 정의 (자동 로더 인식용)
# ==============================================================================
MENU_NAME = '공시에서 물어보기'
FINQUEST_MCP_URL = 'https://mcp.finquest.space/public/mcp'
DEFAULT_KOREA_STOCK_MCP_URL = 'https://github.com/jjlabsio/korea-stock-mcp'
DEFAULT_DART_API_KEY = '730030e29ac752da5c92b237dca76536e6819664'


# ==============================================================================
# 2. MCP (JSON-RPC 2.0 / Streamable HTTP & SSE) 클라이언트 유틸리티
# ==============================================================================
def _parse_mcp_response(resp: requests.Response):
  """JSON 또는 SSE(text/event-stream) 응답을 파싱해 JSON-RPC 페이로드 리스트로 반환"""
  content_type = (resp.headers.get('Content-Type') or '').lower()
  raw_text = resp.text or ''

  if 'text/event-stream' in content_type or 'event:' in raw_text:
    messages = []
    for line in raw_text.splitlines():
      line = line.strip()
      if line.startswith('data:'):
        payload_str = line[len('data:') :].strip()
        if not payload_str or payload_str == '[DONE]':
          continue
        try:
          messages.append(json.loads(payload_str))
        except json.JSONDecodeError:
          continue
    if messages:
      return messages

  try:
    parsed = resp.json()
    return parsed if isinstance(parsed, list) else [parsed]
  except Exception:
    cleaned = raw_text.strip()
    if cleaned:
      return [{'raw_text': cleaned}]
    return []


class MCPHttpClient:
  def __init__(
      self,
      endpoint_url: str,
      server_label: str = 'MCP',
      api_key: str = '',
      timeout: int = 30,
  ):
    self.endpoint_url = (endpoint_url or '').strip()
    self.server_label = server_label
    self.api_key = (api_key or '').strip()
    self.timeout = timeout
    self.session_id = None

  def _headers(self) -> dict:
    headers = {
        'Content-Type': 'application/json',
        'Accept': 'application/json, text/event-stream',
    }
    if self.session_id:
      headers['mcp-session-id'] = self.session_id
    if self.api_key:
      headers['X-API-Key'] = self.api_key
      headers['Authorization'] = f'Bearer {self.api_key}'
    return headers

  def _post_rpc(self, method: str, params: dict | None = None, req_id: int | None = 1):
    if not self.endpoint_url:
      raise ValueError(f'{self.server_label} MCP URL이 비어 있습니다.')

    body = {
        'jsonrpc': '2.0',
        'method': method,
    }
    if params is not None:
      body['params'] = params
    if req_id is not None:
      body['id'] = req_id

    resp = requests.post(
        self.endpoint_url,
        headers=self._headers(),
        json=body,
        timeout=self.timeout,
    )
    resp.raise_for_status()

    for hdr_key in ('mcp-session-id', 'Mcp-Session-Id'):
      if hdr_key in resp.headers and resp.headers[hdr_key]:
        self.session_id = resp.headers[hdr_key]

    return _parse_mcp_response(resp)

  def initialize(self) -> dict:
    msgs = self._post_rpc(
        'initialize',
        params={
            'protocolVersion': '2024-11-05',
            'capabilities': {},
            'clientInfo': {'name': 'streamlit-focus-app', 'version': '1.2.2'},
        },
        req_id=1,
    )
    try:
      self._post_rpc('notifications/initialized', params=None, req_id=None)
    except Exception:
      pass

    for m in msgs:
      if isinstance(m, dict) and 'result' in m:
        return m['result']
      if isinstance(m, dict) and 'error' in m:
        raise RuntimeError(f"[{self.server_label}] MCP 초기화 오류: {m['error']}")
    return {'status': 'connected'}

  def list_tools(self) -> list[dict]:
    msgs = self._post_rpc('tools/list', params={}, req_id=2)
    for m in msgs:
      if isinstance(m, dict) and 'result' in m:
        tools = m['result'].get('tools', [])
        if isinstance(tools, list):
          return tools
      if isinstance(m, dict) and 'error' in m:
        raise RuntimeError(f"[{self.server_label}] 도구 목록 조회 오류: {m['error']}")
    return []

  def call_tool(self, tool_name: str, arguments: dict) -> dict:
    msgs = self._post_rpc(
        'tools/call',
        params={'name': tool_name, 'arguments': arguments},
        req_id=3,
    )
    for m in msgs:
      if isinstance(m, dict) and 'result' in m:
        return m['result']
      if isinstance(m, dict) and 'error' in m:
        raise RuntimeError(f"[{self.server_label}] 도구 실행 오류 ({tool_name}): {m['error']}")
    return {'messages': msgs}


@st.cache_data(ttl=900, show_spinner=False)
def _fetch_all_mcp_tools_cached(
    finquest_url: str,
    korea_stock_url: str,
    dart_api_key: str,
):
  """FinQuest MCP 및 korea-stock-mcp 도구 목록을 자동 조회"""
  all_tools = []
  sessions = {}
  errors = {}

  server_specs = [
      ('FinQuest', finquest_url, ''),
      ('korea-stock-mcp', korea_stock_url, dart_api_key),
  ]

  for label, url, key in server_specs:
    clean_url = (url or '').strip()
    if not clean_url:
      continue
    try:
      client = MCPHttpClient(
          endpoint_url=clean_url, server_label=label, api_key=key
      )
      client.initialize()
      tools = client.list_tools()
      sessions[label] = client.session_id
      for t in tools:
        enriched = dict(t)
        enriched['_server'] = label
        enriched['_url'] = clean_url
        enriched['_api_key'] = key
        all_tools.append(enriched)
    except Exception as e:
      errors[label] = str(e)

  return all_tools, sessions, errors


def _clean_search_query(question: str, company_hint: str = '') -> str:
  """검색 도구에 전달할 핵심 질의 문장을 정제"""
  q = (question or '').strip()
  q = re.split(r'\s*->\s*', q, maxsplit=1)[0].strip()
  q = q.strip('"\'“”‘’').strip()

  c = (company_hint or '').strip()
  if c and c not in q:
    return f'{c} {q}'.strip()
  return q


def _extract_keyword_query(question: str, company_hint: str = '') -> str:
  """문장형 한국어 질문에서 검색 인덱스에 걸리기 쉬운 핵심 명사 키워드만 추출"""
  q = _clean_search_query(question, company_hint)
  q = re.sub(r'[?!.,~]+', ' ', q)
  stopwords = {
      '어떻게', '바뀌었어', '바뀌었는지', '변했는지', '변화', '알려줘', '알려주세요',
      '설명해줘', '설명해주세요', '무엇인가요', '뭐야', '왜', '이유가', '이유를',
      '원인이', '원인을', '동안', '최근', '분기', '회사', '공시', '문장으로',
      '보고서에', '쓴', '출처', '항목과', '같이', '인용합니다', '비중이', '비중은',
      '찾아줘', '찾아주세요', '뽑아줘', '선별해줘', '이면서', '넘게', '늘어난',
      '상승한', '하락한', '주가가', '이상', '이하', '언급한',
  }
  tokens = []
  for tok in q.split():
    cleaned = re.sub(r'(이|가|은|는|을|를|의|에|에서|로|으로|와|과|도|만)$', '', tok)
    if not cleaned or cleaned in stopwords:
      continue
    if cleaned not in tokens:
      tokens.append(cleaned)
  kw = ' '.join(tokens[:5]).strip()
  return kw if kw else q


def _is_empty_mcp_text(text: str) -> bool:
  t = (text or '').strip()
  if not t or t in {'(없음)', '없음', 'None', 'null', '[]', '{}'}:
    return True
  if t.startswith('(검색된 공시 본문이 없습니다'):
    return True
  if '사업보고서 표' in t and '나오는 회사가 없습니다' in t:
    return True
  if 'MCP error -32602' in t or 'Input validation error' in t:
    return True
  return False


def _extract_text_from_tool_result(result: dict) -> str:
  """MCP tools/call result 객체에서 읽기 쉬운 텍스트/JSON을 추출"""
  if not isinstance(result, dict):
    text = str(result or '').strip()
    return text if text else '(응답 없음)'

  parts = []
  content = result.get('content')
  if isinstance(content, list):
    for item in content:
      if not isinstance(item, dict):
        s = str(item or '').strip()
        if s:
          parts.append(s)
        continue
      item_type = item.get('type')
      if item_type == 'text' and item.get('text') is not None:
        t = str(item.get('text')).strip()
        if t:
          parts.append(t)
      elif item_type == 'resource' and isinstance(item.get('resource'), dict):
        res = item['resource']
        t = str(res.get('text') or json.dumps(res, ensure_ascii=False, indent=2)).strip()
        if t:
          parts.append(t)
      else:
        parts.append(json.dumps(item, ensure_ascii=False, indent=2))

  if not parts:
    if result.get('structuredContent') is not None:
      parts.append(json.dumps(result['structuredContent'], ensure_ascii=False, indent=2))
    elif result.get('messages') is not None:
      parts.append(json.dumps(result['messages'], ensure_ascii=False, indent=2))

  joined = '\n\n'.join(parts).strip()
  return joined if joined else '(없음)'


def _get_allowed_enum(tool: dict, prop_name: str) -> list[str]:
  """도구 입력 스키마에서 특정 프로퍼티의 허용 enum 목록을 추출"""
  schema = tool.get('inputSchema') or {}
  props = schema.get('properties') or {}
  prop_def = props.get(prop_name) or {}
  enum_vals = prop_def.get('enum')
  if isinstance(enum_vals, list) and enum_vals:
    return [str(v) for v in enum_vals]
  return []


def _parse_screening_thresholds(question: str) -> dict:
  """질문에서 PER 상한과 영업이익 성장률 하한(%) 등 조건을 추출"""
  q = (question or '').lower()
  per_max = None
  op_growth_min = None

  m_per = re.search(r'per\s*(?:10|([0-9]+(?:\.[0-9]+)?))\s*배?\s*(?:이하|미만|아래)', q)
  if m_per:
    per_max = float(m_per.group(1) or 10.0)
  elif 'per' in q and ('이하' in q or '미만' in q):
    m_num = re.search(r'([0-9]+(?:\.[0-9]+)?)\s*배', q)
    if m_num:
      per_max = float(m_num.group(1))

  m_op = re.search(
      r'(?:영업이익|op)[^\n]{0,25}?([0-9]+(?:\.[0-9]+)?)\s*%\s*(?:이상|초과|넘게|늘어난|증가)',
      q,
  )
  if m_op:
    op_growth_min = float(m_op.group(1))

  return {'per_max': per_max, 'op_growth_min': op_growth_min}


def _extract_records_from_text(text: str) -> list[dict]:
  """도구 응답 텍스트(JSON 또는 마크다운 표)에서 종목 레코드 리스트를 최대한 추출"""
  records = []
  raw = (text or '').strip()
  if not raw or _is_empty_mcp_text(raw):
    return records

  try:
    parsed = json.loads(raw)
    if isinstance(parsed, list):
      return [r for r in parsed if isinstance(r, dict)]
    if isinstance(parsed, dict):
      for key in ('items', 'data', 'results', 'rows', 'stocks', 'companies', 'rankings'):
        val = parsed.get(key)
        if isinstance(val, list) and val and isinstance(val[0], dict):
          return val
  except Exception:
    pass

  lines = [ln.strip() for ln in raw.splitlines() if ln.strip().startswith('|')]
  if len(lines) >= 3:
    headers = [h.strip() for h in lines[0].strip('|').split('|')]
    for ln in lines[2:]:
      if set(ln.replace('|', '').strip()) <= {'-', ':', ' '}:
        continue
      cells = [c.strip() for c in ln.strip('|').split('|')]
      if len(cells) == len(headers):
        records.append(dict(zip(headers, cells)))
  return records


def _to_float_safe(val) -> float | None:
  if val is None:
    return None
  s = str(val).replace(',', '').replace('%', '').replace('배', '').strip()
  if not s or s in {'-', 'N/A', 'nan', 'None', 'null'}:
    return None
  m = re.search(r'-?[0-9]+(?:\.[0-9]+)?', s)
  if not m:
    return None
  try:
    return float(m.group(0))
  except Exception:
    return None


def _run_per_op_growth_screen(
    client: MCPHttpClient,
    tools: list[dict],
    question: str,
) -> tuple[str, dict, dict]:
  """PER 조건 + 영업이익 증가율 조건을 만족하는 종목을 rank 도구 기반으로 조회·필터링"""
  thresholds = _parse_screening_thresholds(question)
  per_max = thresholds['per_max'] if thresholds['per_max'] is not None else 10.0
  op_growth_min = thresholds['op_growth_min'] if thresholds['op_growth_min'] is not None else 30.0

  rank_tool = next((t for t in tools if str(t.get('name')).lower() == 'rank'), None)
  if not rank_tool:
    return (
        '⚠️ 연결된 MCP 도구 중 `rank` 도구가 없습니다. 상단 도구 목록에서 랭킹/재무 도구를 확인해 주세요.',
        {},
        {},
    )

  allowed_by = set(_get_allowed_enum(rank_tool, 'by'))
  per_by = 'per' if (not allowed_by or 'per' in allowed_by) else next(iter(allowed_by), 'per')
  op_by = (
      'op_growth'
      if (not allowed_by or 'op_growth' in allowed_by)
      else ('op' if 'op' in allowed_by else per_by)
  )

  schema = rank_tool.get('inputSchema') or {}
  props = schema.get('properties') or {}
  limit_key = next((k for k in props if k in {'limit', 'top_n', 'top', 'size', 'count'}), None)

  per_args = {'by': per_by}
  op_args = {'by': op_by}
  if limit_key:
    limit_type = (props.get(limit_key) or {}).get('type', 'integer')
    lim_val = 50 if limit_type == 'integer' else '50'
    per_args[limit_key] = lim_val
    op_args[limit_key] = lim_val

  for k, pdef in props.items():
    if k in {'order', 'sort', 'direction'}:
      enum_vals = pdef.get('enum') or []
      asc_cand = next((v for v in enum_vals if 'asc' in str(v).lower()), None)
      desc_cand = next((v for v in enum_vals if 'desc' in str(v).lower()), None)
      if asc_cand is not None:
        per_args[k] = asc_cand
      if desc_cand is not None:
        op_args[k] = desc_cand

  raw_per = client.call_tool('rank', per_args)
  txt_per = _extract_text_from_tool_result(raw_per)

  raw_op = client.call_tool('rank', op_args)
  txt_op = _extract_text_from_tool_result(raw_op)

  recs_per = _extract_records_from_text(txt_per)
  recs_op = _extract_records_from_text(txt_op)

  merged_by_key: dict[str, dict] = {}

  def _key_of(rec: dict) -> str:
    for ck in ('code', 'stock_code', 'ticker', '종목코드', 'name', 'company', '종목명', '기업명'):
      if rec.get(ck):
        return str(rec[ck]).strip()
    return json.dumps(rec, ensure_ascii=False, sort_keys=True)

  def _name_of(rec: dict) -> str:
    for nk in ('name', 'company', '종목명', '기업명', 'code', 'stock_code', 'ticker', '종목코드'):
      if rec.get(nk):
        return str(rec[nk]).strip()
    return '미상'

  for r in recs_per:
    k = _key_of(r)
    entry = merged_by_key.setdefault(k, {'종목': _name_of(r), 'raw': {}})
    entry['raw'].update(r)
    for vk in ('per', 'PER', 'value', 'score', per_by):
      if vk in r:
        v = _to_float_safe(r[vk])
        if v is not None:
          entry['per'] = v
          break

  for r in recs_op:
    k = _key_of(r)
    entry = merged_by_key.setdefault(k, {'종목': _name_of(r), 'raw': {}})
    entry['raw'].update(r)
    for vk in ('op_growth', 'op', 'OP_GROWTH', 'growth', 'value', 'score', op_by):
      if vk in r:
        v = _to_float_safe(r[vk])
        if v is not None:
          entry['op_val'] = v
          break

  matched_rows = []
  for item in merged_by_key.values():
    p_val = item.get('per')
    g_val = item.get('op_val')
    per_ok = (p_val is not None) and (0 < p_val <= per_max)
    op_ok = (g_val is not None) and (g_val >= op_growth_min)
    if per_ok and op_ok:
      matched_rows.append({
          '종목': item['종목'],
          f'PER (≤{per_max:g}배)': round(p_val, 2),
          f'영업이익 성장/지표 (≥{op_growth_min:g}%)': round(g_val, 2),
      })

  summary_parts = [
      f'**필터 기준:** `PER ≤ {per_max:g}배` AND `영업이익 증가율 ≥ {op_growth_min:g}%` '
      f'(호출 인자: `by="{per_by}"`, `by="{op_by}"`)'
  ]

  if matched_rows:
    df_m = pd.DataFrame(matched_rows)
    summary_parts.append(f'### ✅ 조건 충족 종목 ({len(matched_rows)}개)\n' + df_m.to_markdown(index=False))
  else:
    summary_parts.append(
        f'### ℹ️ 조건(`PER ≤ {per_max:g}배` & `영업이익 증가율 ≥ {op_growth_min:g}%`) 동시 충족 종목이 '
        '상위 조회 범위 내에 없습니다. 아래 `rank` 조회 원문을 확인해 주세요.'
    )

  summary_parts.append(f'### [1] `rank(by="{per_by}")` 결과\n{txt_per}')
  summary_parts.append(f'### [2] `rank(by="{op_by}")` 결과\n{txt_op}')

  return '\n\n---\n\n'.join(summary_parts), {'per_call': per_args, 'op_call': op_args}, {
      'per_result': raw_per,
      'op_result': raw_op,
  }


def _is_screening_question(question: str) -> bool:
  """다수 종목을 조건(PER, 영업이익 증가율 등)으로 찾는 스크리닝 질문인지 판별"""
  q = (question or '').lower()
  has_metric = any(k in q for k in ('per', 'pbr', 'roe', '영업이익', '매출', '순이익', '시가총액', '배당'))
  has_filter = any(k in q for k in ('이하', '이상', '초과', '미만', '넘게', '늘어난', '줄어든', '회사', '종목', '찾아'))
  return has_metric and has_filter


def _is_return_screen_question(question: str) -> bool:
  """'최근 1주일간 주가가 30% 이상 상승한 기업' 같은 단기 수익률/등락 조건 탐색 질문인지 판별"""
  q = (question or '').lower()
  has_return_cond = any(k in q for k in ('상승', '하락', '수익률', '등락', '급등', '급락', '%'))
  has_target_list = any(k in q for k in ('기업', '종목', '회사', '찾아', '목록'))
  return has_return_cond and has_target_list


def _is_price_question(question: str) -> bool:
  """주가·시세·수급·거래량·등락률 등 주가 관련 질문인지 판별"""
  q = (question or '').lower()
  price_keywords = (
      '주가', '현재가', '종가', '시가', '고가', '저가', '가격', '시세',
      '수급', '외국인', '기관', '개인', '거래량', '거래대금', '등락', '상승률',
      '하락률', '수익률', '시가총액', '시총', '52주', '신고가', '신저가',
      '차트', '일봉', '주봉', '월봉', '호가', 'stock_price', 'price', 'ohlcv',
  )
  return any(k in q for k in price_keywords)


def _rank_tools_for_question(tools: list[dict], question: str) -> list[dict]:
  """질문 의도에 따라 MCP 도구를 우선순위 순으로 정렬"""
  if not tools:
    return []
  q_low = (question or '').lower()
  is_screening = _is_screening_question(question)
  is_return_screen = _is_return_screen_question(question)
  is_price = _is_price_question(question)
  is_financial = is_screening or any(
      k in q_low for k in ('매출', '영업이익', '순이익', '재무', '실적', '비중', '부문', 'per', 'pbr')
  )

  scored = []
  for idx, t in enumerate(tools):
    server = str(t.get('_server') or '')
    name = str(t.get('name') or '').lower()
    desc = str(t.get('description') or '').lower()
    score = 0

    if name == 'business_search':
      score -= 10
    if name == 'search_filings':
      score -= 2

    if is_return_screen:
      if name == 'rank':
        score += 14
      if name == 'price':
        score -= 12
      if server == 'korea-stock-mcp':
        score += 8
    elif is_price:
      if server == 'korea-stock-mcp':
        score += 15
      if any(k in name for k in ('price', 'quote', 'ohlcv', 'chart', 'supply', 'investor', 'flow', 'volume', 'market', '주가', '시세', '수급')):
        score += 10
      if any(k in desc for k in ('주가', '종가', '현재가', '시세', '수급', '외국인', '기관', '거래량', '가격')):
        score += 6
      if server == 'FinQuest':
        score -= 4
    elif is_screening:
      if server == 'FinQuest':
        score += 6
      if name == 'rank':
        score += 12
      if any(k in name for k in ('screen', 'filter', 'top', 'list', 'market', 'valuation', 'fin', 'metric')):
        score += 8
      if any(k in f'{name} {desc}' for k in ('per', '영업이익', '재무', '종목', '스크리닝', '실적')):
        score += 5
    else:
      if server == 'FinQuest':
        score += 4
      if name == 'search':
        score += 8
      if any(k in name for k in ('ask', 'query', 'question', 'chat', 'answer')):
        score += 5
      if is_financial and any(k in f'{name} {desc}' for k in ('financial', 'finance', 'metric', 'statement', '재무', '실적', '매출')):
        score += 3
      if any(k in desc for k in ('공시', '사업보고서', '분기보고서', 'dart', 'sec', 'filing', 'disclosure')):
        score += 2

    scored.append((score, -idx, t))

  scored.sort(reverse=True)
  return [item[2] for item in scored]


def _default_for_array_prop(prop_name: str, prop_def: dict, stock_code: str, c_clean: str) -> list:
  """스키마가 array인 프로퍼티에 대해 타입에 맞는 기본 리스트를 생성"""
  items_def = prop_def.get('items') or {}
  item_type = items_def.get('type', 'string')
  seed = stock_code or c_clean
  if not seed:
    return []
  if item_type == 'integer':
    return [int(seed)] if seed.isdigit() else []
  if item_type == 'number':
    return [float(seed)] if seed.replace('.', '', 1).isdigit() else []
  return [seed]


def _guess_arguments_from_question(
    tool: dict,
    question: str,
    company_hint: str = '',
    use_keyword_mode: bool = False,
    api_key: str = '',
) -> dict:
  """도구 입력 스키마(properties)를 보고 사용자 질문/종목 힌트/API 키로부터 기본 인자를 채움"""
  schema = tool.get('inputSchema') or {}
  props = schema.get('properties') or {}
  required = set(schema.get('required') or [])
  args = {}

  tool_name_low = str(tool.get('name') or '').lower()
  keyword_mode = use_keyword_mode or ('search' in tool_name_low)
  q_val = (
      _extract_keyword_query(question, company_hint)
      if keyword_mode
      else _clean_search_query(question, company_hint)
  )

  c_clean = (company_hint or '').strip()
  if not c_clean:
    first_tok = _clean_search_query(question, '').split()
    if first_tok and first_tok[0] not in {'최근', '오늘', '어제', '이번주', '지난주', '1주일', '일주일'}:
      cand = re.sub(r'(이|가|은|는|을|를|의)$', '', first_tok[0])
      if len(cand) >= 2:
        c_clean = cand

  code_match = re.search(r'\b(\d{6})\b', f'{c_clean} {question or ""}')
  stock_code = code_match.group(1) if code_match else ''
  effective_key = (api_key or tool.get('_api_key') or '').strip()

  for prop_name, prop_def in props.items():
    p_low = prop_name.lower()
    p_type = prop_def.get('type', 'string')
    enum_vals = prop_def.get('enum')

    # 1) API 키 파라미터 처리
    if any(k in p_low for k in ('api_key', 'apikey', 'dart_key', 'dart_api_key', 'auth_key')):
      if effective_key:
        args[prop_name] = effective_key
      continue

    # 2) enum 제한이 있는 파라미터 처리 (topic, by 등)
    if isinstance(enum_vals, list) and enum_vals:
      enum_strs = [str(v) for v in enum_vals]
      if prop_name == 'topic':
        q_low = (question or '').lower()
        if any(k in q_low for k in ('실적', '영업이익', '매출', '원인', '요인', '드라이버', '성장')) and 'drivers' in enum_strs:
          args[prop_name] = 'drivers'
        elif any(k in q_low for k in ('검토', '분석', '전망', '현황')) and 'mdna' in enum_strs:
          args[prop_name] = 'mdna'
        elif 'business' in enum_strs:
          args[prop_name] = 'business'
        else:
          args[prop_name] = enum_strs[0]
      elif prop_name == 'by':
        q_low = (question or '').lower()
        if 'per' in q_low and 'per' in enum_strs:
          args[prop_name] = 'per'
        elif '영업이익' in q_low and 'op_growth' in enum_strs:
          args[prop_name] = 'op_growth'
        elif '영업이익' in q_low and 'op' in enum_strs:
          args[prop_name] = 'op'
        elif any(k in q_low for k in ('상승', '수익률', '등락', '주간', '월간')):
          ret_cand = next((v for v in enum_strs if 'ret' in v.lower()), None)
          args[prop_name] = ret_cand or enum_strs[0]
        else:
          args[prop_name] = enum_strs[0]
      elif prop_name in required:
        args[prop_name] = enum_strs[0]
      continue

    # 3) 숫자형(integer / number) 스키마는 절대 문자열을 넣지 않음
    if p_type in ('integer', 'number'):
      if prop_name in required:
        args[prop_name] = 20 if p_type == 'integer' else 10.0
      continue

    # 4) 배열형(array) 스키마 처리
    if p_type == 'array':
      arr_val = _default_for_array_prop(prop_name, prop_def, stock_code, c_clean)
      if arr_val or prop_name in required:
        args[prop_name] = arr_val
      continue

    # 5) 문자열/일반 파라미터 처리 (topic은 제외)
    if prop_name != 'topic' and any(
        k in p_low for k in ('query', 'question', 'prompt', 'message', 'text', 'keyword', 'filter')
    ):
      args[prop_name] = q_val
    elif any(k in p_low for k in ('corp_code', 'stock_code', 'ticker', 'code', 'symbol')):
      if stock_code or c_clean:
        args[prop_name] = stock_code or c_clean
    elif any(k in p_low for k in ('company', 'corp', 'name', 'entity', 'stock')):
      if c_clean or stock_code:
        args[prop_name] = c_clean or stock_code
    elif prop_name in required:
      if p_type == 'boolean':
        args[prop_name] = False
      elif p_type == 'object':
        args[prop_name] = {}
      else:
        args[prop_name] = c_clean or q_val

  return args


# ==============================================================================
# 3. Streamlit 화면 메인 렌더링 함수
# ==============================================================================
def render():
  st.title('📄 공시 & 주가에서 물어보기 (FinQuest MCP + korea-stock-mcp)')
  st.caption(
      f'공시/재무 MCP: `{FINQUEST_MCP_URL}` | 주가 MCP: `{DEFAULT_KOREA_STOCK_MCP_URL}`'
  )

  if 'mcp_tools_all' not in st.session_state:
    st.session_state['mcp_tools_all'] = []
  if 'mcp_sessions_map' not in st.session_state:
    st.session_state['mcp_sessions_map'] = {}
  if 'mcp_errors_map' not in st.session_state:
    st.session_state['mcp_errors_map'] = {}
  if 'finquest_qa_history' not in st.session_state:
    st.session_state['finquest_qa_history'] = []

  col_u1, col_u2, col_key, col_btn = st.columns([1.6, 1.6, 1.1, 0.9])
  with col_u1:
    finquest_url = st.text_input(
        'FinQuest MCP URL',
        value=FINQUEST_MCP_URL,
        key='finquest_endpoint_url',
    ).strip()
  with col_u2:
    korea_stock_url = st.text_input(
        'korea-stock-mcp URL',
        value=DEFAULT_KOREA_STOCK_MCP_URL,
        key='korea_stock_endpoint_url',
    ).strip()
  with col_key:
    dart_api_key = st.text_input(
        '전자공시 API Key',
        value=DEFAULT_DART_API_KEY,
        key='korea_stock_dart_api_key',
    ).strip()
  with col_btn:
    st.write('')
    st.write('')
    refresh_clicked = st.button('🔄 MCP 도구 자동 갱신', use_container_width=True)

  active_finquest_url = finquest_url or FINQUEST_MCP_URL
  active_stock_url = korea_stock_url or DEFAULT_KOREA_STOCK_MCP_URL
  active_dart_key = dart_api_key if dart_api_key else DEFAULT_DART_API_KEY

  if refresh_clicked or not st.session_state.get('mcp_tools_all'):
    if refresh_clicked:
      _fetch_all_mcp_tools_cached.clear()
    tools_loaded, sessions_loaded, errors_loaded = _fetch_all_mcp_tools_cached(
        active_finquest_url, active_stock_url, active_dart_key
    )
    st.session_state['mcp_tools_all'] = tools_loaded
    st.session_state['mcp_sessions_map'] = sessions_loaded
    st.session_state['mcp_errors_map'] = errors_loaded
    if refresh_clicked:
      st.success(f'갱신 완료! 총 {len(tools_loaded)}개의 MCP 도구를 불러왔습니다.')

  tools = st.session_state.get('mcp_tools_all') or []
  errors_map = st.session_state.get('mcp_errors_map') or {}

  for srv_label, err_msg in errors_map.items():
    st.caption(f'⚠️ `{srv_label}` 연결 상태: {err_msg}')

  if tools:
    with st.expander(f'🛠️ 자동 연결된 MCP 도구 목록 ({len(tools)}개)', expanded=False):
      tool_rows = []
      for t in tools:
        schema = t.get('inputSchema') or {}
        props = schema.get('properties') or {}
        required = set(schema.get('required') or [])
        param_desc = ', '.join(
            f"{k}{'*' if k in required else ''}({v.get('type', 'any')})"
            for k, v in props.items()
        )
        tool_rows.append({
            '서버': t.get('_server', ''),
            '도구명': t.get('name', ''),
            '설명': t.get('description', ''),
            '입력 파라미터 (*필수)': param_desc,
        })
      st.dataframe(pd.DataFrame(tool_rows), hide_index=True, use_container_width=True)

  st.markdown('---')
  st.subheader('💬 공시 & 주가 기반 질의하기')

  tab_quick, tab_custom = st.tabs(['빠른 질문(자동 도구 매칭)', '도구 직접 선택 & 인자 입력'])

  with tab_quick:
    c1, c2 = st.columns([1.2, 2.8])
    with c1:
      company_hint = st.text_input(
          '종목명 또는 종목코드 (선택)',
          placeholder='예: 삼성전자, 기아, 005930',
          key='finquest_company_hint',
      ).strip()
    with c2:
      question = st.text_input(
          '공시 또는 주가에 대해 궁금한 점',
          placeholder='예: 테슬라를 언급한 회사 찾아줘',
          key='finquest_question_input',
      ).strip()

    if st.button('🚀 질문 실행하기', type='primary', use_container_width=True):
      if not question:
        st.warning('질문을 먼저 입력해주세요.')
      else:
        with st.spinner('연결된 MCP 도구로 주가 및 공시 데이터를 조회 중...'):
          try:
            if not tools:
              tools, sessions_loaded, errors_loaded = _fetch_all_mcp_tools_cached(
                  active_finquest_url, active_stock_url, active_dart_key
              )
              st.session_state['mcp_tools_all'] = tools
              st.session_state['mcp_sessions_map'] = sessions_loaded
              st.session_state['mcp_errors_map'] = errors_loaded

            if _is_screening_question(question):
              finquest_client = MCPHttpClient(
                  endpoint_url=active_finquest_url, server_label='FinQuest'
              )
              finquest_client.session_id = (st.session_state.get('mcp_sessions_map') or {}).get('FinQuest')
              finquest_client.initialize()
              answer_text, used_args, raw_res = _run_per_op_growth_screen(
                  finquest_client, tools, question
              )
              tool_label = 'FinQuest:rank (PER + 영업이익 성장률)'
            else:
              ranked_tools = _rank_tools_for_question(tools, question)
              used_tool_labels = []
              collected_blocks = []
              used_args = {}
              raw_res = {}

              for cand_tool in ranked_tools[:3]:
                t_name = cand_tool.get('name')
                srv_name = cand_tool.get('_server', 'MCP')
                srv_url = cand_tool.get('_url') or (
                    active_stock_url if srv_name == 'korea-stock-mcp' else active_finquest_url
                )
                srv_key = active_dart_key if srv_name == 'korea-stock-mcp' else ''
                if not t_name or not srv_url:
                  continue

                args_try = _guess_arguments_from_question(
                    cand_tool,
                    question,
                    company_hint,
                    use_keyword_mode=True,
                    api_key=srv_key,
                )
                used_args = args_try
                client = MCPHttpClient(
                    endpoint_url=srv_url, server_label=srv_name, api_key=srv_key
                )
                client.session_id = (st.session_state.get('mcp_sessions_map') or {}).get(srv_name)
                client.initialize()
                try:
                  res_try = client.call_tool(t_name, args_try)
                  raw_res = res_try
                  txt = _extract_text_from_tool_result(res_try)
                except Exception as tool_err:
                  txt = f'⚠️ {tool_err}'
                  raw_res = {'error': str(tool_err)}

                used_tool_labels.append(f'{srv_name}:{t_name}')

                if not _is_empty_mcp_text(txt):
                  collected_blocks.append(f'### [{srv_name} · {t_name}]\n{txt}')
                  break

              answer_text = (
                  '\n\n---\n\n'.join(collected_blocks)
                  if collected_blocks
                  else '⚠️ 검색 결과가 `(없음)`으로 반환되었습니다. 종목명이나 질문을 조정해 다시 시도해 보세요.'
              )
              tool_label = ', '.join(used_tool_labels) if used_tool_labels else '없음'

            st.session_state['finquest_qa_history'].insert(
                0,
                {
                    'question': question,
                    'company': company_hint,
                    'tool': tool_label,
                    'args': used_args,
                    'answer': answer_text,
                    'raw_result': raw_res,
                },
            )
          except Exception as e:
            st.error(f'질의 실행 중 오류가 발생했습니다: {e}')

  with tab_custom:
    if tools:
      display_names = [
          f"[{t.get('_server', 'MCP')}] {t.get('name', f'tool_{i}')}"
          for i, t in enumerate(tools)
      ]
      chosen_display = st.selectbox('실행할 MCP 도구 선택', options=display_names, key='finquest_chosen_tool')
      chosen_idx = display_names.index(chosen_display)
      chosen_tool = tools[chosen_idx]
      chosen_name = chosen_tool.get('name')
      chosen_srv = chosen_tool.get('_server', 'MCP')
      chosen_url = chosen_tool.get('_url') or (
          active_stock_url if chosen_srv == 'korea-stock-mcp' else active_finquest_url
      )
      chosen_key = active_dart_key if chosen_srv == 'korea-stock-mcp' else ''

      st.caption(f"서버: `{chosen_srv}` | 설명: {chosen_tool.get('description') or '설명 없음'}")

      default_args = _guess_arguments_from_question(
          chosen_tool,
          st.session_state.get('finquest_question_input', ''),
          st.session_state.get('finquest_company_hint', ''),
          use_keyword_mode=False,
          api_key=chosen_key,
      )
      args_json_str = st.text_area(
          '도구 입력 인자 (JSON)',
          value=json.dumps(default_args, ensure_ascii=False, indent=2),
          height=160,
          key='finquest_custom_args_json',
      )

      if st.button('▶️ 선택한 도구 실행', use_container_width=True):
        try:
          parsed_args = json.loads(args_json_str)
          if not isinstance(parsed_args, dict):
            raise ValueError('인자는 JSON 객체({}) 형태여야 합니다.')
        except Exception as e:
          st.error(f'JSON 인자 파싱 오류: {e}')
        else:
          with st.spinner(f"'{chosen_display}' 실행 중..."):
            try:
              client = MCPHttpClient(
                  endpoint_url=chosen_url, server_label=chosen_srv, api_key=chosen_key
              )
              client.session_id = (st.session_state.get('mcp_sessions_map') or {}).get(chosen_srv)
              client.initialize()
              raw_res = client.call_tool(chosen_name, parsed_args)
              answer_text = _extract_text_from_tool_result(raw_res)
              st.session_state['finquest_qa_history'].insert(
                  0,
                  {
                      'question': f'[{chosen_display}] 직접 실행',
                      'company': '',
                      'tool': chosen_display,
                      'args': parsed_args,
                      'answer': answer_text,
                      'raw_result': raw_res,
                  },
              )
            except Exception as e:
              st.error(f'도구 실행 오류: {e}')
    else:
      st.info('MCP 도구 목록을 자동으로 불러오는 중입니다.')

  history = st.session_state.get('finquest_qa_history') or []
  if history:
    st.markdown('---')
    st.subheader('📌 조회 결과')
    for idx, item in enumerate(history):
      title_prefix = f"[{item['company']}] " if item.get('company') else ''
      with st.container(border=True):
        st.markdown(f"**Q. {title_prefix}{item['question']}**")
        st.caption(f"사용 도구: `{item['tool']}` | 전달 인자: `{json.dumps(item['args'], ensure_ascii=False)}`")
        st.markdown(item['answer'])
        if 'raw_result' in item:
          with st.expander('원본 MCP 응답 확인', expanded=False):
            st.json(item['raw_result'])


if __name__ == '__main__':
  render()
