import json
import re
import pandas as pd
import requests
import streamlit as st

# ==============================================================================
# 1. 메뉴명 정의 (자동 로더 인식용)
# ==============================================================================
MENU_NAME = '공시에서 물어보기'
MCP_SERVER_URL = 'https://mcp.finquest.space/public/mcp'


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


class FinQuestMCPClient:
  def __init__(self, endpoint_url: str = MCP_SERVER_URL, timeout: int = 30):
    self.endpoint_url = endpoint_url.strip()
    self.timeout = timeout
    self.session_id = None

  def _headers(self) -> dict:
    headers = {
        'Content-Type': 'application/json',
        'Accept': 'application/json, text/event-stream',
    }
    if self.session_id:
      headers['mcp-session-id'] = self.session_id
    return headers

  def _post_rpc(self, method: str, params: dict | None = None, req_id: int | None = 1):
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
            'clientInfo': {'name': 'streamlit-focus-app', 'version': '1.0.0'},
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
        raise RuntimeError(f"MCP 초기화 오류: {m['error']}")
    return {'status': 'connected'}

  def list_tools(self) -> list[dict]:
    msgs = self._post_rpc('tools/list', params={}, req_id=2)
    for m in msgs:
      if isinstance(m, dict) and 'result' in m:
        tools = m['result'].get('tools', [])
        if isinstance(tools, list):
          return tools
      if isinstance(m, dict) and 'error' in m:
        raise RuntimeError(f"도구 목록 조회 오류: {m['error']}")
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
        raise RuntimeError(f"도구 실행 오류 ({tool_name}): {m['error']}")
    return {'messages': msgs}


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
  # 물음표/마침표 및 흔한 서술어·조사 패턴 축약
  q = re.sub(r'[?!.,~]+', ' ', q)
  stopwords = [
      '어떻게', '바뀌었어', '바뀌었는지', '변했는지', '변화', '알려줘', '알려주세요',
      '설명해줘', '설명해주세요', '무엇인가요', '뭐야', '왜', '이유가', '이유를',
      '원인이', '원인을', '동안', '최근', '분기', '회사', '공시', '문장으로',
      '보고서에', '쓴', '출처', '항목과', '같이', '인용합니다', '비중이', '비중은',
  ]
  tokens = []
  for tok in q.split():
    cleaned = re.sub(r'(이|가|은|는|을|를|의|에|에서|로|으로|와|과|도|만)$', '', tok)
    if not cleaned or cleaned in stopwords:
      continue
    if cleaned not in tokens:
      tokens.append(cleaned)
  kw = ' '.join(tokens[:4]).strip()
  return kw if kw else q


def _is_empty_mcp_text(text: str) -> bool:
  t = (text or '').strip()
  return t in {'', '(없음)', '없음', 'None', 'null', '[]', '{}'} or t.startswith('(검색된 공시 본문이 없습니다')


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
  if _is_empty_mcp_text(joined):
    if result.get('isError'):
      return '(도구 실행 중 오류 응답이 반환되었습니다.)'
    return '(없음)'
  return joined


def _choose_best_tool(tools: list[dict], question: str) -> dict:
  """질문 의도와 도구 이름/설명을 비교해 가장 적합한 MCP 도구를 선택"""
  if not tools:
    return {}
  q_low = (question or '').lower()

  # 재무제표/실적 수치 질의인지, 일반 공시 검색인지 구분
  is_financial_q = any(
      k in q_low for k in ('매출', '영업이익', '순이익', '재무', '실적', '비중', '부문', '자산', '부채', '현금흐름')
  )
  best_tool = tools[0]
  best_score = -1

  for t in tools:
    name = str(t.get('name') or '').lower()
    desc = str(t.get('description') or '').lower()
    score = 0
    if any(k in name for k in ('ask', 'query', 'question', 'chat', 'answer')):
      score += 5
    if any(k in name for k in ('search', 'find', 'filing', 'disclosure', 'report', 'document')):
      score += 4
    if is_financial_q and any(k in f'{name} {desc}' for k in ('financial', 'finance', 'metric', 'statement', '재무', '실적', '매출')):
      score += 3
    if any(k in desc for k in ('공시', '사업보고서', '분기보고서', 'dart', 'sec', 'filing', 'disclosure')):
      score += 2
    if score > best_score:
      best_score = score
      best_tool = t

  return best_tool


def _guess_arguments_from_question(
    tool: dict,
    question: str,
    company_hint: str = '',
    use_keyword_mode: bool = False,
) -> dict:
  """도구 입력 스키마(properties)를 보고 사용자 질문/종목 힌트로부터 기본 인자를 채움"""
  schema = tool.get('inputSchema') or {}
  props = schema.get('properties') or {}
  required = set(schema.get('required') or [])
  args = {}

  tool_name_low = str(tool.get('name') or '').lower()
  # search 계열 도구는 기본적으로 핵심 키워드 형태가 잘 맞음
  keyword_mode = use_keyword_mode or ('search' in tool_name_low)
  q_val = (
      _extract_keyword_query(question, company_hint)
      if keyword_mode
      else _clean_search_query(question, company_hint)
  )

  c_clean = (company_hint or '').strip()
  if not c_clean:
    first_tok = _clean_search_query(question, '').split()
    if first_tok:
      c_clean = re.sub(r'(이|가|은|는|을|를|의)$', '', first_tok[0])

  code_match = re.search(r'\b(\d{6})\b', f'{c_clean} {question or ""}')
  stock_code = code_match.group(1) if code_match else ''

  for prop_name, prop_def in props.items():
    p_low = prop_name.lower()
    p_type = prop_def.get('type', 'string')

    if any(k in p_low for k in ('query', 'question', 'prompt', 'message', 'text', 'keyword', 'topic')):
      args[prop_name] = q_val
    elif any(k in p_low for k in ('corp_code', 'stock_code', 'ticker', 'code', 'symbol')) and stock_code:
      args[prop_name] = stock_code
    elif any(k in p_low for k in ('company', 'corp', 'name', 'entity')):
      if c_clean:
        args[prop_name] = c_clean
      elif stock_code:
        args[prop_name] = stock_code
    elif prop_name in required:
      if p_type == 'integer':
        args[prop_name] = 10
      elif p_type == 'number':
        args[prop_name] = 1.0
      elif p_type == 'boolean':
        args[prop_name] = False
      elif p_type == 'array':
        args[prop_name] = []
      elif p_type == 'object':
        args[prop_name] = {}
      else:
        args[prop_name] = q_val or c_clean

  return args


# ==============================================================================
# 3. Streamlit 화면 메인 렌더링 함수
# ==============================================================================
def render():
  st.title('📄 공시에서 물어보기 (FinQuest MCP)')
  st.caption(f'연결 엔드포인트: `{MCP_SERVER_URL}`')

  if 'finquest_tools' not in st.session_state:
    st.session_state['finquest_tools'] = []
  if 'finquest_session_id' not in st.session_state:
    st.session_state['finquest_session_id'] = None
  if 'finquest_qa_history' not in st.session_state:
    st.session_state['finquest_qa_history'] = []

  col_top1, col_top2 = st.columns([2, 1])
  with col_top1:
    endpoint_url = st.text_input(
        'MCP 서버 URL',
        value=MCP_SERVER_URL,
        key='finquest_endpoint_url',
    ).strip()
  with col_top2:
    st.write('')
    st.write('')
    connect_clicked = st.button('🔌 MCP 도구 불러오기', use_container_width=True)

  if connect_clicked or not st.session_state['finquest_tools']:
    with st.spinner('FinQuest MCP 서버에서 사용 가능한 도구를 불러오는 중...'):
      try:
        client = FinQuestMCPClient(endpoint_url=endpoint_url or MCP_SERVER_URL)
        client.initialize()
        tools = client.list_tools()
        st.session_state['finquest_tools'] = tools
        st.session_state['finquest_session_id'] = client.session_id
        if connect_clicked:
          st.success(f'연결 성공! 총 {len(tools)}개의 공시/리서치 도구를 불러왔습니다.')
      except Exception as e:
        if connect_clicked:
          st.error(f'MCP 서버 연결 또는 도구 목록 조회 실패: {e}')

  tools = st.session_state.get('finquest_tools') or []

  if tools:
    with st.expander(f'🛠️ 연결된 MCP 도구 목록 및 스키마 ({len(tools)}개)', expanded=False):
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
            '도구명': t.get('name', ''),
            '설명': t.get('description', ''),
            '입력 파라미터 (*필수)': param_desc,
        })
      st.dataframe(pd.DataFrame(tool_rows), hide_index=True, use_container_width=True)

  st.markdown('---')
  st.subheader('💬 공시 기반 질의하기')

  tab_quick, tab_custom = st.tabs(['빠른 질문(자동 도구 매칭)', '도구 직접 선택 & 인자 입력'])

  with tab_quick:
    c1, c2 = st.columns([1.2, 2.8])
    with c1:
      company_hint = st.text_input(
          '종목명 또는 종목코드 (선택)',
          placeholder='예: 기아, 삼성전자, 000270',
          key='finquest_company_hint',
      ).strip()
    with c2:
      question = st.text_input(
          '공시 내용에 대해 궁금한 점',
          placeholder='예: 기아 지역별 매출 비중이 5년 동안 어떻게 바뀌었어?',
          key='finquest_question_input',
      ).strip()

    if st.button('🚀 공시에 질문하기', type='primary', use_container_width=True):
      if not question:
        st.warning('질문을 먼저 입력해주세요.')
      elif not tools:
        st.error('불러온 MCP 도구가 없습니다. 상단의 [MCP 도구 불러오기]를 먼저 눌러주세요.')
      else:
        selected_tool = _choose_best_tool(tools, question)
        tool_name = selected_tool.get('name')

        # 1차: 정제된 질의/키워드로 호출
        inferred_args = _guess_arguments_from_question(
            selected_tool, question, company_hint, use_keyword_mode=True
        )
        with st.spinner(f"'{tool_name}' 도구로 공시를 조회 중..."):
          try:
            client = FinQuestMCPClient(endpoint_url=endpoint_url or MCP_SERVER_URL)
            client.session_id = st.session_state.get('finquest_session_id')
            client.initialize()
            raw_res = client.call_tool(tool_name, inferred_args)
            answer_text = _extract_text_from_tool_result(raw_res)

            # 2차 폴백: '(없음)'이면 종목명 단독 또는 다른 후보 도구로 자동 재시도
            if _is_empty_mcp_text(answer_text):
              fallback_company = company_hint or _extract_keyword_query(question, '').split()[0]
              if fallback_company:
                retry_args = _guess_arguments_from_question(
                    selected_tool, fallback_company, fallback_company, use_keyword_mode=True
                )
                if retry_args != inferred_args:
                  retry_res = client.call_tool(tool_name, retry_args)
                  retry_text = _extract_text_from_tool_result(retry_res)
                  if not _is_empty_mcp_text(retry_text):
                    inferred_args = retry_args
                    raw_res = retry_res
                    answer_text = retry_text

            if _is_empty_mcp_text(answer_text):
              answer_text = (
                  '⚠️ 검색 결과가 `(없음)`으로 반환되었습니다.\n'
                  '- 상단의 **[연결된 MCP 도구 목록 및 스키마]**를 열어 서버에 다른 조회 도구가 있는지 확인하거나,\n'
                  '- **[도구 직접 선택 & 인자 입력]** 탭에서 종목명(예: `기아`) 또는 공시 키워드로 직접 실행해 보세요.'
              )

            st.session_state['finquest_qa_history'].insert(
                0,
                {
                    'question': question,
                    'company': company_hint,
                    'tool': tool_name,
                    'args': inferred_args,
                    'answer': answer_text,
                    'raw_result': raw_res,
                },
            )
          except Exception as e:
            st.error(f'공시 질의 실행 중 오류가 발생했습니다: {e}')

  with tab_custom:
    if tools:
      tool_names = [t.get('name', f'tool_{i}') for i, t in enumerate(tools)]
      chosen_name = st.selectbox('실행할 MCP 도구 선택', options=tool_names, key='finquest_chosen_tool')
      chosen_tool = next((t for t in tools if t.get('name') == chosen_name), tools[0])
      st.caption(chosen_tool.get('description') or '설명 없음')

      default_args = _guess_arguments_from_question(
          chosen_tool,
          st.session_state.get('finquest_question_input', ''),
          st.session_state.get('finquest_company_hint', ''),
          use_keyword_mode=False,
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
          with st.spinner(f"'{chosen_name}' 실행 중..."):
            try:
              client = FinQuestMCPClient(endpoint_url=endpoint_url or MCP_SERVER_URL)
              client.session_id = st.session_state.get('finquest_session_id')
              client.initialize()
              raw_res = client.call_tool(chosen_name, parsed_args)
              answer_text = _extract_text_from_tool_result(raw_res)
              st.session_state['finquest_qa_history'].insert(
                  0,
                  {
                      'question': f'[{chosen_name}] 직접 실행',
                      'company': '',
                      'tool': chosen_name,
                      'args': parsed_args,
                      'answer': answer_text,
                      'raw_result': raw_res,
                  },
              )
            except Exception as e:
              st.error(f'도구 실행 오류: {e}')
    else:
      st.info('먼저 MCP 도구 목록을 불러와 주세요.')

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
