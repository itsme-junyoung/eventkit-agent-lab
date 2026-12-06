"""책 8절: 같은 계약으로 두 구현을 실행해 확인한다."""
import copy
import json
from pathlib import Path


def choose_short(event):
    return event.get('actor_id') or event.get('user_id')


def choose_explicit(event):
    values = [event[key] for key in ('actor_id', 'user_id') if key in event]
    if not values or any(not isinstance(v, str) or not v.strip() for v in values):
        raise ValueError('사용자 식별자가 필요합니다.')
    if len(values) == 2 and values[0] != values[1]:
        raise ValueError('사용자 식별자가 서로 다릅니다.')
    return values[0]


CASES = [
    ('기존 필드', {'user_id': 'member-17'}, 'member-17'),
    ('새 필드', {'actor_id': 'member-17'}, 'member-17'),
    ('동일한 두 값', {'actor_id': 'member-17', 'user_id': 'member-17'}, 'member-17'),
    ('충돌하는 두 값', {'actor_id': 'member-18', 'user_id': 'member-17'}, ValueError),
    ('빈 문자열', {'actor_id': ''}, ValueError),
    ('공백 문자열', {'actor_id': '   '}, ValueError),
    ('숫자', {'actor_id': 17}, ValueError),
    ('명시적 None과 기존 값', {'actor_id': None, 'user_id': 'member-17'}, ValueError),
    ('두 필드 누락', {}, ValueError),
]


def run_checks():
    rows = []
    for name, data, expected in CASES:
        row = {'case': name}
        for label, fn in [('short', choose_short), ('explicit', choose_explicit)]:
            item = copy.deepcopy(data)
            try:
                actual = fn(item)
                ok = expected is not ValueError and actual == expected
                shown = repr(actual)
            except ValueError:
                ok = expected is ValueError
                shown = 'ValueError'
            row[label] = {'passed': bool(ok and item == data), 'output': shown}
        rows.append(row)
    return {'kind': 'contract_checks', 'rows': rows,
            'totals': {name: sum(r[name]['passed'] for r in rows) for name in ('short','explicit')},
            'checks_per_implementation': len(rows)}


if __name__ == '__main__':
    result = run_checks()
    print(json.dumps(result, ensure_ascii=False, indent=2))
