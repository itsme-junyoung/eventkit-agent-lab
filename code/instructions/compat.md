# 호환 필드 전환

수정 파일: eventkit/compat.py. 함수: normalize_actor(event).
입력은 이벤트를 담은 dict이며 출력은 새로운 dict이다. 원본 dict와 다른 필드는 변경하지 않는다.
user_id를 actor_id로 전환하고 출력에서 user_id를 제거한다.
actor_id만 있으면 그 값을 유지한다. user_id만 있으면 그 값을 actor_id로 옮긴다.
두 키가 모두 있으면 값이 정확히 같을 때 허용하고 다르면 ValueError를 발생시킨다.
두 키가 모두 없으면 ValueError이다. 존재하는 각 ID는 문자열이며 strip() 결과가 비어 있지 않아야 한다.
None, 숫자, 빈 문자열, 공백만 있는 값은 ValueError이다. 유효한 문자열 자체는 trim하거나 바꾸지 않는다.
입력의 중첩 객체를 깊게 복사할 필요는 없다.
