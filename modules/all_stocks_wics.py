from datetime import datetime
from io import BytesIO
import time
import pandas as pd
from pykrx import stock
import requests
import streamlit as st

# 멀티페이지 메뉴명 설정
MENU_NAME = '전종목 WI26'


def get_wi26_data(base_date: str) -> pd.DataFrame:
  """WiseIndex API를 통해 전 종목 WI26 대분류, 중분류, 소분류 데이터를 수집합니다."""
  wi26_sectors = {
      'WI100': '에너지',
      'WI110': '화학',
      'WI200': '비철금속',
      'WI210': '철강',
      'WI220': '건설',
      'WI230': '기계',
      'WI240': '조선',
      'WI250': '상사/자본재',
      'WI260': '운송',
      'WI300': '자동차',
      'WI310': '화장품/의류',
      'WI320': '호텔/레저',
      'WI330': '미디어/교육',
      'WI340': '소매(유통)',
      'WI400': '필수소비재',
      'WI410': '건강관리',
      'WI500': '은행',
      'WI510': '증권',
      'WI520': '보험',
      'WI600': '소프트웨어',
      'WI610': 'IT하드웨어',
      'WI620': '반도체',
      'WI630': 'IT가전',
      'WI640': '디스플레이',
      'WI700': '전기통신서비스',
      'WI800': '유틸리티',
  }

  headers = {
      'User-Agent': (
          'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'
      )
  }

  records = []
  progress_bar = st.progress(0)
  status_text = st.empty()
  total = len(wi26_sectors)

  for idx, (sec_cd, sec_nm) in enumerate(wi26_sectors.items()):
    status_text.text(
        f'WI26 데이터 수집 중: {sec_nm} ({sec_cd}) [{idx + 1}/{total}]'
    )
    url = (
        'http://wiseindex.com'
        f'?ceil_yn=0&dt={base_date}&sec_cd={sec_cd}'
    )
    try:
      res = requests.get(url, headers=headers, timeout=10)
      data = res.json()

      for item in data.get('list', []):
        cmp_cd = str(item.get('CMP_CD', '')).strip().zfill(6)
        # 와이즈인덱스 반환 필드 매핑 (대분류: WI26 섹터명, 중분류/소분류: 세부 업종명)
        mid_nm = item.get('M_SEC_NM_KOR') or sec_nm
        sub_nm = item.get('SEC_NM_KOR') or sec_nm

        records.append({
            '종목코드': cmp_cd,
            '대분류': sec_nm,
            '중분류': mid_nm,
            '소분류': sub_nm,
        })
    except Exception as e:
      st.warning(f'{sec_nm}({sec_cd}) 수집 중 오류 발생: {e}')

    progress_bar.progress((idx + 1) / total)
    time.sleep(0.2)

  status_text.empty()
  progress_bar.empty()

  df_wi26 = pd.DataFrame(records)
  if not df_wi26.empty:
    df_wi26 = df_wi26.drop_duplicates(subset=['종목코드'], keep='first')
  return df_wi26


def to_excel_bytes(df: pd.DataFrame) -> bytes:
  """데이터프레임을 xlsxwriter 엔진을 사용해 스타일이 적용된 엑셀 바이트로 변환합니다."""
  output = BytesIO()
  with pd.ExcelWriter(output, engine='xlsxwriter') as writer:
    df.to_excel(writer, index=False, sheet_name='WI26분류')
    workbook = writer.book
    worksheet = writer.sheets['WI26분류']

    # 헤더 서식 (첨부 이미지와 유사한 네이비 배경 + 흰색 굵은 글씨)
    header_format = workbook.add_format({
        'bold': True,
        'font_color': 'white',
        'bg_color': '#000080',
        'align': 'center',
        'valign': 'vcenter',
        'border': 1,
    })

    # 종목코드 텍스트 서식 (앞자리 0 유지)
    text_format = workbook.add_format({'num_format': '@', 'border': 1})
    cell_format = workbook.add_format({'border': 1})

    for col_num, value in enumerate(df.columns.values):
      worksheet.write(0, col_num, value, header_format)

    worksheet.set_column('A:A', 12, text_format)
    worksheet.set_column('B:B', 24, cell_format)
    worksheet.set_column('C:C', 12, cell_format)
    worksheet.set_column('D:G', 18, cell_format)
    worksheet.autofilter(0, 0, len(df), len(df.columns) - 1)

  return output.getvalue()


def main():
  st.title(f'📊 {MENU_NAME}')
  st.markdown(
      '업로드한 엑셀 파일(**종목코드, 종목명, 시장구분, 섹터**)에 **WI26(대분류,'
      ' 중분류, 소분류)** 열을 추가합니다.'
  )

  uploaded_file = st.file_uploader(
      '전종목 엑셀 파일을 업로드하세요 (.xlsx, .xls)', type=['xlsx', 'xls']
  )

  if uploaded_file is not None:
    try:
      # 종목코드 앞자리 '0' 보존을 위해 문자열로 읽기
      df_upload = pd.read_excel(uploaded_file, dtype={'종목코드': str})
      df_upload['종목코드'] = df_upload['종목코드'].str.strip().str.zfill(6)

      st.subheader('1. 업로드 파일 미리보기')
      st.dataframe(df_upload.head(5), use_container_width=True)

      if st.button('WI26 분류 수집 및 병합 실행', type='primary'):
        latest_bday = stock.get_nearest_business_day_in_a_week()
        st.info(f'조회 기준 영업일: **{latest_bday}**')

        df_wi26 = get_wi26_data(latest_bday)

        if df_wi26.empty:
          st.error('와이즈인덱스에서 데이터를 가져오지 못했습니다.')
          return

        # 기존 A~D열(종목코드, 종목명, 시장구분, 섹터) 유지 후 E~G열 병합
        base_cols = list(df_upload.columns[:4])
        df_base = df_upload[base_cols].copy()

        df_result = pd.merge(df_base, df_wi26, on='종목코드', how='left')
        df_result[['대분류', '중분류', '소분류']] = df_result[
            ['대분류', '중분류', '소분류']
        ].fillna('미분류')

        st.subheader('2. 변환 결과 미리보기 (A~G열)')
        st.dataframe(df_result.head(10), use_container_width=True)

        today_str = datetime.now().strftime('%Y%m%d')
        file_name = f'전종목_wi26_{today_str}.xlsx'
        excel_data = to_excel_bytes(df_result)

        st.download_button(
            label=f'📥 {file_name} 다운로드',
            data=excel_data,
            file_name=file_name,
            mime='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        )
    except Exception as e:
      st.error(f'파일 처리 중 오류가 발생했습니다: {e}')


if __name__ == '__main__':
  main()
