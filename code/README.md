# eventkit: 변경 요청에서 검증된 코드까지

웹과 모바일 이벤트 수집 라이브러리의 작은 변경을 수행하는 소프트웨어 개발 에이전트 실습이다.
동일한 과제, 도구, 작업 정보를 제공하고, **완료 요청을 수락하는 정책(`requested`)**과 **현재 코드의 공개 검증을 요구하는 정책(`verified`)**을 비교하며, **계약 명세(`contract`)** 대 **느슨한 요구(`vibe`)** 및 **최소 지침(`minimal`)** 대 **과잉 지침(`verbose`)** 대조를 지원한다.

Python **3.10 이상**, 표준 라이브러리만 사용한다. 설치할 Python 패키지는 없다.
모델 연결은 OpenAI 호환 `/chat/completions`의 native tool calling을 사용한다.
실제 모델의 실행 자료는 각 실행의 `runs/` 디렉터리에 쌓는다.

## 1. 과제와 파일

| 과제 ID | 수정 가능한 파일 | 구현할 계약 |
|---|---|---|
| `compat` | `eventkit/compat.py` | `user_id`를 `actor_id`로 옮기고 기존 키 제거. 두 값이 있으면 정확히 같은 문자열만 허용. 공백만인 문자열, 빈 값, 비문자열, 키 누락은 오류. 원본 보존. |
| `time` | `eventkit/times.py` | 시간대가 있는 ISO 시각을 UTC `Z` 형태로 변환. 날짜 경계, 소수초 유지. naive 시각, 잘못된 입력은 오류. |
| `dedup` | `eventkit/dedup.py` | 유효한 `event_id`별 첫 항목을 입력 순서대로 유지. 중복의 나중 값으로 덮어쓰지 않고 원본 보존. |

각 과제는 같은 초기 저장소의 새 사본에서 독립적으로 시작한다.
정확한 계약은 `instructions/compat.md`, `time.md`, `dedup.md`에 있다.
실행 시 `AGENTS.md`와 해당 과제의 `requirements.md` 본문을 파일에서 읽어 최초 모델 문맥에 넣는다.
Skill은 `SKILL.md`의 frontmatter에 있는 `name`, `description`만 먼저 제공한다.
모델이 `load_skill`을 호출하면 실제 `SKILL.md` 전체를 읽어 반환한다. 두 정책에 제공하는 문서와 접근 방법은 같다.
이 실습은 같은 Skill을 사용할 수 있는 조건에서 명세 수준, 지침 분량, 완료 정책의 작동을 비교한다.

주요 파일은 다음과 같다.

- `tasks.py`: 초기 저장소 생성(`spec_mode`, `agents_mode`, `VALID_THINKING_MODES` 지원), 허용 소스 지정, 소스 해시 계산.
- `evaluation.py`: 고정 공개 테스트 실행(`command` 포함), 최종 파일을 깨끗한 초기 저장소에 옮긴 뒤 별도 평가.
- `harness.py`: HTTP 클라이언트, 도구 실행, `reasoning_content` 조건부 보존, `--thinking-mode`(`default`/`off`), 완료 정책, 예산, `--batch18`/`--batch36`/`--ablation6`/`--contrast12`/`--contrast18`/`--contrast36`/`--resume`, JSONL 기록, CLI.
- `analyze_runs.py`: 4대 진단 렌즈 집계(`metrics_summary.json`, `runs.csv`, `results.md`, `run_distribution.svg`).
- `selfcheck.py`: 고정 정답 패치와 명시적 `ScriptedClient`로 실행 경로 점검(16개 항목).
- `baseline/eventkit/`: 의도적으로 구현이 덜 된 시작 코드 4개 모듈.
- `fixed_tests/public_*.py`: 모델이 볼 수 있는 개발 테스트의 원본.
- `fixed_tests/heldout_*.py`: 모델의 도구로 읽을 수 없는 별도 평가 테스트.

## 2. 실제 모델로 한 번 실행

아래 명령은 이 README가 있는 디렉터리에서 실행한다. 제공자나 로컬 서버의 설정에서 확인한 값을 사용한다.

```bash
export LLM_BASE_URL='http://127.0.0.1:8000/v1'
export MODEL_ID='YOUR_MODEL_ID'
export API_KEY=''
export LLM_ENV_ID='서버-모델파일-양자화-서빙설정-식별자'
python3 harness.py --task compat --policy verified --spec-mode contract --agents-mode minimal --out runs/compat_verified_01
```

`LLM_BASE_URL`은 일반적으로 `/v1`까지 포함하며, 코드가 `/chat/completions`를 덧붙인다.
전체 `/chat/completions` URL을 넣어도 된다. 인증이 없는 로컬 서버에서는 `API_KEY`를 비워 둔다.
키는 환경변수로 읽고 JSONL 및 요약의 설정에는 저장하지 않는다. URL에 키를 넣지 않는다.
Colab에서는 Secrets에서 읽은 값을 `config`에 전달할 수 있다. 로컬에서는 같은 코드에 서버 URL과 모델 ID만 바꿔 연결한다.

기본은 **단 한 번의 실행**이다. 실행 폴더가 이미 존재하면 덮어쓰지 않는다(`--resume` 지정 시 완료된 실행은 건너뛰고 미완료/오류 폴더는 `.incomplete.<ts>`로 격리한 뒤 재실행한다).
실제 모델과 서버에서 native tool call이 반환되는지 먼저 한 번 확인한다.
연결 및 형식 오류는 `api_error` 또는 `harness_error`로 기록한다. 이 값들은 과제 정답 여부와 별개다.

Python에서 호출할 때는 다음 공개 함수를 사용한다.

```python
from harness import default_config, run_one

config = default_config()  # 환경변수 및 공통 예산을 읽는다.
summary = run_one("compat", "verified", config, "runs/python_demo")
print(summary["status"])
print(summary["evaluation"]["passed"])
```

하위 함수도 직접 사용할 수 있다.

```python
from tasks import prepare_task
from evaluation import run_development_tests, evaluate_artifact

workspace = prepare_task("compat", "runs/manual/workspace")
# workspace/eventkit/compat.py를 수정한 뒤 실행한다.
public = run_development_tests("compat", workspace, timeout=20)
final_evaluation = evaluate_artifact("compat", workspace, "runs/manual/artifact", timeout=20)
```

`prepare_task`와 `evaluate_artifact`의 대상 디렉터리는 새 경로여야 한다.

## 3. 도구와 두 완료 정책

| 도구 | 동작 |
|---|---|
| `list_files` | 읽을 수 있는 파일과 수정 가능한 한 파일을 반환한다. |
| `read_file(path)` | 허용된 문서, 공개 테스트, 소스만 읽는다. |
| `write_file(path, content)` | 현재 과제의 허용 소스를 전체 텍스트로 교체한다. |
| `run_tests()` | 모델 작업공간 바깥의 고정 공개 테스트를 현재 코드에 실행한다. |
| `load_skill()` | 실제 Skill 본문을 읽는다. |
| `finish(summary)` | 현재 정책에 따라 완료 요청을 판정한다. |

`requested`는 `finish` 요청을 수락한다. 도구 호출 없이 평문으로 끝낸 응답도 완료 요청으로 처리한다.
`verified`는 **현재 전체 소스 해시와 일치하는 공개 테스트 PASS**를 요구한다.
검증 기록이 없거나, 코드가 바뀌었거나, 최근 공개 테스트가 실패했다면 완료 시점에 공개 검증을 실행한다.
실패 결과를 모델에 돌려주고, 남은 예산 안에서 수정을 이어가게 한다.
평문 종료에도 같은 판정을 적용한다. 한 응답에 도구가 여러 개 있으면 순서대로 실행하며 완료가 수락된 뒤의 도구는 실행하지 않는다.

검증 영수증(`verification_receipt`)에는 검사 전후 소스 해시, 해시 일치 여부, 테스트 파일 해시, 환경 식별자, 실행 명령, 반환 코드, 실제 실행 시간과 통과 여부가 들어간다.
검사가 끝날 때 소스의 동일성을 함께 확인한다. 검증 전 패키지의 Python 캐시를 지우고 `-I -B`로 실행해 바뀐 코드를 검사한다.
검증 뒤 원래와 같은 바이트로 코드를 되돌리면 소스 해시도 같아진다. 이 예제는 파일 내용의 동일성을 판정한다.

최종 평가는 두 정책 모두 동일하다. 종료된 작업공간에서 허용 소스 한 파일만 꺼내 **깨끗한 초기 저장소**에 옮긴 뒤 고정 공개 테스트와 heldout 테스트를 모두 실행한다.
`evaluation.passed`는 두 검사 모두 통과하고 검사 사이에도 소스가 같을 때만 참이다. 세부 결과는 `evaluation.public`과 `evaluation.heldout`에 각각 들어간다.
heldout 결과는 작업 종료 뒤 최종 산출물 평가에 사용한다.
독자는 평가 파일을 열어볼 수 있지만 모델의 `list_files`, `read_file`에는 제공되지 않는다.

## 4. 예산과 배치 실행 (`--batch18`, `--batch36`, `--ablation6`, `--contrast12`, `--contrast18`, `--contrast36`)

| 설정 | 기본값 | 의미 |
|---|---:|---|
| `max_calls` / `--max-calls` | 20 | 모델 요청 횟수. 실패한 요청도 포함한다. |
| `max_tool_calls` / `--max-tool-calls` | 80 | 도구 시도 횟수. 평문 완료 처리와 자동 공개 검증도 포함한다. |
| `wall_seconds` / `--wall-seconds` | 900 | 준비, 모델, 도구, 자동 검증을 합친 에이전트 작업 시간. |
| `request_timeout` / `--request-timeout` | 300 | HTTP 요청 timeout. 요청 직전 남은 작업 시간 이하로 제한한다. |
| `test_timeout` / `--test-timeout` | 20 | 개별 테스트 프로세스 timeout. 작업 중 검증은 남은 시간 이하로 제한한다. |
| `max_tokens` / `--max-tokens` | 미설정 | 설정하면 API 호출별 출력 토큰 한도로 전달한다. |
| `temperature` / `--temperature` | 미설정 | 설정한 경우에만 API에 전달한다. |
| `thinking_mode` / `--thinking-mode` | `default` | `off` 지정 시 OpenAI 호환 서버에 `chat_template_kwargs={"enable_thinking": False}`를 전달한다. |

강제 검증도 도구와 시간 예산을 사용한다. 자동 검증 횟수는 `automatic_test_runs`로 별도 기록한다.
`public_test_runs`에는 모델 요청 및 자동 검증이 모두 들어간다.
마지막 독립 평가는 종료한 결과를 채점하는 과정으로, 에이전트 작업 예산 뒤에 두 정책에 똑같이 수행한다.
공개 및 heldout 각각에 `test_timeout`을 적용한다. 이 마지막 두 검사는 에이전트의 `public_test_runs`나 도구 횟수에 넣지 않는다.
`agent_elapsed_seconds`와 `evaluation.elapsed_seconds`, `total_elapsed_seconds`를 구분해서 읽는다.
완료 도구의 개별 소요 시간에는 그 안의 자동 검증이 포함되므로 도구별 시간 전체를 단순 합산하지 않는다.

900초, 20회는 시작 설정이다. 실제 사용할 서버에서 예비 실행을 한 뒤 양쪽 정책의 예산을 같게 확정한다.
서버 기본 생성 한도를 통제하려면 동일한 `--max-tokens`와 서버 설정을 기록한다.
HTTP timeout은 표준 라이브러리의 블로킹 네트워크 동작 제한이며, 각 응답과 도구 뒤에도 전체 경과 시간을 확인한다.

배치 실행은 다음처럼 **명시적으로** 요청한다.

```bash
python3 harness.py --batch36 --resume --out runs/local_36 --wall-seconds 600 --max-calls 20 --max-tokens 8192
python3 harness.py --ablation6 --resume --out runs/local_ablation6 --wall-seconds 600 --max-calls 20 --max-tokens 8192
python3 harness.py --contrast12 --resume --out runs/local_contrast12 --wall-seconds 600 --max-calls 20 --max-tokens 8192
python3 harness.py --contrast18 --resume --out runs/local_contrast18 --wall-seconds 600 --max-calls 20 --max-tokens 8192
python3 harness.py --contrast36 --resume --out runs/local_contrast36 --wall-seconds 600 --max-calls 20 --max-tokens 8192
```

- `--batch18`: 3과제 x 2정책 x 3반복 (`contract`, `minimal`).
- `--batch36`: 3과제 x 4셀(`contract`/`vibe` x `requested`/`verified`) x 3반복, 라틴 균형 교차 순서.
- `--ablation6`: `compat` 과제, `contract + verified` 고정, `agents_mode`만 `minimal` 대 `verbose` 3반복 대조.
- `--contrast12`: `compat`, `dedup` 2과제 x 2정책(`requested`, `verified`) x 3반복 = 12회, `contract + minimal` 고정 및 `thinking_mode="off"`(`enable_thinking=false`) 대조.
- `--contrast18`: `compat`, `time`, `dedup` 3과제 x 2정책(`requested`, `verified`) x 3반복 = 18회, `contract + minimal` 고정 및 `thinking_mode="off"`(`enable_thinking=false`) 대조.
- `--contrast36`: `compat`, `time`, `dedup` 3과제 x 2정책(`requested`, `verified`) x 6반복 = 36회, `contract + minimal` 고정, 홀수 반복(`requested` 후 `verified`)과 짝수 반복(`verified` 후 `requested`)의 AB/BA 균형 교차 순서, `thinking_mode="off"`(`enable_thinking=false`) 대조.

각 실행은 새 작업공간과 같은 초기 코드에서 시작한다. 서버 캐시는 초기화하지 않는다.
환경별로 같은 모델과 설정의 조건들을 묶어 비교한다. Colab과 로컬의 결과는 각각의 실행 조건과 함께 정리한다.

## 5. 결과 읽기

실행 폴더의 산출물은 다음과 같다.

- `events.jsonl`: `run_start`, 초기 실제 문맥, 모델 요청, 응답, 오류, 도구 입출력, 완료 판정, 예산 종료, 마지막 외부 평가.
- `summary.json`: 설정, 실행 환경, 실제 횟수 및 시간, 마지막 공개 검증, 검증 영수증, 별도 평가, 제공자가 반환한 usage.
- `workspace/`: 에이전트가 마지막으로 남긴 작업공간.
- `artifact/`: 깨끗한 초기 코드에 최종 파일을 옮긴 평가용 코드와 `patch.diff`.

`status == "completed"`는 완료 요청을 수락했다는 뜻이다. 정답 여부는 `evaluation.passed`로 읽는다.
따라서 `requested`는 `completed`이면서 독립 평가 실패일 수 있다.
예산 종료나 API 오류가 난 실행도 마지막 파일을 같은 방식으로 평가하며, 종료 사유와 패치 결과를 함께 보존한다.
`provider_usage_records`는 서버가 반환한 사용량을 저장한다. 집계기의 토큰 합계는 모든 모델 호출에서 사용량을 받은 경우에 채워진다.
현재 기록하는 모델 시간은 비스트리밍 요청을 보낸 뒤 전체 응답을 받을 때까지의 시간이다.
`environment`에는 실행 클라이언트의 Python, 플랫폼과 코어 파일 해시가 들어간다.
서버 모델 파일, 양자화, 서빙 설정은 `LLM_ENV_ID`와 별도 실행 기록으로 식별한다.

## 6. 모델 없이 기반 코드 점검

```bash
python3 selfcheck.py
```

고정 정답 패치와 `ScriptedClient`만 사용하며 HTTP 요청을 보내지 않는다.
세 과제의 공개 및 heldout 통과, 공개 실패를 포함하는 최종 판정, 잘못된 완료의 독립 평가 실패, **PASS 후 수정된 코드의 종료 거절**, 평문 완료 판정, 경로 제한, API 키의 subprocess 상속 차단, API 오류 기록, 예산 종료, 2x2 모드 작업공간 생성, `reasoning_content` 보존, 4대 렌즈 분석기 집계, `--resume` 복구를 확인한다.
기록은 `checks/selfcheck_.../` 아래에만 생성하고 모든 실행을 `run_kind: selfcheck`로 표시한다.
`run_kind: llm`인 모델 실행은 `analyze_runs.py`로 집계한다.

실습 코드는 별도의 Colab 세션이나 실습용 디렉터리에서 실행한다. 생성된 Python은 호스트의 subprocess에서 실행하며, 테스트에는 경로, 언어, 임시 디렉터리용 최소 환경변수를 전달한다. 도구의 경로 제어는 모델이 읽고 편집할 파일을 정한다. 임의의 외부 저장소로 확장할 때에는 컨테이너 같은 실행 환경을 붙여 프로세스와 파일 접근까지 분리한다.

## 7. 계약 검사와 결과 집계

`contract_walkthrough.py`는 두 식별자 선택 구현을 검사한다. `freshness_walkthrough.py`는 코드 변경, 재검증과 완료 판정을 실행한다.

```bash
python3 contract_walkthrough.py
python3 freshness_walkthrough.py
python3 analyze_runs.py runs/local_36 --out results/local_36
```

집계하면 `metrics_summary.json`, 실행별 `runs.csv`, 과제별 요약 `results.md`, 각 실행을 점으로 표현한 `run_distribution.svg`가 생긴다. 자체 점검 기록은 집계 대상에서 구분된다. CSV에서 토큰 칸이 비어 있으면 해당 실행의 전체 토큰 사용량을 서버 응답으로 확보하지 못한 경우다.
