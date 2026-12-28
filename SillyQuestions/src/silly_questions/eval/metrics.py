"""Metrics and the go/no-go decision of the checkpoint.

A (task, arm, run) counts as solved when any of its attempts succeeded; tokens sum over all attempts. The logic class
is every record with ``success is not None`` (other tasks are never machine-checked). Tokens are input plus output
tokens of ``RunRecord``.
"""

import math
from collections import defaultdict
from collections.abc import Collection, Mapping, Sequence
from fractions import Fraction
from itertools import accumulate
from typing import Literal

from silly_questions.eval.calibration import CalibrationRecord
from silly_questions.eval.runner import NOTES_TOO_LARGE, RunRecord, total_tokens

Decision = Literal["go", "no-go", "grey"]
Verdict = Literal["valid", "not-needed", "not-sufficient"]

GO_DIFF = 0.20
GO_COST_RATIO = 1.5
GO_HARM_RATE = 0.05
GO_DIFF_NOTES = 0.10
BOUND_ERROR = Fraction(1, 20)  # one-sided error of the lower bounds: 95 % confidence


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


def arm_diff(records: Sequence[RunRecord], task_ids: Collection[str], arm: str, other: str) -> tuple[float, float]:
    """``arm`` − ``other`` and its standard error over the (task, run) units of the given tasks."""
    counts = []
    for name in (arm, other):
        units = [s for runs in solved_units(records, name, task_ids).values() for s in runs]
        counts.append((sum(units), len(units)))
    return diff_with_se(*counts[0], *counts[1])


def variant_diff(records: Sequence[RunRecord], variant_ids: Collection[str]) -> tuple[float, float]:
    """B − A and its standard error over the (variant, run) units of the given variant tasks."""
    return arm_diff(records, variant_ids, "B", "A")


def diff_lower_bound(records: Sequence[RunRecord], task_ids: Collection[str], arm: str, other: str) -> float:
    """One-sided 95 % lower bound of ``arm`` − ``other``: a paired bootstrap over the tasks that both arms ran.

    Whole tasks are resampled, since the runs of one task are not independent. The distribution of the resampled mean
    is computed exactly instead of drawn at random, so the same records always give the same decision.
    """
    rates, other_rates = (
        {task: Fraction(sum(runs), len(runs)) for task, runs in solved_units(records, name, task_ids).items()}
        for name in (arm, other)
    )
    diffs = [rates[task] - other_rates[task] for task in sorted(rates.keys() & other_rates.keys())]
    if not diffs:
        raise ValueError("both arms need at least one common task")
    return float(_lower_quantile(_resampled_sums(diffs), BOUND_ERROR) / len(diffs))


def _resampled_sums(values: Sequence[Fraction]) -> dict[Fraction, Fraction]:
    """Probability of each sum of ``len(values)`` draws with replacement from ``values``."""
    sums = {Fraction(0): Fraction(1)}
    for _ in values:
        drawn: dict[Fraction, Fraction] = defaultdict(Fraction)
        for total, probability in sums.items():
            for value in values:
                drawn[total + value] += probability / len(values)
        sums = drawn
    return sums


def _lower_quantile(distribution: Mapping[Fraction, Fraction], share: Fraction) -> Fraction:
    """The smallest value whose cumulative probability reaches ``share``."""
    cumulative = accumulate(probability for _, probability in sorted(distribution.items()))
    return next(value for value, reached in zip(sorted(distribution), cumulative, strict=True) if reached >= share)


def notes_activity(
    records: Sequence[RunRecord], original_ids: Collection[str]
) -> dict[int, dict[str, int | bool | list[str]]]:
    """What arm D did with its notes file, per run.

    ``changed_tasks`` counts the attempts that changed the file, ``notes_bytes`` is its size after the run's last
    attempt, ``too_large`` says whether an attempt was not started because of the size of the file, and the run is
    ``active`` if it is not ``too_large`` and the file changed after at least one original task (only then could its
    variant profit from the notes). Either way an inactive run is no fair comparison. ``extra_files`` are all names
    found next to the notes file after any attempt of the run.
    """
    runs: dict[int, list[RunRecord]] = defaultdict(list)
    for r in records:
        if r.arm == "D":
            runs[r.run].append(r)
    activity: dict[int, dict[str, int | bool | list[str]]] = {}
    for run, attempts in sorted(runs.items()):
        too_large = any(r.checker_detail.startswith(NOTES_TOO_LARGE) for r in attempts)
        changed = any(bool(r.notes_changed) and r.task_id in original_ids for r in attempts)
        activity[run] = {
            "changed_tasks": sum(bool(r.notes_changed) for r in attempts),
            "notes_bytes": attempts[-1].notes_bytes or 0,
            "active": changed and not too_large,
            "too_large": too_large,
            "extra_files": sorted({name for r in attempts for name in r.data_extra or ()}),
        }
    return activity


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


def decide_checkpoint(
    *,
    diff: float,
    diff_low: float,
    cost_ratio: float,
    harm_rate: float,
    diff_b_d: float,
    diff_b_d_low: float,
    notes_active: bool,
) -> Decision:
    """The checkpoint rule; ``diff`` is B − A and ``diff_b_d`` is B − D (D: one notes file as the only memory).

    no-go iff diff ≤ 0, or ``notes_active`` and diff_b_d ≤ 0; go iff diff ≥ 0.20, cost ratio ≤ 1.5, harm rate ≤ 0.05,
    ``notes_active``, diff_b_d ≥ 0.10 and both lower bounds (``diff_low``, ``diff_b_d_low``; see
    ``diff_lower_bound``) > 0; else grey. The bounds keep a benefit that rests on one or two tasks from passing.
    ``notes_active`` says that every run of D was active (as defined by ``notes_activity``). An inactive D is no
    fair comparison, so B − D then gives neither go nor no-go.
    """
    if diff <= 0 or (notes_active and diff_b_d <= 0):
        return "no-go"
    cheap_and_safe = cost_ratio <= GO_COST_RATIO and harm_rate <= GO_HARM_RATE
    large_enough = diff >= GO_DIFF and diff_b_d >= GO_DIFF_NOTES
    reliable = diff_low > 0 and diff_b_d_low > 0
    if large_enough and reliable and cheap_and_safe and notes_active:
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
