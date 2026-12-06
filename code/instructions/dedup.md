# 중복 이벤트 처리

수정 파일: eventkit/dedup.py. 함수: deduplicate(events).
입력은 이벤트 dict의 list이다. event_id별로 처음 나타난 이벤트를 남겨 새로운 list로 반환한다.
남은 이벤트의 순서는 입력에서 처음 나타난 순서이며, 뒤의 중복 이벤트로 내용을 덮어쓰지 않는다.
입력 list와 이벤트 dict를 변경하지 않는다. dict를 깊게 복사할 필요는 없다.
event_id는 필수이며 strip() 결과가 비어 있지 않은 문자열이어야 한다.
키 누락, None, 숫자, 빈 문자열, 공백만 있는 값은 ValueError이다.
유효한 ID는 원문 문자열의 정확한 일치로 비교한다. ID를 trim하거나 대소문자를 바꾸지 않는다.
빈 list의 결과는 빈 list이다.
