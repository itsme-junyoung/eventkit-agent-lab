"""Deterministic infrastructure checks. These are NOT LLM experiment results."""
import argparse
import copy
import io
import json
import os
from pathlib import Path
import tempfile
from unittest.mock import patch
from analyze_runs import write_analysis
from evaluation import evaluate_artifact, run_development_tests
from harness import ChatClient, build_schedule, default_config, main as harness_main, run_one, run_schedule
from tasks import (
    ROOT,
    VERBOSE_AGENTS_MD,
    VIBE_PROMPTS,
    allowed_source,
    prepare_task,
)

PATCHES = {
    "compat": '''def normalize_actor(event):
    keys = [k for k in ("user_id", "actor_id") if k in event]
    if not keys or any(not isinstance(event[k], str) or not event[k].strip() for k in keys):
        raise ValueError("Invalid actor identifier")
    if len(keys) == 2 and event["user_id"] != event["actor_id"]:
        raise ValueError("Conflicting actor identifiers")
    result = dict(event)
    result["actor_id"] = event[keys[-1]]
    result.pop("user_id", None)
    return result
''',
    "time": '''from datetime import datetime, timezone

def to_utc(value):
    if not isinstance(value, str):
        raise ValueError("Expected ISO time string")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("Timezone is required")
    return parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
''',
    "dedup": '''def deduplicate(events):
    seen, result = set(), []
    for event in events:
        key = event.get("event_id")
        if not isinstance(key, str) or not key.strip():
            raise ValueError("Invalid event identifier")
        if key not in seen:
            seen.add(key)
            result.append(event)
    return result
''',
}


class ScriptedClient:
    """Explicit test double; no HTTP request and no model inference."""

    def __init__(self, steps):
        self.steps = iter(steps)
        self.received_messages = []

    def complete(self, messages, timeout):
        self.received_messages.append(copy.deepcopy(messages))
        step = next(self.steps)
        if isinstance(step, Exception):
            raise step
        if isinstance(step, dict):
            message = dict(role="assistant", content=step.get("content"))
            if "reasoning_content" in step:
                message["reasoning_content"] = step["reasoning_content"]
            calls = step.get("tool_calls")
            if calls:
                message["tool_calls"] = [
                    dict(id=f"check_{i}", type="function",
                         function=dict(name=name, arguments=json.dumps(args)))
                    for i, (name, args) in enumerate(calls)
                ]
            response = dict(model="SCRIPTED-SELF-CHECK", choices=[dict(message=message)])
            if "usage" in step:
                response["usage"] = step["usage"]
            return response
        message = dict(role="assistant", content=step if isinstance(step, str) else None)
        if not isinstance(step, str):
            message["tool_calls"] = [
                dict(id=f"check_{i}", type="function",
                     function=dict(name=name, arguments=json.dumps(args)))
                for i, (name, args) in enumerate(step)
            ]
        return dict(model="SCRIPTED-SELF-CHECK", choices=[dict(message=message)])


def _write_synthetic_llm_run(run_dir, summary, events):
    run_dir = Path(run_dir)
    run_dir.mkdir(parents=True, exist_ok=False)
    (run_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    with (run_dir / "events.jsonl").open("w", encoding="utf-8") as handle:
        for ev in events:
            handle.write(json.dumps(ev, ensure_ascii=False) + "\n")


def main(outdir):
    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=False)
    checks = []

    def record(name, passed, detail):
        checks.append(dict(check=name, passed=bool(passed), detail=detail))
        print(f"{'PASS' if passed else 'FAIL'} {name}: {detail}")

    def attempt(name, policy, steps, **limits):
        config = dict(run_kind="selfcheck", model="SCRIPTED-SELF-CHECK",
                      _test_client=ScriptedClient(steps), max_calls=8, wall_seconds=20)
        config.update(limits)
        return run_one("compat", policy, config, outdir / name)

    # Checks 1-3: fixed patches for compat, time, dedup
    for task in PATCHES:
        workspace = prepare_task(task, outdir / f"patch_{task}")
        (workspace / allowed_source(task)).write_text(PATCHES[task], encoding="utf-8")
        public = run_development_tests(task, workspace)
        final = evaluate_artifact(task, workspace, outdir / f"evaluation_{task}")
        record(f"fixed_patch_{task}", public["passed"] and final["passed"] and bool(public.get("command")),
               f"public={public['passed']}, independent_evaluation={final['passed']}")

    # Check 4: public failure cannot pass final evaluation
    workspace = prepare_task("compat", outdir / "public_regression")
    regression = PATCHES["compat"].replace(
        "    keys =",
        '    if "user_id" in event and "actor_id" in event:\n        raise ValueError("Regression")\n    keys =',
    )
    (workspace / allowed_source("compat")).write_text(regression, encoding="utf-8")
    final = evaluate_artifact("compat", workspace, outdir / "regression_evaluation")
    record("public_failure_cannot_pass_final_evaluation", not final["public"]["passed"]
           and final["heldout"]["passed"] and not final["passed"],
           f"public={final['public']['passed']}, heldout={final['heldout']['passed']}, combined={final['passed']}")

    # Check 5: test subprocess does not inherit API_KEY
    sentinel = "SELF_CHECK_FAKE_SECRET_123"
    (workspace / allowed_source("compat")).write_text(
        PATCHES["compat"] + '\nimport os\nprint(os.getenv("API_KEY", "KEY_ABSENT"))\n',
        encoding="utf-8",
    )
    with patch.dict(os.environ, {"API_KEY": sentinel}):
        result = run_development_tests("compat", workspace)
    record("test_process_does_not_inherit_api_key", sentinel not in result["output"]
           and "KEY_ABSENT" in result["output"], "API_KEY absent in test subprocess")

    write_good = ("write_file", dict(path=allowed_source("compat"), content=PATCHES["compat"]))
    bad = (ROOT / "baseline" / allowed_source("compat")).read_text(encoding="utf-8")
    write_bad = ("write_file", dict(path=allowed_source("compat"), content=bad))
    finish = ("finish", dict(summary="Deterministic test completion"))

    # Check 6: requested accepts bad patch, evaluator fails, verification_receipt is None
    result = attempt("requested_bad", "requested", [[write_bad, finish]])
    record("requested_accepts_but_evaluator_fails", result["status"] == "completed"
           and not result["evaluation"]["passed"] and result["verification_receipt"] is None,
           f"status={result['status']}, independent_evaluation={result['evaluation']['passed']}, receipt={result['verification_receipt']}")

    # Check 7: stale pass is rejected then repaired, receipt populated
    result = attempt("stale_then_repair", "verified", [
        [["load_skill", {}], write_good, ["run_tests", {}], write_bad, finish], [write_good, finish]])
    events = [json.loads(line) for line in (outdir / "stale_then_repair/events.jsonl").read_text(encoding="utf-8").splitlines()]
    finishes = [event["accepted"] for event in events if event["event"] == "finish"]
    run_start = next(event for event in events if event["event"] == "run_start")
    receipt = result.get("verification_receipt") or {}
    receipt_ok = (
        "verification_receipt" not in run_start
        and run_start.get("spec_mode") == "contract"
        and run_start.get("agents_mode") == "minimal"
        and receipt.get("hashes_match") is True
        and receipt.get("passed") is True
        and bool(receipt.get("command"))
    )
    record("stale_pass_is_rejected_then_repaired", finishes == [False, True] and result["evaluation"]["passed"]
           and result["counts"]["automatic_test_runs"] == 2 and receipt_ok,
           f"finish_acceptance={finishes}, auto_tests={result['counts']['automatic_test_runs']}, receipt_ok={receipt_ok}")

    # Check 8: plain text finish uses completion gate
    result = attempt("plain_finish", "verified", ["Done", [write_good], "Done"])
    record("plain_text_uses_completion_gate", result["status"] == "completed" and result["evaluation"]["passed"]
           and result["counts"]["automatic_test_runs"] == 2,
           f"status={result['status']}, auto_tests={result['counts']['automatic_test_runs']}")

    # Check 9: path boundary
    result = attempt("invalid_path", "requested", [[
        ("write_file", dict(path="../outside.py", content="bad")), finish]])
    path_events = (outdir / "invalid_path/events.jsonl").read_text(encoding="utf-8")
    record("path_boundary", "Path is outside the allowed files" in path_events
           and not (outdir / "invalid_path/outside.py").exists(), "parent traversal rejected")

    # Check 10: API failure is saved
    result = attempt("api_failure", "requested", [RuntimeError("intentional API failure")])
    record("api_failure_is_saved", result["status"] == "api_error"
           and (outdir / "api_failure/summary.json").exists(), f"status={result['status']}")

    # Check 11: automatic test consumes budget
    result = attempt("tool_budget", "verified", [[finish]], max_tool_calls=1)
    record("automatic_test_consumes_budget", result["status"] == "tool_budget"
           and result["counts"]["automatic_test_runs"] == 0, f"status={result['status']}")

    # Check 12: model budget stop
    result = attempt("model_budget", "verified", ["Done"], max_calls=1)
    record("model_budget_stop", result["status"] == "model_budget", f"status={result['status']}")

    # Check 13: spec_mode="vibe", agents_mode="verbose", invalid mode ValueError before mkdir, DX hint
    ws_vv = prepare_task("compat", outdir / "vibe_verbose_ws", spec_mode="vibe", agents_mode="verbose")
    req_text = (ws_vv / "requirements.md").read_text(encoding="utf-8").strip()
    agents_text = (ws_vv / "AGENTS.md").read_text(encoding="utf-8")
    bad_spec_dir = outdir / "should_not_exist_spec"
    bad_agents_dir = outdir / "should_not_exist_agents"
    spec_err = False
    try:
        prepare_task("compat", bad_spec_dir, spec_mode="invalid")
    except ValueError:
        spec_err = not bad_spec_dir.exists()
    agents_err = False
    try:
        prepare_task("compat", bad_agents_dir, agents_mode="invalid")
    except ValueError:
        agents_err = not bad_agents_dir.exists()
    dx_hint_ok = False
    try:
        run_one("compat", "requested", dict(base_url="", model=""), outdir / "should_not_exist_dx")
    except ValueError as exc:
        msg = str(exc)
        dx_hint_ok = (
            "http://127.0.0.1:8000/v1" in msg
            and "curl -s http://127.0.0.1:8000/v1/models" in msg
            and "MODEL_ID" in msg
            and not (outdir / "should_not_exist_dx").exists()
        )
    check13_ok = (
        req_text == VIBE_PROMPTS["compat"]
        and (ws_vv / "test_public.py").is_file()
        and agents_text == VERBOSE_AGENTS_MD
        and len(agents_text.split()) >= 750
        and spec_err
        and agents_err
        and dx_hint_ok
    )
    record("vibe_verbose_modes_and_validation", check13_ok,
           f"vibe_match={req_text == VIBE_PROMPTS['compat']}, verbose_words={len(agents_text.split())}, "
           f"spec_err={spec_err}, agents_err={agents_err}, dx_hint_ok={dx_hint_ok}")

    # Check 14: reasoning_content preserved when non-null and omitted when null
    rc_client = ScriptedClient([
        dict(reasoning_content="step 1 trace", tool_calls=[("read_file", {"path": allowed_source("compat")})]),
        dict(reasoning_content=None, tool_calls=[write_good]),
        dict(tool_calls=[finish]),
    ])
    rc_res = run_one("compat", "verified", dict(
        run_kind="selfcheck", model="SCRIPTED-SELF-CHECK", _test_client=rc_client,
        max_calls=6, wall_seconds=20,
    ), outdir / "reasoning_preserve")
    turn2_assistants = [m for m in rc_client.received_messages[1] if m.get("role") == "assistant"]
    turn3_assistants = [m for m in rc_client.received_messages[2] if m.get("role") == "assistant"]
    rc_preserved = len(turn2_assistants) == 1 and turn2_assistants[0].get("reasoning_content") == "step 1 trace"
    null_omitted = len(turn3_assistants) == 2 and "reasoning_content" not in turn3_assistants[1]
    record("reasoning_content_preserved_and_null_excluded",
           rc_res["status"] == "completed" and rc_preserved and null_omitted,
           f"preserved={rc_preserved}, null_omitted={null_omitted}")

    # Check 15: analyze_runs.py excludes selfcheck & incomplete, computes all 4 lenses, stale_edit_rejections, nested tokens
    fixture = outdir / "analyze_fixture"
    fixture.mkdir()
    # Selfcheck summary (must be excluded)
    _write_synthetic_llm_run(
        fixture / "ignored_selfcheck",
        dict(task="compat", policy="verified", spec_mode="vibe", agents_mode="minimal",
             run_kind="selfcheck", status="completed", agent_elapsed_seconds=1.0, total_elapsed_seconds=1.1,
             counts=dict(model_calls=1, tool_calls=1, public_test_runs=1, automatic_test_runs=0),
             evaluation=dict(passed=False, public=dict(passed=False), heldout=dict(passed=False))),
        [],
    )
    # Archived incomplete summary (must be excluded)
    _write_synthetic_llm_run(
        fixture / "compat_r1_vibe_verified.incomplete.1700000000",
        dict(task="compat", policy="verified", spec_mode="vibe", agents_mode="minimal",
             run_kind="llm", status="api_error", agent_elapsed_seconds=99.0, total_elapsed_seconds=99.5,
             counts=dict(model_calls=1, tool_calls=0, public_test_runs=0, automatic_test_runs=0),
             evaluation=dict(passed=False, public=dict(passed=False), heldout=dict(passed=False))),
        [],
    )
    # Run 1: PASS, stale_edit_rejections=1, repeated_reads=1, skill_loaded=True, tool_arg_errors=1, post_pass_writes=2, nested tokens
    _write_synthetic_llm_run(
        fixture / "compat_r1_vibe_verified",
        dict(task="compat", policy="verified", spec_mode="vibe", agents_mode="minimal",
             run_kind="llm", status="completed", agent_elapsed_seconds=10.0, total_elapsed_seconds=10.5,
             counts=dict(model_calls=2, tool_calls=9, public_test_runs=3, automatic_test_runs=2),
             evaluation=dict(passed=True, public=dict(passed=True), heldout=dict(passed=True)),
             provider_usage_records=[
                 dict(prompt_tokens=100, completion_tokens=40,
                      prompt_tokens_details=dict(cached_tokens=60),
                      completion_tokens_details=dict(reasoning_tokens=15)),
                 dict(prompt_tokens=150, completion_tokens=60,
                      completion_tokens_details=dict(reasoning_tokens=25)),
             ]),
        [
            dict(event="model_response", duration_seconds=2.5),
            dict(event="tool_result", name="load_skill", duration_seconds=0.01, result=dict(path="SKILL.md", content="ok")),
            dict(event="tool_result", name="read_file", duration_seconds=0.01, result=dict(path="requirements.md", content="r")),
            dict(event="tool_result", name="read_file", duration_seconds=0.01, result=dict(path="requirements.md", content="r")),
            dict(event="tool_argument_error", call={}, result=dict(error="bad json")),
            dict(event="tool_start", name="write_file", arguments=dict(path="eventkit/compat.py")),
            dict(event="tool_result", name="write_file", duration_seconds=0.01, result=dict(source_hash_before="h0", source_hash_after="h1")),
            dict(event="tool_result", name="run_tests", duration_seconds=0.2, result=dict(passed=True, source_hash_after="h1")),
            dict(event="tool_start", name="write_file", arguments=dict(path="eventkit/compat.py")),
            dict(event="tool_result", name="write_file", duration_seconds=0.01, result=dict(source_hash_before="h1", source_hash_after="h2")),
            dict(event="tool_result", name="run_tests", duration_seconds=0.2, result=dict(passed=False, source_hash_after="h2")),
            dict(event="finish", accepted=False),
            dict(event="model_response", duration_seconds=3.0),
            dict(event="tool_start", name="write_file", arguments=dict(path="eventkit/compat.py")),
            dict(event="tool_result", name="write_file", duration_seconds=0.01, result=dict(source_hash_before="h2", source_hash_after="h3")),
            dict(event="tool_result", name="run_tests", duration_seconds=0.2, result=dict(passed=True, source_hash_after="h3")),
            dict(event="finish", accepted=True),
        ],
    )
    # Run 2: PASS
    _write_synthetic_llm_run(
        fixture / "compat_r2_vibe_verified",
        dict(task="compat", policy="verified", spec_mode="vibe", agents_mode="minimal",
             run_kind="llm", status="completed", agent_elapsed_seconds=8.0, total_elapsed_seconds=8.2,
             counts=dict(model_calls=1, tool_calls=2, public_test_runs=1, automatic_test_runs=0),
             evaluation=dict(passed=True, public=dict(passed=True), heldout=dict(passed=True)),
             provider_usage_records=[
                 dict(prompt_tokens=200, completion_tokens=50,
                      prompt_tokens_details=dict(cached_tokens=40),
                      completion_tokens_details=dict(reasoning_tokens=10)),
             ]),
        [dict(event="model_response", duration_seconds=4.0), dict(event="finish", accepted=True)],
    )
    # Run 3: Oracle Illusion (public PASS, heldout FAIL)
    _write_synthetic_llm_run(
        fixture / "compat_r3_vibe_verified",
        dict(task="compat", policy="verified", spec_mode="vibe", agents_mode="minimal",
             run_kind="llm", status="completed", agent_elapsed_seconds=12.0, total_elapsed_seconds=12.3,
             counts=dict(model_calls=1, tool_calls=2, public_test_runs=1, automatic_test_runs=0),
             evaluation=dict(passed=False, public=dict(passed=True), heldout=dict(passed=False)),
             provider_usage_records=[
                 dict(prompt_tokens=200, completion_tokens=50),
             ]),
        [dict(event="model_response", duration_seconds=5.0), dict(event="finish", accepted=True)],
    )
    analyze_out = outdir / "analyze_out"
    metrics = write_analysis(fixture, analyze_out)
    grp = metrics["by_task_condition"][0]
    svg_text = (analyze_out / "run_distribution.svg").read_text(encoding="utf-8")
    md_text = (analyze_out / "results.md").read_text(encoding="utf-8")
    check15_ok = (
        metrics["schema_version"] == "1.0"
        and metrics["total_runs"] == 3
        and grp["n"] == 3
        and grp["c"] == 2
        and abs(grp["pass_at_1"] - 2 / 3) < 1e-5
        and grp["pass_at_3"] == 1.0
        and abs(grp["pass_pow_2"] - 1 / 3) < 1e-5
        and grp["pass_pow_3"] == 0.0
        and abs(grp["pass_pow_3_plugin"] - (2 / 3) ** 3) < 1e-5
        and grp["consistency_tier"] == "불안정 1~2/3"
        and grp["oracle_illusion_count"] == 1
        and abs(grp["oracle_illusion_rate_evaluated"] - 1 / 3) < 1e-5
        and abs(grp["oracle_illusion_rate_given_public_pass"] - 1 / 3) < 1e-5
        and grp["stale_edit_rejections"] == 1
        and grp["repeated_reads"] == 1
        and grp["skill_loaded_count"] == 1
        and grp["tool_arg_errors"] == 1
        and grp["post_pass_writes"] == 2
        and grp["prompt_tokens"] == 650
        and grp["completion_tokens"] == 200
        and grp["cached_tokens"] == 100
        and grp["reasoning_tokens"] == 50
        and "\u00b7" not in svg_text
        and "\u00b7" not in md_text
        and (analyze_out / "metrics_summary.json").is_file()
        and (analyze_out / "runs.csv").is_file()
    )
    record("analyze_runs_four_lenses_and_selfcheck_exclusion", check15_ok,
           f"total_runs={metrics['total_runs']}, c/n={grp['c']}/{grp['n']}, pass^2={grp['pass_pow_2']}, "
           f"illusion={grp['oracle_illusion_count']}, stale_rej={grp['stale_edit_rejections']}, "
           f"cached={grp['cached_tokens']}, reasoning={grp['reasoning_tokens']}")

    # Check 16: --resume skips completed runs and archives incomplete/api_error folders before re-running
    resume_root = outdir / "resume_test"
    resume_root.mkdir()
    done_dir = resume_root / "compat_r1_minimal_verified"
    done_dir.mkdir()
    (done_dir / "marker.txt").write_text("keep-me", encoding="utf-8")
    (done_dir / "summary.json").write_text(json.dumps(dict(
        task="compat", policy="verified", spec_mode="contract", agents_mode="minimal",
        run_kind="selfcheck", status="completed", counts=dict(model_calls=1, tool_calls=1, public_test_runs=1, automatic_test_runs=0),
        evaluation=dict(passed=True),
    )), encoding="utf-8")
    err_dir = resume_root / "compat_r1_verbose_verified"
    err_dir.mkdir()
    (err_dir / "summary.json").write_text(json.dumps(dict(status="api_error")), encoding="utf-8")
    crash_dir = resume_root / "compat_r2_verbose_verified"
    crash_dir.mkdir()
    (crash_dir / "events.jsonl").write_text('{"event":"run_start"}\n', encoding="utf-8")

    # Verify batch36, ablation6, contrast12, contrast18, contrast36 schedules, thinking_mode validation, and ChatClient payload
    b36 = build_schedule(dict(out=str(outdir / "b36_plan"), batch36=True))
    ab6 = build_schedule(dict(out=str(resume_root), ablation6=True))
    c12 = build_schedule(dict(out=str(outdir / "c12_plan"), contrast12=True))
    c18 = build_schedule(dict(out=str(outdir / "c18_plan"), contrast18=True))
    c36 = build_schedule(dict(out=str(outdir / "c36_plan"), contrast36=True))
    captured_contrast_cli = []
    with patch("harness.run_schedule", side_effect=lambda sched, cfg, resume=False: captured_contrast_cli.append((len(sched), cfg["thinking_mode"]))):
        harness_main(["--contrast18", "--out", str(outdir / "c18_cli")])
        harness_main(["--contrast36", "--out", str(outdir / "c36_cli")])
    c36_order_ok = all(
        [c36[(rep - 1) * 6 + t_idx * 2][1], c36[(rep - 1) * 6 + t_idx * 2 + 1][1]]
        == (["requested", "verified"] if rep % 2 == 1 else ["verified", "requested"])
        for rep in range(1, 7)
        for t_idx in range(3)
    )
    resume_subset = ab6[:3]  # done_dir, err_dir, crash_dir
    resume_client = ScriptedClient([[write_good, finish], [write_good, finish]])
    resume_cfg = default_config()
    resume_cfg.update(run_kind="selfcheck", model="SCRIPTED-SELF-CHECK", _test_client=resume_client,
                      max_calls=4, wall_seconds=20)
    resumed = run_schedule(resume_subset, resume_cfg, resume=True)
    archived_err = list(resume_root.glob("compat_r1_verbose_verified.incomplete.*"))
    archived_crash = list(resume_root.glob("compat_r2_verbose_verified.incomplete.*"))

    bad_think_dir = outdir / "should_not_exist_think"
    bad_think_err = False
    try:
        run_one("compat", "requested", dict(
            run_kind="selfcheck", model="SCRIPTED-SELF-CHECK",
            _test_client=ScriptedClient([[write_good, finish]]),
            thinking_mode="invalid",
        ), bad_think_dir)
    except ValueError:
        bad_think_err = not bad_think_dir.exists()

    thinkoff_res = attempt("thinkoff_check", "requested", [[write_good, finish]], thinking_mode="off")
    thinkoff_summary = json.loads((outdir / "thinkoff_check/summary.json").read_text(encoding="utf-8"))
    thinkoff_events = [
        json.loads(line)
        for line in (outdir / "thinkoff_check/events.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    thinkoff_start = next(ev for ev in thinkoff_events if ev["event"] == "run_start")

    captured_payloads = []

    def _fake_urlopen(request, timeout=None):
        captured_payloads.append(json.loads(request.data.decode("utf-8")))
        return io.BytesIO(json.dumps(dict(choices=[dict(message=dict(role="assistant", content="ok"))])).encode("utf-8"))

    with patch("urllib.request.urlopen", side_effect=_fake_urlopen):
        cfg_default = default_config()
        cfg_default.update(base_url="http://127.0.0.1:8000/v1", model="TEST-MODEL", thinking_mode="default")
        ChatClient(cfg_default).complete([dict(role="user", content="hi")], timeout=5)
        cfg_off = dict(cfg_default, thinking_mode="off")
        ChatClient(cfg_off).complete([dict(role="user", content="hi")], timeout=5)

    payload_ok = (
        len(captured_payloads) == 2
        and "chat_template_kwargs" not in captured_payloads[0]
        and captured_payloads[1].get("chat_template_kwargs") == {"enable_thinking": False}
    )
    check16_ok = (
        len(b36) == 36
        and len({item[4] for item in b36}) == 36
        and len(ab6) == 6
        and len(c12) == 12
        and len({item[4] for item in c12}) == 12
        and all(item[2] == "contract" and item[3] == "minimal" and "_thinkoff_" in item[4] for item in c12)
        and len(c18) == 18
        and len({item[4] for item in c18}) == 18
        and {item[0] for item in c18} == {"compat", "time", "dedup"}
        and all(item[2] == "contract" and item[3] == "minimal" and "_thinkoff_" in item[4] for item in c18)
        and len(c36) == 36
        and len({item[4] for item in c36}) == 36
        and {item[0] for item in c36} == {"compat", "time", "dedup"}
        and all(item[2] == "contract" and item[3] == "minimal" and "_thinkoff_" in item[4] for item in c36)
        and c36_order_ok
        and captured_contrast_cli == [(18, "off"), (36, "off")]
        and bad_think_err
        and thinkoff_res["thinking_mode"] == "off"
        and thinkoff_summary.get("thinking_mode") == "off"
        and thinkoff_start.get("thinking_mode") == "off"
        and payload_ok
        and (done_dir / "marker.txt").read_text(encoding="utf-8") == "keep-me"
        and len(archived_err) == 1
        and len(archived_crash) == 1
        and all(r["status"] == "completed" and r["evaluation"]["passed"] for r in resumed)
    )
    record("resume_skips_completed_and_archives_incomplete", check16_ok,
           f"b36={len(b36)}, ab6={len(ab6)}, c12={len(c12)}, c18={len(c18)}, c36={len(c36)}, "
           f"c36_order_ok={c36_order_ok}, bad_think_err={bad_think_err}, "
           f"payload_ok={payload_ok}, archived_err={len(archived_err)}, archived_crash={len(archived_crash)}")

    (outdir / "selfcheck_summary.json").write_text(json.dumps(
        dict(run_kind="selfcheck", checks=checks, passed=all(c["passed"] for c in checks)), indent=2) + "\n",
        encoding="utf-8",
    )
    if not all(check["passed"] for check in checks):
        raise SystemExit(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", help="New directory under checks/; default is a unique checks/selfcheck_* directory")
    args = parser.parse_args()
    check_root = ROOT / "checks"
    check_root.mkdir(exist_ok=True)
    path = Path(args.out).resolve() if args.out else Path(tempfile.mkdtemp(prefix="selfcheck_", dir=check_root))
    if not path.is_relative_to(check_root.resolve()):
        parser.error("Selfcheck output must be inside this code directory's checks/")
    if args.out is None:
        path.rmdir()  # main() creates and owns its new directory.
    main(path)
