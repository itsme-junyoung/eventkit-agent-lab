"""Three independent eventkit exercises and their reproducible workspaces."""
from pathlib import Path
import hashlib
import shutil

ROOT = Path(__file__).resolve().parent
TASKS = {"compat": "compat.py", "time": "times.py", "dedup": "dedup.py"}
VALID_SPEC_MODES = ("contract", "vibe")
VALID_AGENTS_MODES = ("minimal", "verbose")
VALID_THINKING_MODES = ("default", "off")

VIBE_PROMPTS = {
    "compat": (
        "# 호환 필드 전환\n"
        "수정 파일: eventkit/compat.py. 함수: normalize_actor(event).\n"
        "기존 클라이언트의 user_id 입력과 호환을 유지하면서 내부 식별자를 actor_id로 정규화해 새 dict로 반환하라."
    ),
    "time": (
        "# 이벤트 시간 정규화\n"
        "수정 파일: eventkit/times.py. 함수: to_utc(value).\n"
        "시간대가 포함된 ISO 8601 시각 문자열을 UTC 기준 문자열(...Z)로 변환해 반환하라. 잘못된 입력은 ValueError를 발생시켜라."
    ),
    "dedup": (
        "# 중복 이벤트 처리\n"
        "수정 파일: eventkit/dedup.py. 함수: deduplicate(events).\n"
        "event_id를 기준으로 중복 이벤트를 제거하되 처음 등장한 순서와 항목을 유지해 새 list로 반환하라."
    ),
}

_VERBOSE_APPENDIX = """
## 저장소 디렉터리 구조 및 모듈별 상세 해설

이 저장소는 웹과 모바일 클라이언트에서 수집한 원시 이벤트를 백엔드 적재 파이프라인으로 넘기기 전에 일관된 형식으로 정규화하기 위한 소형 Python 패키지 eventkit을 담고 있다. 작업을 시작하기 전에 전체 파일 계층을 한 번 이상 꼼꼼하게 훑어 보고 각 모듈이 맡은 책임을 머릿속에 정리한 뒤 구현에 들어가는 습관을 들이는 것이 좋다. 아래 설명은 일반적인 프로젝트 온보딩 문서와 동일한 형식으로 각 파일의 역할과 상호 관계를 정리한 안내서다.

1. 루트 디렉터리에는 AGENTS.md, requirements.md, SKILL.md, test_public.py 네 개의 안내 및 검사 파일이 배치되어 있다. AGENTS.md는 저장소 전반의 코딩 관례와 협업 절차를 안내하며, requirements.md는 현재 할당된 단일 과제의 기능 설명을 담는다. SKILL.md는 이벤트 계약 검토를 위한 절차 문서로 초기 시스템 메시지에는 이름과 짧은 설명만 포함되며 필요 시 load_skill 도구를 호출해 본문을 읽을 수 있다. test_public.py는 현재 과제의 기본 동작을 검증하는 읽기 전용 공개 테스트 사본이다.
2. eventkit/__init__.py 파일은 패키지 진입점으로 normalize_actor, to_utc, deduplicate 세 공개 함수를 노출하거나 패키지 메타데이터를 묶는 자리다. 다른 과제의 진입점이나 패키지 export 목록을 임의로 재구성하지 않도록 주의해야 한다.
3. eventkit/compat.py 모듈은 구버전 클라이언트가 전송하는 user_id 키와 신버전 클라이언트가 전송하는 actor_id 키 사이의 하위 호환 계층을 담당한다. 이벤트 딕셔너리 내부에는 timestamp, payload, device, metadata 같은 추가 키가 언제든 함께 들어올 수 있으므로 입력 구조를 함부로 축소하거나 변형하지 않는 방어적 복사가 중요하다.
4. eventkit/times.py 모듈은 다양한 시간대 오프셋을 가진 ISO 8601 문자열을 표준 협정 세계시 문자열로 통일하는 변환 계층을 담당한다. 지역 시간대의 서머타임 경계나 자정 전후 날짜 변경이 발생할 때도 일관된 형식을 유지해야 하므로 datetime 표준 모듈의 시간대 API 동작을 정확히 이해하고 사용해야 한다.
5. eventkit/dedup.py 모듈은 네트워크 재전송이나 클라이언트 재시도로 인해 중복 도착하는 이벤트 목록에서 고유한 event_id만 추려내는 필터링 계층을 담당한다. 메모리 효율과 순서 보존을 함께 고려해야 하며, 원본 리스트를 제자리에서 수정하면 호출 측의 재시도 로그나 감사 파이프라인이 오염될 수 있으므로 새 리스트를 생성해 반환하는 함수형 스타일이 권장된다.

## 일반 Python PEP 8 및 코드 스타일 체크리스트

소규모 모듈을 수정할 때도 팀 전체의 가독성과 유지보수성을 높이기 위해 아래의 일반적인 Python 스타일 점검 항목을 차례로 확인하는 것이 바람직하다. 다만 외부 린터 도구가 설치되어 있지 않으므로 모든 항목은 코드를 작성하면서 육안으로 세심하게 점검해야 한다.

- 들여쓰기는 반드시 공백 4칸을 사용하며 탭 문자와 공백 문자를 섞어 쓰지 않는다.
- 한 줄의 최대 길이는 가능한 한 79자에서 100자 이내로 유지하여 좁은 터미널이나 코드 리뷰 분할 화면에서도 가로 스크롤 없이 읽을 수 있게 한다.
- 최상위 함수와 클래스 정의 앞뒤에는 빈 줄을 두 줄 두고, 함수 내부의 논리적 블록 사이에는 필요할 때만 빈 줄 한 줄을 넣어 시각적 호흡을 정리한다.
- 표준 라이브러리 import 문은 파일 최상단에 알파벳 순서로 배치하며, 사용하지 않는 import 문이나 중복된 import 문을 남기지 않는다.
- 변수명과 함수명은 모두 소문자와 밑줄을 조합한 snake_case를 따르고, 상수가 필요할 경우에만 대문자와 밑줄의 UPPER_SNAKE_CASE를 사용한다.
- 문자열 비교에서 None 여부는 동등 연산자 대신 is None 또는 is not None으로 판별하고, 불리언 비교에서 == True나 == False 같은 중복 표현을 피한다.
- 조건문이 지나치게 깊게 중첩되지 않도록 이른 반환(early return) 또는 이른 예외 발생(early raise) 패턴을 우선 검토하여 핵심 로직이 왼쪽으로 정렬되게 유지한다.
- 예외를 발생시킬 때는 원인을 쉽게 파악할 수 있는 간결하고 명확한 영문 또는 국문 오류 메시지를 함께 전달하며, 포괄적인 bare except 절은 어떤 상황에서도 사용하지 않는다.
- 가변 기본 인자(mutable default argument)인 빈 리스트나 빈 딕셔너리를 함수 시그니처에 직접 쓰지 않으며, 호출자가 넘긴 입력 컬렉션을 예기치 않게 변형하지 않도록 복사 경계를 명확히 한다.
- 파일 끝에는 항상 개행 문자 하나를 남기고 줄 끝의 불필요한 후행 공백을 제거한다.

## 사전 탐색 및 일반 리팩터링 점검 절차

실무 코드베이스에서 안전한 변경을 수행하려면 곧바로 편집을 시작하기 전에 충분한 맥락 파악과 사후 검토 단계를 거치는 것이 정석이다. 다음 절차는 일반적인 소프트웨어 공학 프로젝트에서 권장하는 변경 전후 점검 목록이다.

1. 작업 시작 직후에는 list_files로 전체 파일 구성을 확인하고, 수정 대상 파일뿐 아니라 eventkit 패키지 안의 인접 모듈과 __init__.py까지 함께 읽어 코드 스타일, 예외 메시지 톤, 독스트링 작성 방식이 저장소 전체와 조화를 이루는지 파악하는 습관을 검토하라.
2. 기존 구현을 읽을 때는 단순히 현재 버그만 찾는 데 그치지 말고, 함수 내부의 변수 이름이 충분히 서술적인지, 중복 분기가 없는지, 타입 힌트나 간단한 독스트링을 보강하면 후속 유지보수자가 코드를 더 빨리 이해할 수 있을지 함께 고민하라.
3. 구현 초안을 작성한 뒤에는 예외 경로가 실제로 의도한 예외 클래스를 던지는지, 경계 입력에서 의도치 않은 암묵적 형변환이 일어나지 않는지, 파이썬의 truthiness 규칙 때문에 빈 문자열이나 숫자 0이나 불리언 False가 잘못 통과하지 않는지 한 줄씩 추적하라.
4. 특히 dict.get이나 논리 연산자 or를 짧게 연결한 표현은 간결해 보이지만 명시적 None, 빈 문자열, 숫자, 불리언 같은 비정상 값을 조용히 건너뛰는 함정이 될 수 있으므로 조건식을 명시적으로 풀어 쓰는 편이 안전하다.
5. 시간 문자열이나 식별자 문자열을 다룰 때는 공백 제거(strip)를 검증에만 쓸지 반환값에도 적용할지 혼동하기 쉬우므로, 요구사항 문장의 각 조건을 항목별로 체크표에 옮겨 적듯 대조한 뒤 최종 패치를 정리하라.
6. 코드 작성이 끝난 뒤에는 수정한 파일을 다시 읽어 문법 오류, 오타, 남은 디버그 출력, 불필요한 임시 변수, 과도한 중첩 분기가 없는지 스스로 코드 리뷰를 수행하고, 테스트를 실행해 모든 공개 사례가 깨끗하게 통과하는지 확인하라.
7. 테스트 통과 이후에 가독성 개선이나 주석 정리, 변수명 다듬기 같은 사소한 리팩터링을 추가로 수행했다면 이전 테스트 통과 기록은 더 이상 최신 코드의 증거가 아니므로 반드시 테스트를 다시 실행해 최신 상태를 확인한 뒤 마무리해야 한다.
8. 마지막으로 변경 요약(finish summary)을 작성할 때는 어떤 파일을 수정했는지, 어떤 입력 검증과 변환 규칙을 반영했는지, 어떤 테스트로 동작을 확인했는지를 간결하고 사실적으로 정리하여 후속 리뷰어가 변경 의도를 즉시 파악할 수 있게 하라.
""".strip()


def _build_verbose_agents_md():
    base = (ROOT / "instructions" / "AGENTS.md").read_text(encoding="utf-8").strip()
    return base + "\n\n" + _VERBOSE_APPENDIX + "\n"


VERBOSE_AGENTS_MD = _build_verbose_agents_md()


def allowed_source(task_id):
    return "eventkit/" + TASKS[task_id]


def prepare_task(task_id, workspace, spec_mode="contract", agents_mode="minimal"):
    """Create a fresh workspace; never reuse a previous run's modified sources."""
    allowed_source(task_id)  # Validate task_id before writing anything.
    if spec_mode not in VALID_SPEC_MODES:
        raise ValueError(f"Invalid spec_mode {spec_mode!r}; expected one of {VALID_SPEC_MODES}")
    if agents_mode not in VALID_AGENTS_MODES:
        raise ValueError(f"Invalid agents_mode {agents_mode!r}; expected one of {VALID_AGENTS_MODES}")
    workspace = Path(workspace)
    workspace.mkdir(parents=True, exist_ok=False)
    shutil.copytree(ROOT / "baseline/eventkit", workspace / "eventkit")
    if agents_mode == "minimal":
        shutil.copyfile(ROOT / "instructions" / "AGENTS.md", workspace / "AGENTS.md")
    else:
        (workspace / "AGENTS.md").write_text(VERBOSE_AGENTS_MD, encoding="utf-8")
    shutil.copyfile(ROOT / "instructions" / "SKILL.md", workspace / "SKILL.md")
    if spec_mode == "contract":
        shutil.copyfile(ROOT / "instructions" / f"{task_id}.md", workspace / "requirements.md")
    else:
        (workspace / "requirements.md").write_text(VIBE_PROMPTS[task_id] + "\n", encoding="utf-8")
    shutil.copyfile(ROOT / "fixed_tests" / f"public_{task_id}.py", workspace / "test_public.py")
    return workspace


def source_hash(workspace):
    """Hash all permitted package sources, including their relative filenames."""
    digest = hashlib.sha256()
    for source in sorted((ROOT / "baseline/eventkit").glob("*.py")):
        relative = "eventkit/" + source.name
        path = Path(workspace) / relative
        if path.is_symlink():
            raise ValueError("Source symlinks are not allowed")
        digest.update(relative.encode() + b"\0" + path.read_bytes() + b"\0")
    return digest.hexdigest()
