"""Metrics and the go/no-go decision of the checkpoint.

A (task, arm, run) counts as solved when any of its attempts succeeded; tokens sum over all attempts. The logic class
is every record with ``success is not None`` (other tasks are never machine-checked). Tokens are input plus output
tokens of ``RunRecord``.
"""

import math
from collections import defaultdict
from collections.abc import Collection, Sequence
from typing import Literal

from silly_questions.eval.calibration import CalibrationRecord
from silly_questions.eval.runner import RunRecord, total_tokens

Decision = Literal["go", "no-go", "grey"]
Verdict = Literal["valid", "not-needed", "not-sufficient"]

GO_DIFF = 0.20
GO_COST_RATIO = 1.5
GO_HARM_RATE = 0.05


def diff_with_se(successes_b: int, n_b: int, successes_a: int, n_a: int) -> tuple[float, float]:
    """Difference of two success rates (B − A) and its standard error (unpooled)."""
    if n_b <= 0 or n_a <= 0:
        raise ValueError("both arms need at least one run")
    p_b, p_a = successes_b / n_b, successes_a / n_a
    return p_b - p_a, math.sqrt(p_b * (1 - p_b) / n_b + p_a * (1 - p_a) / n_a)


def solved_units(
    records: Sequence[RunRecord], arm: str, task_ids: Collection[str] | None = None
) -> dict[str, list[bool]]:
    """Per logic task of ``arm`` the outcome of each run (solved = any attempt succeeded)."""
    outcome: dict[tuple[str, int], bool] = {}
    for r in records:
        if r.arm == arm and r.success is not None and (task_ids is None or r.task_id in task_ids):
            outcome[(r.task_id, r.run)] = outcome.get((r.task_id, r.run), False) or r.success
    per_task: dict[str, list[bool]] = defaultdict(list)
    for (task_id, _), solved in sorted(outcome.items()):
        per_task[task_id].append(solved)
    return dict(per_task)


def variant_diff(records: Sequence[RunRecord], variant_ids: Collection[str]) -> tuple[float, float]:
    """B − A and its standard error over the (variant, run) units of the given variant tasks."""
    counts = {}
    for arm in ("A", "B"):
        units = [s for runs in solved_units(records, arm, variant_ids).values() for s in runs]
        counts[arm] = (sum(units), len(units))
    return diff_with_se(counts["B"][0], counts["B"][1], counts["A"][0], counts["A"][1])


def harm_rate(a: Sequence[RunRecord], b: Sequence[RunRecord]) -> float:
    """Share of logic tasks that A solved in the majority of its runs but B did not (in the majority of its runs)."""
    per_a, per_b = _per_task(a), _per_task(b)
    tasks = per_a.keys() & per_b.keys()
    if not tasks:
        return 0.0
    harmed = sum(1 for t in tasks if _majority(per_a[t]) and not _majority(per_b[t]))
    return harmed / len(tasks)


def cost_ratio(a: Sequence[RunRecord], b: Sequence[RunRecord]) -> float:
    """Tokens per success of B divided by that of A (logic class); ``inf`` if either arm has no success."""
    cost_a, cost_b = tokens_per_success(a), tokens_per_success(b)
    if cost_a is None or cost_b is None:
        return math.inf
    return cost_b / cost_a


def decide_checkpoint(*, diff: float, cost_ratio: float, harm_rate: float) -> Decision:
    """go iff diff ≥ 0.20, cost ratio ≤ 1.5 and harm rate ≤ 0.05; no-go iff diff ≤ 0; else grey."""
    if diff <= 0:
        return "no-go"
    if diff >= GO_DIFF and cost_ratio <= GO_COST_RATIO and harm_rate <= GO_HARM_RATE:
        return "go"
    return "grey"


def calibration_verdict(records: Sequence[CalibrationRecord]) -> dict[str, Verdict]:
    """Verdict per variant. ``valid``: at most ⅓ of the runs without the fact and at least ⅔ with it succeed.

    Otherwise ``not-needed`` if too many runs succeed without the fact, else ``not-sufficient``.
    """
    counts: dict[str, dict[bool, list[bool]]] = defaultdict(lambda: {False: [], True: []})
    for r in records:
        counts[r.task_id][r.with_knowledge].append(r.success)
    verdicts: dict[str, Verdict] = {}
    for task_id, sides in counts.items():
        without, with_fact = sides[False], sides[True]
        if not without or not with_fact:
            raise ValueError(f"{task_id}: calibration needs runs with and without the fact")
        if sum(without) * 3 > len(without):
            verdicts[task_id] = "not-needed"
        elif sum(with_fact) * 3 < 2 * len(with_fact):
            verdicts[task_id] = "not-sufficient"
        else:
            verdicts[task_id] = "valid"
    return verdicts


def tokens_per_success(records: Sequence[RunRecord]) -> float | None:
    """Tokens of all logic attempts divided by the solved (task, run) units; ``None`` without a success."""
    logic = [r for r in records if r.success is not None]
    solved = sum(sum(runs) for arm in {r.arm for r in logic} for runs in solved_units(logic, arm).values())
    if solved == 0:
        return None
    return sum(total_tokens(r) for r in logic) / solved


def _per_task(records: Sequence[RunRecord]) -> dict[str, list[bool]]:
    arms = {r.arm for r in records}
    return {t: runs for arm in arms for t, runs in solved_units(records, arm).items()}


def _majority(runs: Sequence[bool]) -> bool:
    return sum(runs) * 2 > len(runs)
