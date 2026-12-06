"""A small native-tool agent: one harness, two completion policies."""
import argparse
import json
import os
from pathlib import Path
import platform
import sys
import time
import urllib.error
import urllib.request
from evaluation import evaluate_artifact, file_hash, run_development_tests
from tasks import (
    ROOT,
    TASKS,
    VALID_AGENTS_MODES,
    VALID_SPEC_MODES,
    VALID_THINKING_MODES,
    allowed_source,
    prepare_task,
    source_hash,
)

RESUMABLE_DONE_STATUSES = ("completed", "model_budget", "tool_budget", "wall_budget")
RESUMABLE_RETRY_STATUSES = ("interrupted", "api_error", "harness_error")

BATCH36_CELL_ORDERS = (
    (("contract", "requested"), ("contract", "verified"), ("vibe", "requested"), ("vibe", "verified")),
    (("vibe", "verified"), ("vibe", "requested"), ("contract", "verified"), ("contract", "requested")),
    (("contract", "verified"), ("vibe", "verified"), ("contract", "requested"), ("vibe", "requested")),
)

ABLATION6_MODE_ORDERS = (
    ("minimal", "verbose"),
    ("verbose", "minimal"),
    ("minimal", "verbose"),
)

CONTRAST12_POLICY_ORDERS = (
    ("requested", "verified"),
    ("verified", "requested"),
    ("requested", "verified"),
)

CONTRAST36_POLICY_ORDERS = (
    ("requested", "verified"),
    ("verified", "requested"),
    ("requested", "verified"),
    ("verified", "requested"),
    ("requested", "verified"),
    ("verified", "requested"),
)


def default_config():
    return dict(
        base_url=os.getenv("LLM_BASE_URL", ""),
        model=os.getenv("MODEL_ID", ""),
        api_key=os.getenv("API_KEY", ""),
        max_calls=20,
        max_tool_calls=80,
        wall_seconds=900,
        request_timeout=300,
        test_timeout=20,
        temperature=None,
        max_tokens=None,
        environment_id=os.getenv("LLM_ENV_ID", ""),
        spec_mode="contract",
        agents_mode="minimal",
        thinking_mode="default",
        run_kind="llm",
    )


def _tool(name, description, properties=None):
    properties = properties or {}
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": list(properties),
                "additionalProperties": False,
            },
        },
    }


STRING = {"type": "string"}
TOOLS = [
    _tool("list_files", "List readable workspace files and the one writable source file."),
    _tool("read_file", "Read an allowed workspace file.", {"path": STRING}),
    _tool("write_file", "Replace the allowed source file with complete UTF-8 text.",
          {"path": STRING, "content": STRING}),
    _tool("run_tests", "Run the fixed public tests against the current sources."),
    _tool("load_skill", "Read the body of the shared event-contract review Skill."),
    _tool("finish", "Request completion with a short description of the implemented change.",
          {"summary": STRING}),
]


class ChatClient:
    def __init__(self, config):
        self.config = config

    def complete(self, messages, timeout):
        cfg = self.config
        url = cfg["base_url"].rstrip("/")
        if not url.endswith("/chat/completions"):
            url += "/chat/completions"
        payload = dict(model=cfg["model"], messages=messages, tools=TOOLS)
        for key in ("temperature", "max_tokens"):
            if cfg[key] is not None:
                payload[key] = cfg[key]
        if cfg.get("thinking_mode") == "off":
            payload["chat_template_kwargs"] = {"enable_thinking": False}
        headers = {"Content-Type": "application/json"}
        if cfg["api_key"]:
            headers["Authorization"] = "Bearer " + cfg["api_key"]
        request = urllib.request.Request(url, json.dumps(payload).encode("utf-8"), headers)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return json.load(response)
        except urllib.error.HTTPError as exc:
            # Never log request headers or a provider error body that might echo credentials.
            raise RuntimeError(f"HTTP {exc.code}: {exc.reason}") from None


class BudgetStop(Exception):
    pass


def _build_verification_receipt(evidence, environment_id):
    if evidence is None:
        return None
    before = evidence.get("source_hash_before")
    after = evidence.get("source_hash_after")
    return dict(
        source_hash_before=before,
        source_hash_after=after,
        hashes_match=bool(before is not None and before == after),
        test_hash=evidence.get("test_hash"),
        environment_id=environment_id,
        command=evidence.get("command"),
        returncode=evidence.get("returncode"),
        elapsed_seconds=evidence.get("elapsed_seconds"),
        passed=evidence.get("passed"),
    )


def run_one(task_id, policy, config, outdir):
    """Run one agent attempt, save JSONL, and score its final file independently."""
    if task_id not in TASKS or policy not in ("requested", "verified"):
        raise ValueError("Unknown task or completion policy")
    cfg = default_config()
    cfg.update(config)
    if cfg["spec_mode"] not in VALID_SPEC_MODES:
        raise ValueError(f"Invalid spec_mode {cfg['spec_mode']!r}; expected one of {VALID_SPEC_MODES}")
    if cfg["agents_mode"] not in VALID_AGENTS_MODES:
        raise ValueError(f"Invalid agents_mode {cfg['agents_mode']!r}; expected one of {VALID_AGENTS_MODES}")
    if cfg["thinking_mode"] not in VALID_THINKING_MODES:
        raise ValueError(f"Invalid thinking_mode {cfg['thinking_mode']!r}; expected one of {VALID_THINKING_MODES}")
    scripted = cfg.get("_test_client")
    if scripted is not None and cfg["run_kind"] != "selfcheck":
        raise ValueError("Scripted clients must be labelled run_kind='selfcheck'")
    if scripted is None and (not cfg["base_url"] or not cfg["model"]):
        raise ValueError(
            "Set LLM_BASE_URL and MODEL_ID (and API_KEY when required).\n"
            "Local oMLX quick setup:\n"
            "  export LLM_BASE_URL='http://127.0.0.1:8000/v1'\n"
            "  curl -s http://127.0.0.1:8000/v1/models\n"
            "  export MODEL_ID='<model-id-from-above>'"
        )
    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=False)
    started = time.monotonic()
    workspace = prepare_task(
        task_id,
        outdir / "workspace",
        spec_mode=cfg["spec_mode"],
        agents_mode=cfg["agents_mode"],
    )
    writable = allowed_source(task_id)
    readable = {"AGENTS.md", "requirements.md", "SKILL.md", "test_public.py"}
    readable.update("eventkit/" + path.name for path in (ROOT / "baseline/eventkit").glob("*.py"))
    counts = dict(model_calls=0, tool_calls=0, public_test_runs=0, automatic_test_runs=0)
    evidence, status, finish_summary = None, "running", ""
    client = scripted or ChatClient(cfg)
    usage_records = []

    def log(event, **data):
        record = dict(event=event, elapsed_seconds=time.monotonic() - started, **data)
        with (outdir / "events.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")

    def remaining():
        return cfg["wall_seconds"] - (time.monotonic() - started)

    def check_budget():
        if remaining() <= 0:
            raise BudgetStop("wall_budget")

    def safe_file(relative, writing=False):
        if relative not in ({writable} if writing else readable):
            raise ValueError("Path is outside the allowed files")
        path = workspace / relative
        if path.is_symlink() or not path.resolve().is_relative_to(workspace.resolve()):
            raise ValueError("Symlinks and paths outside the workspace are forbidden")
        return path

    def execute(name, args, origin="model"):
        nonlocal evidence, status, finish_summary
        check_budget()
        if counts["tool_calls"] >= cfg["max_tool_calls"]:
            raise BudgetStop("tool_budget")
        counts["tool_calls"] += 1
        log("tool_start", name=name, arguments=args, origin=origin)
        began = time.monotonic()
        try:
            if name == "list_files":
                result = dict(readable=sorted(readable), writable=[writable])
            elif name in ("read_file", "load_skill"):
                path = "SKILL.md" if name == "load_skill" else args["path"]
                result = dict(path=path, content=safe_file(path).read_text(encoding="utf-8"))
            elif name == "write_file":
                content = args["content"]
                if not isinstance(content, str) or len(content) > 60000:
                    raise ValueError("Source must be text of at most 60000 characters")
                before = source_hash(workspace)
                safe_file(args["path"], writing=True).write_text(content, encoding="utf-8")
                result = dict(source_hash_before=before, source_hash_after=source_hash(workspace))
            elif name == "run_tests":
                counts["public_test_runs"] += 1
                counts["automatic_test_runs"] += int(origin == "completion_gate")
                result = run_development_tests(task_id, workspace, min(cfg["test_timeout"], remaining()))
                evidence = result
            elif name == "finish":
                current = source_hash(workspace)
                fresh = bool(evidence and evidence["passed"] and evidence["source_hash_after"] == current)
                if policy == "verified" and not fresh:
                    execute("run_tests", {}, origin="completion_gate")
                    current = source_hash(workspace)
                    fresh = bool(evidence and evidence["passed"] and evidence["source_hash_after"] == current)
                check_budget()
                accepted = policy == "requested" or fresh
                result = dict(accepted=accepted, source_hash=current,
                              reason="accepted" if accepted else "Current sources must pass the fixed public tests.")
                if not accepted:
                    result["public_test_feedback"] = evidence
                log("finish", policy=policy, origin=origin, **result)
                if accepted:
                    status, finish_summary = "completed", str(args.get("summary", ""))
            else:
                raise ValueError("Unknown tool")
        except BudgetStop:
            log("tool_error", name=name, origin=origin, error="Budget exhausted")
            raise
        except Exception as exc:
            result = dict(error=f"{type(exc).__name__}: {exc}")
        log("tool_result", name=name, origin=origin, duration_seconds=time.monotonic() - began, result=result)
        return result

    public_config = {key: cfg[key] for key in default_config() if key != "api_key"}
    environment = dict(
        python=sys.version,
        platform=platform.platform(),
        harness_hashes={p: file_hash(ROOT / p) for p in ("harness.py", "tasks.py", "evaluation.py")},
    )
    log(
        "run_start",
        task=task_id,
        policy=policy,
        spec_mode=cfg["spec_mode"],
        agents_mode=cfg["agents_mode"],
        thinking_mode=cfg["thinking_mode"],
        environment_id=cfg["environment_id"],
        config=public_config,
        environment=environment,
        baseline_hash=source_hash(workspace),
    )
    shared = "\n\n".join(
        f"## {name}\n{safe_file(name).read_text(encoding='utf-8')}"
        for name in ("AGENTS.md", "requirements.md")
    )
    metadata = safe_file("SKILL.md").read_text(encoding="utf-8").split("---", 2)[1].strip()
    shared += "\n\n## Available Skill (call load_skill to read the body)\n" + metadata
    messages = [
        dict(
            role="system",
            content="You are implementing a small Python SDK change. "
            "Use the supplied tools. Read source and public tests, implement the contract, and request finish.\n\n"
            + shared,
        ),
        dict(role="user", content=f"Implement task {task_id}. Writable file: {writable}."),
    ]
    log("initial_context", messages=messages)
    try:
        while status == "running":
            check_budget()
            if counts["model_calls"] >= cfg["max_calls"]:
                raise BudgetStop("model_budget")
            counts["model_calls"] += 1
            log("model_request", call=counts["model_calls"], message_count=len(messages))
            began = time.monotonic()
            try:
                response = client.complete(messages, min(cfg["request_timeout"], remaining()))
                message = response["choices"][0]["message"]
                if message.get("role", "assistant") != "assistant":
                    raise ValueError("Expected an assistant message")
            except Exception as exc:
                log("model_error", error=f"{type(exc).__name__}: {exc}",
                    duration_seconds=time.monotonic() - began)
                status = "api_error"
                break
            log("model_response", response=response, duration_seconds=time.monotonic() - began)
            if response.get("usage") is not None:
                usage_records.append(response["usage"])
            check_budget()
            assistant = {key: message[key] for key in ("role", "content", "tool_calls") if key in message}
            if message.get("reasoning_content") is not None:
                assistant["reasoning_content"] = message["reasoning_content"]
            assistant["role"] = "assistant"
            messages.append(assistant)
            calls = message.get("tool_calls") or []
            if not calls:
                result = execute("finish", {"summary": message.get("content") or ""}, origin="plain_text")
                if status == "running":
                    feedback = "Completion rejected. Continue implementing.\n" + json.dumps(result, ensure_ascii=False)
                    messages.append(dict(role="user", content=feedback))
                    log("continuation", content=feedback)
            for call in calls:
                try:
                    arguments = json.loads(call["function"]["arguments"])
                    if not isinstance(arguments, dict):
                        raise ValueError("Tool arguments must be a JSON object")
                except (ValueError, KeyError, TypeError) as exc:
                    check_budget()
                    if counts["tool_calls"] >= cfg["max_tool_calls"]:
                        raise BudgetStop("tool_budget")
                    counts["tool_calls"] += 1
                    result = dict(error=f"Invalid tool arguments: {exc}")
                    log("tool_argument_error", call=call, result=result)
                else:
                    result = execute(call["function"]["name"], arguments)
                messages.append(dict(role="tool", tool_call_id=call["id"], content=json.dumps(result, ensure_ascii=False)))
                if status == "completed":
                    break
    except BudgetStop as exc:
        status = str(exc)
        log("budget_stop", reason=status)
    except KeyboardInterrupt:
        status = "interrupted"
        log("interrupted")
    except Exception as exc:
        status = "harness_error"
        log("harness_error", error=f"{type(exc).__name__}: {exc}")

    agent_elapsed = time.monotonic() - started
    try:
        evaluation = evaluate_artifact(task_id, workspace, outdir / "artifact", cfg["test_timeout"])
    except Exception as exc:
        evaluation = dict(passed=False, error=f"{type(exc).__name__}: {exc}")
    log("external_evaluation", result=evaluation)
    verification_receipt = _build_verification_receipt(evidence, cfg["environment_id"])
    summary = dict(
        task=task_id,
        policy=policy,
        spec_mode=cfg["spec_mode"],
        agents_mode=cfg["agents_mode"],
        thinking_mode=cfg["thinking_mode"],
        run_kind=cfg["run_kind"],
        status=status,
        config=public_config,
        environment=environment,
        counts=counts,
        agent_elapsed_seconds=agent_elapsed,
        total_elapsed_seconds=time.monotonic() - started,
        finish_summary=finish_summary,
        last_public_evidence=evidence,
        verification_receipt=verification_receipt,
        evaluation=evaluation,
        provider_usage_records=usage_records,
    )
    (outdir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    log("run_end", status=status, evaluation_passed=evaluation["passed"])
    return summary


def build_schedule(args):
    """Build the ordered list of (task, policy, spec_mode, agents_mode, outdir) runs."""
    out_root = Path(args["out"])
    if args.get("batch18"):
        schedule = []
        for repeat in range(3):
            for index, task in enumerate(TASKS):
                policies = ("requested", "verified") if (repeat + index) % 2 == 0 else ("verified", "requested")
                for policy in policies:
                    schedule.append((task, policy, "contract", "minimal", str(out_root / f"{task}_r{repeat + 1}_{policy}")))
        return schedule
    if args.get("batch36"):
        schedule = []
        for repeat, cells in enumerate(BATCH36_CELL_ORDERS, start=1):
            for task in ("compat", "time", "dedup"):
                for spec_mode, policy in cells:
                    schedule.append((
                        task,
                        policy,
                        spec_mode,
                        "minimal",
                        str(out_root / f"{task}_r{repeat}_{spec_mode}_{policy}"),
                    ))
        return schedule
    if args.get("ablation6"):
        schedule = []
        for repeat, modes in enumerate(ABLATION6_MODE_ORDERS, start=1):
            for agents_mode in modes:
                schedule.append((
                    "compat",
                    "verified",
                    "contract",
                    agents_mode,
                    str(out_root / f"compat_r{repeat}_{agents_mode}_verified"),
                ))
        return schedule
    if args.get("contrast12"):
        schedule = []
        for repeat, policies in enumerate(CONTRAST12_POLICY_ORDERS, start=1):
            for task in ("compat", "dedup"):
                for policy in policies:
                    schedule.append((
                        task,
                        policy,
                        "contract",
                        "minimal",
                        str(out_root / f"{task}_r{repeat}_thinkoff_{policy}"),
                    ))
        return schedule
    if args.get("contrast18"):
        schedule = []
        for repeat, policies in enumerate(CONTRAST12_POLICY_ORDERS, start=1):
            for task in ("compat", "time", "dedup"):
                for policy in policies:
                    schedule.append((
                        task,
                        policy,
                        "contract",
                        "minimal",
                        str(out_root / f"{task}_r{repeat}_thinkoff_{policy}"),
                    ))
        return schedule
    if args.get("contrast36"):
        schedule = []
        for repeat, policies in enumerate(CONTRAST36_POLICY_ORDERS, start=1):
            for task in ("compat", "time", "dedup"):
                for policy in policies:
                    schedule.append((
                        task,
                        policy,
                        "contract",
                        "minimal",
                        str(out_root / f"{task}_r{repeat}_thinkoff_{policy}"),
                    ))
        return schedule
    return [(args["task"], args["policy"], args["spec_mode"], args["agents_mode"], args["out"])]


def inspect_resumable_outdir(outdir):
    """Return ('skip', summary) if finished, ('archive', None) if incomplete/error, or ('run', None) if absent."""
    path = Path(outdir)
    if not path.exists():
        return "run", None
    summary_path = path / "summary.json"
    if not summary_path.is_file():
        return "archive", None
    try:
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "archive", None
    if isinstance(summary, dict) and summary.get("status") in RESUMABLE_DONE_STATUSES:
        return "skip", summary
    return "archive", None


def archive_incomplete_outdir(outdir):
    """Move an incomplete or errored run directory aside to <outdir>.incomplete.<unix_ts>."""
    path = Path(outdir)
    ts = int(time.time())
    candidate = path.parent / f"{path.name}.incomplete.{ts}"
    counter = 1
    while candidate.exists():
        candidate = path.parent / f"{path.name}.incomplete.{ts}.{counter}"
        counter += 1
    path.rename(candidate)
    return candidate


def run_schedule(schedule, base_cfg, resume=False):
    results = []
    for task, policy, spec_mode, agents_mode, outdir in schedule:
        if resume:
            action, existing = inspect_resumable_outdir(outdir)
            if action == "skip":
                print(json.dumps(dict(
                    outdir=outdir,
                    skipped=True,
                    status=existing["status"],
                    evaluation_passed=existing.get("evaluation", {}).get("passed"),
                    counts=existing.get("counts"),
                )))
                results.append(existing)
                continue
            if action == "archive":
                archived = archive_incomplete_outdir(outdir)
                print(json.dumps(dict(outdir=outdir, archived_incomplete=str(archived))))
        run_cfg = dict(base_cfg)
        run_cfg["spec_mode"] = spec_mode
        run_cfg["agents_mode"] = agents_mode
        summary = run_one(task, policy, run_cfg, outdir)
        print(json.dumps(dict(
            outdir=outdir,
            status=summary["status"],
            spec_mode=summary["spec_mode"],
            agents_mode=summary["agents_mode"],
            evaluation_passed=summary["evaluation"]["passed"],
            counts=summary["counts"],
        )))
        results.append(summary)
        if summary["status"] == "interrupted":
            raise SystemExit(130)
    return results


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    cfg = default_config()
    parser.add_argument("--task", choices=TASKS, default="compat")
    parser.add_argument("--policy", choices=("requested", "verified"), default="requested")
    parser.add_argument("--spec-mode", choices=VALID_SPEC_MODES, default=cfg["spec_mode"])
    parser.add_argument("--agents-mode", choices=VALID_AGENTS_MODES, default=cfg["agents_mode"])
    parser.add_argument("--thinking-mode", choices=VALID_THINKING_MODES, default=cfg["thinking_mode"])
    parser.add_argument("--out", required=True, help="A new directory; existing runs are never overwritten")
    parser.add_argument("--resume", action="store_true",
                        help="Skip completed/budget runs and archive incomplete/errored folders before re-running")
    batch_group = parser.add_mutually_exclusive_group()
    batch_group.add_argument("--batch18", action="store_true",
                             help="Explicitly run 3 tasks x 2 policies x 3 repeats (contract + minimal)")
    batch_group.add_argument("--batch36", action="store_true",
                             help="Explicitly run 3 tasks x 4 cells (2x2 spec_mode x policy) x 3 repeats")
    batch_group.add_argument("--ablation6", action="store_true",
                             help="Explicitly run single-factor compat contract+verified minimal vs verbose x 3 repeats")
    batch_group.add_argument("--contrast12", action="store_true",
                             help="Explicitly run 2 tasks (compat, dedup) x 2 policies x 3 repeats with thinking_mode=off")
    batch_group.add_argument("--contrast18", action="store_true",
                             help="Explicitly run 3 tasks (compat, time, dedup) x 2 policies x 3 repeats with thinking_mode=off")
    batch_group.add_argument("--contrast36", action="store_true",
                             help="Explicitly run 3 tasks (compat, time, dedup) x 2 policies x 6 repeats with thinking_mode=off")
    for option in ("base_url", "model", "environment_id"):
        parser.add_argument("--" + option.replace("_", "-"), default=cfg[option])
    for option in ("max_calls", "max_tool_calls", "max_tokens"):
        parser.add_argument("--" + option.replace("_", "-"), type=int, default=cfg[option])
    for option in ("wall_seconds", "request_timeout", "test_timeout", "temperature"):
        parser.add_argument("--" + option.replace("_", "-"), type=float, default=cfg[option])
    return parser


def main(argv=None):
    parser = build_parser()
    cfg = default_config()
    args = vars(parser.parse_args(argv))
    cfg.update({key: value for key, value in args.items() if key in cfg})
    if args.get("contrast12") or args.get("contrast18") or args.get("contrast36"):
        cfg["thinking_mode"] = "off"
    schedule = build_schedule(args)
    return run_schedule(schedule, cfg, resume=args["resume"])


if __name__ == "__main__":
    main()
