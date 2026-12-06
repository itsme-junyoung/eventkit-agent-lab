"""Build 4-lens diagnostic metrics, tables, JSON, and SVG charts from actual run_kind='llm' summaries."""
import argparse
import csv
import html
import json
import math
from pathlib import Path
import statistics

TASK_ORDER = ("compat", "time", "dedup")
SPEC_ORDER = ("contract", "vibe")
AGENTS_ORDER = ("minimal", "verbose")
POLICY_ORDER = ("requested", "verified")


def _order_index(value, order):
    return (order.index(value), value) if value in order else (len(order), str(value))


def _is_num(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _tokens(records, keys, expected_calls):
    if not records or expected_calls <= 0 or len(records) != expected_calls:
        return None
    values = []
    for record in records:
        if not isinstance(record, dict):
            return None
        val = next((record[k] for k in keys if _is_num(record.get(k))), None)
        if val is None:
            return None
        values.append(val)
    return sum(values)


def _nested_tokens(records, paths, expected_calls):
    if not records or expected_calls <= 0 or len(records) != expected_calls:
        return None
    total = 0
    for record in records:
        if not isinstance(record, dict):
            return None
        turn_value = 0
        for parent_key, child_key in paths:
            parent = record.get(parent_key)
            if isinstance(parent, dict) and _is_num(parent.get(child_key)):
                turn_value = parent[child_key]
                break
        total += turn_value
    return total


def _extract_trajectory_metrics(events):
    last_pass_hash = None
    stale_after_pass = False
    stale_edit_rejections = 0
    has_passed_public = False
    post_pass_writes = 0
    seen_reads = set()
    repeated_reads = 0
    pending_write_path = None
    skill_loaded = False
    tool_arg_errors = 0

    for event in events:
        kind = event.get("event")
        if kind == "tool_argument_error":
            tool_arg_errors += 1
            continue
        if kind == "tool_start":
            if event.get("name") == "write_file":
                arguments = event.get("arguments")
                pending_write_path = arguments.get("path") if isinstance(arguments, dict) else None
            continue
        if kind == "tool_result":
            name = event.get("name")
            res = event.get("result")
            if not isinstance(res, dict):
                res = {}
            has_error = "error" in res
            if has_error:
                tool_arg_errors += 1
            if name == "load_skill" and not has_error:
                skill_loaded = True
            elif name == "read_file" and not has_error:
                path = res.get("path")
                if path is not None:
                    if path in seen_reads:
                        repeated_reads += 1
                    else:
                        seen_reads.add(path)
            elif name == "run_tests":
                if res.get("passed") is True:
                    last_pass_hash = res.get("source_hash_after")
                    stale_after_pass = False
                    has_passed_public = True
            elif name == "write_file":
                after = res.get("source_hash_after")
                before = res.get("source_hash_before")
                if not has_error:
                    if last_pass_hash is not None and after is not None and after != last_pass_hash:
                        stale_after_pass = True
                    changed = before != after
                    if has_passed_public and changed:
                        post_pass_writes += 1
                    if changed:
                        if pending_write_path is not None:
                            seen_reads.discard(pending_write_path)
                        else:
                            seen_reads = {p for p in seen_reads if not str(p).startswith("eventkit/")}
                pending_write_path = None
            continue
        if kind == "finish":
            if event.get("accepted") is False and stale_after_pass:
                stale_edit_rejections += 1

    return dict(
        stale_edit_rejections=stale_edit_rejections,
        repeated_reads=repeated_reads,
        skill_loaded=skill_loaded,
        tool_arg_errors=tool_arg_errors,
        post_pass_writes=post_pass_writes,
    )


def collect_runs(root):
    root = Path(root)
    rows = []
    for path in sorted(root.rglob("summary.json")):
        rel_parts = path.relative_to(root).parts
        if any(".incomplete." in part for part in rel_parts):
            continue
        summary = json.loads(path.read_text(encoding="utf-8"))
        if summary.get("run_kind") != "llm":
            continue
        config = summary.get("config") or {}
        spec_mode = summary.get("spec_mode") or config.get("spec_mode") or "contract"
        agents_mode = summary.get("agents_mode") or config.get("agents_mode") or "minimal"
        evaluation = summary["evaluation"]
        events_path = path.with_name("events.jsonl")
        events = [
            json.loads(line)
            for line in events_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ] if events_path.exists() else []
        counts = summary["counts"]
        usage_records = summary.get("provider_usage_records", [])
        final_passed = None if evaluation.get("error") else bool(evaluation["passed"])
        final_public_passed = evaluation.get("public", {}).get("passed")
        heldout_passed = evaluation.get("heldout", {}).get("passed")
        oracle_illusion = bool(final_public_passed is True and heldout_passed is False)
        traj = _extract_trajectory_metrics(events)

        rows.append(dict(
            run_id=str(path.parent.relative_to(root)),
            task=summary["task"],
            spec_mode=spec_mode,
            agents_mode=agents_mode,
            policy=summary["policy"],
            status=summary["status"],
            final_passed=final_passed,
            evaluation_error=evaluation.get("error", ""),
            final_public_passed=final_public_passed,
            heldout_passed=heldout_passed,
            oracle_illusion=oracle_illusion,
            agent_seconds=round(summary["agent_elapsed_seconds"], 3),
            total_seconds=round(summary["total_elapsed_seconds"], 3),
            model_calls=counts["model_calls"],
            tool_calls=counts["tool_calls"],
            public_test_runs=counts["public_test_runs"],
            automatic_test_runs=counts["automatic_test_runs"],
            finish_rejections=sum(1 for e in events if e.get("event") == "finish" and not e.get("accepted")),
            stale_edit_rejections=traj["stale_edit_rejections"],
            model_seconds=round(sum(
                e.get("duration_seconds", 0) for e in events
                if e.get("event") in ("model_response", "model_error")
            ), 3),
            public_test_seconds=round(sum(
                e.get("duration_seconds", 0) for e in events
                if e.get("event") == "tool_result" and e.get("name") == "run_tests"
            ), 3),
            prompt_tokens=_tokens(usage_records, ("prompt_tokens", "input_tokens"), counts["model_calls"]),
            completion_tokens=_tokens(usage_records, ("completion_tokens", "output_tokens"), counts["model_calls"]),
            cached_tokens=_nested_tokens(
                usage_records,
                (("prompt_tokens_details", "cached_tokens"), ("input_tokens_details", "cached_tokens")),
                counts["model_calls"],
            ),
            reasoning_tokens=_nested_tokens(
                usage_records,
                (("completion_tokens_details", "reasoning_tokens"), ("output_tokens_details", "reasoning_tokens")),
                counts["model_calls"],
            ),
            repeated_reads=traj["repeated_reads"],
            skill_loaded=traj["skill_loaded"],
            tool_arg_errors=traj["tool_arg_errors"],
            post_pass_writes=traj["post_pass_writes"],
        ))
    return rows


def _consistency_tier(c, n):
    if n == 0:
        return "미평가 0/0"
    if c == n:
        return f"전승 {c}/{n}"
    if c == 0:
        return f"전패 0/{n}"
    if n == 3:
        return "불안정 1~2/3"
    return f"불안정 {c}/{n}"


def _sum_or_none(group, key):
    values = [row[key] for row in group]
    if not values or any(v is None for v in values):
        return None
    return sum(values)


def _aggregate_group(group, header_fields):
    n = sum(r["final_passed"] is not None for r in group)
    c = sum(r["final_passed"] is True for r in group)
    completed = sum(r["status"] == "completed" for r in group)
    public_pass_count = sum(r["final_public_passed"] is True for r in group)
    oracle_illusion_count = sum(r["oracle_illusion"] is True for r in group)

    pass_at_1 = round(c / n, 6) if n >= 1 else None
    pass_at_3 = round(1.0 - math.comb(n - c, 3) / math.comb(n, 3), 6) if n >= 3 else None
    pass_pow_2 = round(math.comb(c, 2) / math.comb(n, 2), 6) if n >= 2 else None
    pass_pow_3 = round(math.comb(c, 3) / math.comb(n, 3), 6) if n >= 3 else None
    pass_pow_3_plugin = round((c / n) ** 3, 6) if n >= 1 else None

    oracle_rate_eval = round(oracle_illusion_count / n, 6) if n >= 1 else None
    oracle_rate_pub = round(oracle_illusion_count / public_pass_count, 6) if public_pass_count >= 1 else None

    entry = dict(header_fields)
    entry.update(
        total_runs=len(group),
        n=n,
        c=c,
        completed_count=completed,
        pass_at_1=pass_at_1,
        pass_at_3=pass_at_3,
        pass_pow_2=pass_pow_2,
        pass_pow_3=pass_pow_3,
        pass_pow_3_plugin=pass_pow_3_plugin,
        consistency_tier=_consistency_tier(c, n),
        public_pass_count=public_pass_count,
        oracle_illusion_count=oracle_illusion_count,
        oracle_illusion_rate_evaluated=oracle_rate_eval,
        oracle_illusion_rate_given_public_pass=oracle_rate_pub,
        automatic_test_runs=sum(r["automatic_test_runs"] for r in group),
        finish_rejections=sum(r["finish_rejections"] for r in group),
        stale_edit_rejections=sum(r["stale_edit_rejections"] for r in group),
        model_calls=sum(r["model_calls"] for r in group),
        tool_calls=sum(r["tool_calls"] for r in group),
        public_test_runs=sum(r["public_test_runs"] for r in group),
        median_agent_seconds=round(statistics.median(r["agent_seconds"] for r in group), 3),
        mean_agent_seconds=round(statistics.mean(r["agent_seconds"] for r in group), 3),
        agent_seconds=round(sum(r["agent_seconds"] for r in group), 3),
        model_seconds=round(sum(r["model_seconds"] for r in group), 3),
        public_test_seconds=round(sum(r["public_test_seconds"] for r in group), 3),
        prompt_tokens=_sum_or_none(group, "prompt_tokens"),
        completion_tokens=_sum_or_none(group, "completion_tokens"),
        cached_tokens=_sum_or_none(group, "cached_tokens"),
        reasoning_tokens=_sum_or_none(group, "reasoning_tokens"),
        repeated_reads=sum(r["repeated_reads"] for r in group),
        skill_loaded_count=sum(1 for r in group if r["skill_loaded"]),
        tool_arg_errors=sum(r["tool_arg_errors"] for r in group),
        post_pass_writes=sum(r["post_pass_writes"] for r in group),
    )
    return entry


def build_metrics_summary(rows):
    task_keys = sorted(
        {(r["task"], r["spec_mode"], r["agents_mode"], r["policy"]) for r in rows},
        key=lambda k: (
            _order_index(k[0], TASK_ORDER),
            _order_index(k[1], SPEC_ORDER),
            _order_index(k[2], AGENTS_ORDER),
            _order_index(k[3], POLICY_ORDER),
        ),
    )
    by_task_condition = []
    for task, spec_mode, agents_mode, policy in task_keys:
        group = [
            r for r in rows
            if (r["task"], r["spec_mode"], r["agents_mode"], r["policy"]) == (task, spec_mode, agents_mode, policy)
        ]
        by_task_condition.append(_aggregate_group(
            group,
            dict(task=task, spec_mode=spec_mode, agents_mode=agents_mode, policy=policy),
        ))

    cond_keys = sorted(
        {(r["spec_mode"], r["agents_mode"], r["policy"]) for r in rows},
        key=lambda k: (
            _order_index(k[0], SPEC_ORDER),
            _order_index(k[1], AGENTS_ORDER),
            _order_index(k[2], POLICY_ORDER),
        ),
    )
    by_condition_pooled = []
    for spec_mode, agents_mode, policy in cond_keys:
        group = [
            r for r in rows
            if (r["spec_mode"], r["agents_mode"], r["policy"]) == (spec_mode, agents_mode, policy)
        ]
        by_condition_pooled.append(_aggregate_group(
            group,
            dict(spec_mode=spec_mode, agents_mode=agents_mode, policy=policy),
        ))

    return {
        "schema_version": "1.0",
        "total_runs": len(rows),
        "by_task_condition": by_task_condition,
        "by_condition_pooled": by_condition_pooled,
        "runs": rows,
    }


def _fmt_ratio(value):
    return "N/A" if value is None else f"{value:.3f}"


def markdown_report(metrics):
    rows = metrics["runs"]
    lines = [
        "# 실제 모델 실행 집계",
        "",
        "최종 평가는 깨끗한 산출물에 실행한 공개 검사와 은닉(heldout) 검사를 함께 사용한다. "
        "아래 시간은 외부 평가 전까지의 에이전트 실행 시간이다. "
        "최종 평가 통과의 분모는 평가기가 판정한 실행 수(n)이며, 평가 오류도 실행별 표에 남긴다.",
        "",
        "## 조건별 합산 결과",
        "",
        "| 명세 | 지침 | 정책 | 통과(c/n) | pass@1 | pass^2 | pass^3 | 오라클 착시 | 자동 검사 | 완료 반려 | 오래된 편집 반려 | 시간 중앙값(초) | 총 시간(초) |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for g in metrics["by_condition_pooled"]:
        lines.append(
            f"| {g['spec_mode']} | {g['agents_mode']} | {g['policy']} | "
            f"{g['c']}/{g['n']} | {_fmt_ratio(g['pass_at_1'])} | {_fmt_ratio(g['pass_pow_2'])} | "
            f"{_fmt_ratio(g['pass_pow_3'])} | {g['oracle_illusion_count']}/{g['public_pass_count']} | "
            f"{g['automatic_test_runs']} | {g['finish_rejections']} | {g['stale_edit_rejections']} | "
            f"{g['median_agent_seconds']:.2f} | {g['agent_seconds']:.2f} |"
        )
    lines += [
        "",
        "## 과제와 조건별 결과",
        "",
        "| 과제 | 명세 | 지침 | 정책 | 통과(c/n) | 일관성 등급 | pass@3 | pass^2 | pass^3 | 오라클 착시 | 반복 읽기 | 스킬 로드 | 시간 중앙값(초) |",
        "|---|---|---|---|---:|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for g in metrics["by_task_condition"]:
        lines.append(
            f"| {g['task']} | {g['spec_mode']} | {g['agents_mode']} | {g['policy']} | "
            f"{g['c']}/{g['n']} | {g['consistency_tier']} | {_fmt_ratio(g['pass_at_3'])} | "
            f"{_fmt_ratio(g['pass_pow_2'])} | {_fmt_ratio(g['pass_pow_3'])} | "
            f"{g['oracle_illusion_count']} | {g['repeated_reads']} | {g['skill_loaded_count']}/{g['total_runs']} | "
            f"{g['median_agent_seconds']:.2f} |"
        )
    lines += [
        "",
        "## 실행별 결과",
        "",
        "| 실행 | 명세 | 지침 | 정책 | 종료 상태 | 최종 평가 | 오라클 착시 | 시간(초) | 모델 호출 | 도구 호출 | 자동 검사 | 완료 반려 |",
        "|---|---|---|---|---|---|---|---:|---:|---:|---:|---:|",
    ]
    for row in rows:
        verdict = "평가 오류" if row["final_passed"] is None else ("PASS" if row["final_passed"] else "FAIL")
        illusion = "YES" if row["oracle_illusion"] else "NO"
        lines.append(
            f"| {row['run_id']} | {row['spec_mode']} | {row['agents_mode']} | {row['policy']} | "
            f"{row['status']} | {verdict} | {illusion} | {row['agent_seconds']:.2f} | "
            f"{row['model_calls']} | {row['tool_calls']} | {row['automatic_test_runs']} | {row['finish_rejections']} |"
        )
    lines += [
        "",
        "## 실행 분포",
        "",
        "![과제별 실행 시간과 최종 평가](run_distribution.svg)",
        "",
        "각 점은 실행 하나다. 색은 최종 평가, 모양은 완료 상태를 나타낸다. "
        "원본 summary.json과 events.jsonl의 실행 ID로 돌아가 경로를 읽는다.",
        "",
    ]
    return "\n".join(lines)


def _condition_label(cond, all_conds):
    spec_mode, agents_mode, policy = cond
    specs = {c[0] for c in all_conds}
    agents = {c[1] for c in all_conds}
    policies = {c[2] for c in all_conds}
    parts = []
    if len(specs) > 1 or spec_mode != "contract":
        parts.append(spec_mode)
    if len(agents) > 1 or agents_mode != "minimal":
        parts.append(agents_mode)
    if len(policies) > 1 or not parts:
        parts.append(policy)
    return " | ".join(parts)


def svg_chart(rows):
    tasks = sorted({r["task"] for r in rows}, key=lambda t: _order_index(t, TASK_ORDER))
    conditions = sorted(
        {(r["spec_mode"], r["agents_mode"], r["policy"]) for r in rows},
        key=lambda k: (
            _order_index(k[0], SPEC_ORDER),
            _order_index(k[1], AGENTS_ORDER),
            _order_index(k[2], POLICY_ORDER),
        ),
    )
    n_cols = max(1, len(conditions))
    width = max(720, 140 + n_cols * 175)
    plot_left = 90
    plot_right = width - 40
    col_step = (plot_right - plot_left) / n_cols
    height = 95 + len(tasks) * 215
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#fbfcfe"/>',
        '<g font-family="sans-serif" font-size="13" fill="#1f2937">',
        '<text x="35" y="28" font-size="18">Agent run time by task and experimental condition</text>',
        '<text x="35" y="52">Green: PASS | Orange: FAIL | Gray: evaluation error | Circle: completed | Square: other</text>',
    ]
    for index, task in enumerate(tasks):
        top = 95 + index * 215
        bottom = top + 140
        group = [r for r in rows if r["task"] == task]
        maximum = max(1, max(r["agent_seconds"] for r in group)) * 1.1
        parts.append(f'<text x="35" y="{top - 14}" font-size="16">{html.escape(task)}</text>')
        for fraction in (0, 0.5, 1):
            y = bottom - fraction * 140
            parts.append(f'<path d="M{plot_left} {y} H{plot_right}" stroke="#dbe2ea"/>')
            parts.append(f'<text x="35" y="{y + 4:.1f}">{maximum * fraction:.1f}s</text>')
        for col_idx, cond in enumerate(conditions):
            x = plot_left + (col_idx + 0.5) * col_step
            label = html.escape(_condition_label(cond, conditions))
            parts.append(f'<text x="{x:.1f}" y="{bottom + 24}" text-anchor="middle">{label}</text>')
            trials = [
                r for r in group
                if (r["spec_mode"], r["agents_mode"], r["policy"]) == cond
            ]
            for n, row in enumerate(trials):
                px = x + (n - (len(trials) - 1) / 2) * 18
                py = bottom - row["agent_seconds"] / maximum * 140
                color = "#64748b" if row["final_passed"] is None else ("#167d6a" if row["final_passed"] else "#bd581d")
                title = html.escape(f"{row['run_id']}: {row['status']}, {row['agent_seconds']}s")
                if row["status"] == "completed":
                    parts.append(f'<circle cx="{px:.2f}" cy="{py:.2f}" r="6" fill="{color}"><title>{title}</title></circle>')
                else:
                    parts.append(f'<rect x="{px - 6:.2f}" y="{py - 6:.2f}" width="12" height="12" fill="{color}"><title>{title}</title></rect>')
    return "\n".join(parts + ["</g></svg>"])


def write_analysis(root, outdir):
    rows = collect_runs(root)
    if not rows:
        raise ValueError("run_kind='llm'인 실제 모델 실행 summary.json이 필요합니다.")
    metrics = build_metrics_summary(rows)
    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    (outdir / "metrics_summary.json").write_text(
        json.dumps(metrics, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    with (outdir / "runs.csv").open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    (outdir / "results.md").write_text(markdown_report(metrics), encoding="utf-8")
    (outdir / "run_distribution.svg").write_text(svg_chart(rows), encoding="utf-8")
    return metrics


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", help="Directory containing actual model run folders")
    parser.add_argument("--out", required=True)
    arguments = parser.parse_args()
    metrics = write_analysis(arguments.root, arguments.out)
    print(f"{metrics['total_runs']}개 실제 실행을 집계했습니다: {arguments.out}")
