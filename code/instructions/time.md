# 이벤트 시간 정규화

수정 파일: eventkit/times.py. 함수: to_utc(value).
문자열로 주어진 ISO 8601 시각을 UTC ISO 문자열로 반환한다.
Python datetime.fromisoformat이 해석하는 시간대 포함 문자열과 끝의 대문자 Z를 지원한다.
예: 2026-11-06T09:00:00+09:00 → 2026-11-06T00:00:00Z.
시간대 정보가 없는 naive 값, 파싱할 수 없는 값, 문자열이 아닌 값은 ValueError이다.
출력은 UTC datetime.isoformat()의 +00:00을 Z로 바꾼 형태이다.
초는 항상 포함하고, 0이 아닌 마이크로초는 6자리로 유지한다. 입력의 날짜 경계가 바뀔 수 있다.
