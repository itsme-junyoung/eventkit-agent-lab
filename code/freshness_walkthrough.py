"""책 8.2절: 고정된 도구 요청으로 변경과 검증 상태의 전이를 실행한다."""
import json
from pathlib import Path
import tempfile
from harness import run_one
from selfcheck import PATCHES, ScriptedClient
from tasks import ROOT, allowed_source


def run_walkthrough(outdir=None):
    if outdir is None:
        checks = ROOT / "checks"
        checks.mkdir(exist_ok=True)
        outdir = Path(tempfile.mkdtemp(prefix="freshness_", dir=checks))
        outdir.rmdir()
    outdir = Path(outdir)
    good = PATCHES["compat"]
    bad = good.replace(
        '    if len(keys) == 2 and event["user_id"] != event["actor_id"]:\n'
        '        raise ValueError("Conflicting actor identifiers")\n', "")
    write_good = ("write_file", {"path": allowed_source("compat"), "content": good})
    write_bad = ("write_file", {"path": allowed_source("compat"), "content": bad})
    finish = ("finish", {"summary": "검증 상태 전이 점검"})
    client = ScriptedClient([[write_good, ("run_tests", {}), write_bad, finish], [write_good, finish]])
    result = run_one("compat", "verified", dict(
        run_kind="selfcheck", model="SCRIPTED-SELF-CHECK", _test_client=client,
        max_calls=3, max_tool_calls=20, wall_seconds=30), outdir)
    events = [json.loads(line) for line in (outdir / "events.jsonl").read_text().splitlines()]
    tests = [e["result"] for e in events if e["event"] == "tool_result" and e["name"] == "run_tests"]
    writes = [e["result"] for e in events if e["event"] == "tool_result" and e["name"] == "write_file"]
    finishes = [e for e in events if e["event"] == "finish"]
    compact = dict(
        run_kind="selfcheck", check="verification_freshness",
        initial_pass=tests[0]["passed"], verified_source=tests[0]["source_hash_after"],
        edited_source=writes[1]["source_hash_after"],
        first_finish_accepted=finishes[0]["accepted"],
        retest_after_edit_passed=tests[1]["passed"],
        final_finish_accepted=finishes[-1]["accepted"],
        final_evaluation_passed=result["evaluation"]["passed"],
    )
    assert compact["initial_pass"] and compact["verified_source"] != compact["edited_source"]
    assert not compact["first_finish_accepted"] and not compact["retest_after_edit_passed"]
    assert compact["final_finish_accepted"] and compact["final_evaluation_passed"]
    return compact


if __name__ == "__main__":
    print(json.dumps(run_walkthrough(), ensure_ascii=False, indent=2))
