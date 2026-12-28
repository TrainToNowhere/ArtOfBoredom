"""The checkpoint report: JSON (machine-readable) plus a Markdown rendering next to it.

Top-level JSON keys: ``decision``, ``diff`` and ``se`` (B − A over the variant tasks), ``diff_low`` and
``diff_b_d_low`` (one-sided 95 % lower bounds of B − A and B − D, bootstrap over the variant tasks), ``cost_ratio``
(tokens per success B ÷ A, logic class; ``null`` if an arm has no success), ``cost_ratio_usd`` (the same in USD),
``harm_rate``, ``diff_b_d``/``se_b_d`` and ``diff_d_a``/``se_d_a`` (B − D and D − A over the variant tasks; D has one
notes file as its only memory), ``cost_ratio_b_d`` (tokens per success B ÷ D, logic class; ``null`` as above),
``notes`` (per D run: ``changed_tasks``, ``notes_bytes``, ``active``, ``too_large``, ``extra_files``),
``notes_active`` (every D run is active), ``success`` (per verifiability class and arm), ``originals`` and
``variants`` (logic success per arm), ``cost_per_success`` (tokens and USD per arm), ``funnel`` (rate of each step for
B and C), ``memory_metrics`` and the ``rule``.

Success counts (task, run) units. Only the logic class has a success rate; ``human`` and ``none`` tasks are counted
as runs and as failed runs (``errors``) and need a manual spot check (README).
"""

import json
import math
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from silly_questions.eval.funnel import FunnelRow, funnel_rates
from silly_questions.eval.metrics import (
    GO_COST_RATIO,
    GO_DIFF,
    GO_DIFF_NOTES,
    GO_HARM_RATE,
    arm_diff,
    cost_ratio,
    decide_checkpoint,
    diff_lower_bound,
    harm_rate,
    notes_activity,
    solved_units,
    tokens_per_success,
    variant_diff,
)
from silly_questions.eval.runner import FAILED_PREFIX, RunRecord
from silly_questions.eval.tasks import EvalTask, load_tasks
from silly_questions.launcher import REPO

TASKS_DIR = REPO / "eval" / "tasks"
_ARMS = ("A", "B", "C", "D")
RULE = (
    f"go iff B − A over the variants ≥ {GO_DIFF:.0%}, B − D ≥ {GO_DIFF_NOTES:.0%}, the 95 % lower bounds of both > 0, "
    f"cost ratio B/A ≤ {GO_COST_RATIO}, harm rate ≤ {GO_HARM_RATE:.0%} and every run of D was active; no-go iff "
    "B − A ≤ 0, or every run of D was active and B − D ≤ 0; else grey"
)


def write_report(
    records: Sequence[RunRecord],
    memory_metrics: Mapping[str, float],
    out_path: Path,
    *,
    tasks: Sequence[EvalTask] | None = None,
    funnel_rows: Sequence[FunnelRow] = (),
) -> None:
    """Write ``out_path`` (JSON) and ``out_path.with_suffix('.md')``. Needs records of the arms A, B and D.

    ``tasks`` default to the task set in ``eval/tasks``; they tell the verifiability class and which tasks are variants.
    """
    task_list = load_tasks(TASKS_DIR) if tasks is None else list(tasks)
    by_id = {t.id: t for t in task_list}
    unknown = {r.task_id for r in records} - by_id.keys()
    if unknown:
        raise ValueError(f"records of unknown tasks: {sorted(unknown)}")
    variant_ids = {t.id for t in task_list if t.variant_of is not None and t.verifiability == "logic"}
    original_ids = {t.id for t in task_list if t.variant_of is None and t.verifiability == "logic"}
    by_arm = {arm: [r for r in records if r.arm == arm] for arm in _ARMS}
    diff, se = variant_diff(records, variant_ids)
    if not by_arm["D"]:
        raise ValueError("records of arm D are missing")
    diff_b_d, se_b_d = arm_diff(records, variant_ids, "B", "D")
    diff_low = diff_lower_bound(records, variant_ids, "B", "A")
    diff_b_d_low = diff_lower_bound(records, variant_ids, "B", "D")
    diff_d_a, se_d_a = arm_diff(records, variant_ids, "D", "A")
    notes = notes_activity(records, original_ids)
    notes_active = all(run["active"] for run in notes.values())
    ratio = cost_ratio(by_arm["A"], by_arm["B"])
    harm = harm_rate(by_arm["A"], by_arm["B"])
    ratio_usd = _ratio(_usd_per_success(by_arm["B"]), _usd_per_success(by_arm["A"]))
    report: dict[str, Any] = {
        "decision": decide_checkpoint(
            diff=diff,
            diff_low=diff_low,
            cost_ratio=ratio,
            harm_rate=harm,
            diff_b_d=diff_b_d,
            diff_b_d_low=diff_b_d_low,
            notes_active=notes_active,
        ),
        "diff": diff,
        "se": se,
        "diff_low": diff_low,
        "cost_ratio": _finite(ratio),
        "cost_ratio_usd": ratio_usd,
        "harm_rate": harm,
        "diff_b_d": diff_b_d,
        "se_b_d": se_b_d,
        "diff_b_d_low": diff_b_d_low,
        "diff_d_a": diff_d_a,
        "se_d_a": se_d_a,
        "cost_ratio_b_d": _finite(cost_ratio(by_arm["D"], by_arm["B"])),
        "notes": {str(run): activity for run, activity in notes.items()},
        "notes_active": notes_active,
        "rule": RULE,
        "success": {
            cls: {arm: _class_stats(by_arm[arm], cls, by_id) for arm in _ARMS if by_arm[arm]}
            for cls in ("logic", "human", "none")
        },
        "originals": {arm: _success_stats(by_arm[arm], original_ids) for arm in _ARMS if by_arm[arm]},
        "variants": {arm: _success_stats(by_arm[arm], variant_ids) for arm in _ARMS if by_arm[arm]},
        "cost_per_success": {
            arm: {"tokens": tokens_per_success(by_arm[arm]), "usd": _usd_per_success(by_arm[arm])}
            for arm in _ARMS
            if by_arm[arm]
        },
        "funnel": funnel_rates(funnel_rows),
        "memory_metrics": dict(memory_metrics),
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    out_path.with_suffix(".md").write_text(_markdown(report), encoding="utf-8")


def _success_stats(records: Sequence[RunRecord], task_ids: set[str]) -> dict[str, float | int]:
    runs = [s for outcomes in solved_units(records, records[0].arm, task_ids).values() for s in outcomes]
    return {"units": len(runs), "solved": sum(runs), "rate": sum(runs) / len(runs) if runs else 0.0}


def _class_stats(records: Sequence[RunRecord], cls: str, by_id: Mapping[str, EvalTask]) -> dict[str, float | int]:
    task_ids = {t.id for t in by_id.values() if t.verifiability == cls}
    if cls == "logic":
        return _success_stats(records, task_ids)
    selected = [r for r in records if r.task_id in task_ids]
    return {
        "runs": len({(r.task_id, r.run) for r in selected}),
        "errors": sum(r.checker_detail.startswith(FAILED_PREFIX) for r in selected),
    }


def _usd_per_success(records: Sequence[RunRecord]) -> float | None:
    logic = [r for r in records if r.success is not None]
    costs = [r.cost_usd for r in logic if r.cost_usd is not None]
    solved = sum(sum(runs) for arm in {r.arm for r in logic} for runs in solved_units(logic, arm).values())
    return sum(costs) / solved if costs and solved else None


def _ratio(numerator: float | None, denominator: float | None) -> float | None:
    return numerator / denominator if numerator is not None and denominator else None


def _finite(value: float) -> float | None:
    return value if math.isfinite(value) else None


def _markdown(report: Mapping[str, Any]) -> str:
    def pct(value: float | None) -> str:
        return "n/a" if value is None else f"{value:.1%}"

    lines = [
        "# Evaluation report",
        "",
        f"**Decision: {report['decision']}**",
        "",
        f"- B − A over the variants: {report['diff']:+.1%} (standard error {report['se']:.1%}, "
        f"95 % lower bound {report['diff_low']:+.1%})",
        f"- Cost ratio B/A (tokens per success, logic): {report['cost_ratio']}",
        f"- Cost ratio B/A (USD per success, logic): {report['cost_ratio_usd']}",
        f"- Harm rate: {pct(report['harm_rate'])}",
        f"- B − D over the variants: {report['diff_b_d']:+.1%} (standard error {report['se_b_d']:.1%}, "
        f"95 % lower bound {report['diff_b_d_low']:+.1%})",
        f"- D − A over the variants: {report['diff_d_a']:+.1%} (standard error {report['se_d_a']:.1%})",
        f"- Cost ratio B/D (tokens per success, logic): {report['cost_ratio_b_d']}",
        *(
            f"- Notes of D, run {run}: notes changed in {n['changed_tasks']} attempts, {n['notes_bytes']} bytes, "
            f"{'active' if n['active'] else 'inactive'}{', notes file too large' if n['too_large'] else ''}"
            for run, n in report["notes"].items()
        ),
        *(
            f"- WARNING: run {run} of D left extra files next to the notes: {', '.join(n['extra_files'])}"
            for run, n in report["notes"].items()
            if n["extra_files"]
        ),
        f"- Rule: {report['rule']}",
        "",
        "## Success per class and arm",
        "",
        "| Class | Arm | Units/runs | Solved | Rate | Failed runs |",
        "|---|---|---|---|---|---|",
    ]
    for cls, arms in report["success"].items():
        for arm, stats in arms.items():
            if cls == "logic":
                lines.append(f"| {cls} | {arm} | {stats['units']} | {stats['solved']} | {pct(stats['rate'])} | |")
            else:
                lines.append(f"| {cls} | {arm} | {stats['runs']} | | | {stats['errors']} |")
    for title, key in (("Originals (logic)", "originals"), ("Variants (logic)", "variants")):
        lines += ["", f"## {title}", ""]
        lines += [f"- {arm}: {s['solved']}/{s['units']} ({pct(s['rate'])})" for arm, s in report[key].items()]
    lines += ["", "## Cost per success", ""]
    lines += [f"- {arm}: {c['tokens']} tokens, {c['usd']} USD" for arm, c in report["cost_per_success"].items()]
    lines += ["", "## Funnel (share of pairs × runs)", ""]
    for arm, steps in report["funnel"].items():
        lines.append(f"- {arm}: " + ", ".join(f"{step} {pct(rate)}" for step, rate in steps.items()))
    lines += ["", "## Memory metrics", ""]
    lines += [f"- {key}: {pct(value)}" for key, value in sorted(report["memory_metrics"].items())]
    return "\n".join(lines) + "\n"
