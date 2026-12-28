import math
from dataclasses import replace

import pytest

from silly_questions.eval.metrics import (
    arm_diff,
    cost_ratio,
    decide_checkpoint,
    diff_lower_bound,
    diff_with_se,
    harm_rate,
    notes_activity,
    solved_units,
    tokens_per_success,
    variant_diff,
)
from silly_questions.eval.runner import RunRecord
from tests.unit.eval.rundirs import record


def test_decide_checkpoint_boundaries() -> None:
    notes = {
        "diff_low": 0.1,
        "diff_b_d": 0.2,
        "diff_b_d_low": 0.1,
        "notes_active": True,
    }  # the notes arm does not interfere
    assert decide_checkpoint(diff=0.20, cost_ratio=1.5, harm_rate=0.05, **notes) == "go"
    assert decide_checkpoint(diff=0.25, cost_ratio=1.6, harm_rate=0.0, **notes) == "grey"
    assert decide_checkpoint(diff=0.25, cost_ratio=1.0, harm_rate=0.06, **notes) == "grey"
    assert decide_checkpoint(diff=0.10, cost_ratio=1.0, harm_rate=0.0, **notes) == "grey"
    assert decide_checkpoint(diff=0.0, cost_ratio=1.0, harm_rate=0.0, **notes) == "no-go"
    assert decide_checkpoint(diff=-0.1, cost_ratio=0.5, harm_rate=0.0, **notes) == "no-go"
    assert decide_checkpoint(diff=0.3, cost_ratio=math.inf, harm_rate=0.0, **notes) == "grey"


def test_decide_checkpoint_with_the_notes_arm() -> None:
    bounds = {"diff_low": 0.1, "diff_b_d_low": 0.1}
    ok = {"diff": 0.25, "cost_ratio": 1.0, "harm_rate": 0.0, **bounds}
    assert decide_checkpoint(**ok, diff_b_d=0.10, notes_active=True) == "go"
    assert decide_checkpoint(**ok, diff_b_d=0.05, notes_active=True) == "grey"
    assert decide_checkpoint(**ok, diff_b_d=0.0, notes_active=True) == "no-go"  # the notes file is as good
    assert decide_checkpoint(**ok, diff_b_d=0.5, notes_active=False) == "grey"  # D wrote nothing: no fair comparison
    assert decide_checkpoint(**ok, diff_b_d=-0.2, notes_active=False) == "grey"
    assert decide_checkpoint(**{**ok, "diff": 0.0}, diff_b_d=0.5, notes_active=True) == "no-go"


@pytest.mark.parametrize("bound", ["diff_low", "diff_b_d_low"])
def test_a_go_needs_both_lower_bounds_above_zero(bound: str) -> None:
    values = {"diff": 0.3, "diff_low": 0.01, "diff_b_d": 0.3, "diff_b_d_low": 0.01}
    rest = {"cost_ratio": 1.0, "harm_rate": 0.0, "notes_active": True}
    assert decide_checkpoint(**values, **rest) == "go"
    assert decide_checkpoint(**{**values, bound: 0.0}, **rest) == "grey"


def paired(outcomes_b: list[list[bool]], outcomes_a: list[list[bool]]) -> list[RunRecord]:
    return [
        record(f"v{task}", arm, run, solved)
        for arm, tasks in (("B", outcomes_b), ("A", outcomes_a))
        for task, runs in enumerate(tasks)
        for run, solved in enumerate(runs, start=1)
    ]


@pytest.mark.parametrize(
    ("better_tasks", "bound"),
    # 8 tasks; all resamples miss k better tasks with probability (1 - k/8)^8: 34 %, 10 %, 2.3 %
    [(0, 0.0), (1, 0.0), (2, 0.0), (3, 0.125), (8, 1.0)],
)
def test_lower_bound_needs_a_benefit_on_at_least_three_of_eight_tasks(better_tasks: int, bound: float) -> None:
    recs = paired([[i < better_tasks] * 3 for i in range(8)], [[False] * 3] * 8)
    assert diff_lower_bound(recs, {f"v{i}" for i in range(8)}, "B", "A") == bound


def test_lower_bound_pairs_the_tasks_and_ignores_tasks_of_one_arm() -> None:
    recs = [*paired([[True, False], [True, True]], [[False, False], [True, False]]), record("only_b", "B", 1, False)]
    assert diff_lower_bound(recs, {"v0", "v1", "only_b"}, "B", "A") == 0.5  # each task gains one of two runs
    assert diff_lower_bound(recs, {"v0", "v1"}, "A", "B") == -0.5
    with pytest.raises(ValueError, match="common task"):
        diff_lower_bound(recs, {"only_b"}, "B", "A")


def test_arm_diff_compares_the_two_given_arms() -> None:
    recs = [record("v1", "B", 1, True), record("v1", "D", 1, False), record("v1", "B", 2, True),
            record("v1", "D", 2, True)]  # fmt: skip
    assert arm_diff(recs, {"v1"}, "B", "D")[0] == 0.5


def test_a_run_is_active_only_if_its_notes_changed_after_an_original() -> None:
    d = [replace(record("o1", "D", 1, True), notes_changed=True, notes_bytes=12),
         replace(record("v1", "D", 1, False), notes_changed=False, notes_bytes=12),
         replace(record("o1", "D", 2, True), notes_changed=False, notes_bytes=0),
         replace(record("v1", "D", 2, True), notes_changed=True, notes_bytes=30),
         record("o1", "B", 3, True)]  # fmt: skip
    assert notes_activity(d, {"o1"}) == {
        1: {"changed_tasks": 1, "notes_bytes": 12, "active": True, "too_large": False, "extra_files": []},
        2: {
            "changed_tasks": 1,
            "notes_bytes": 30,
            "active": False,
            "too_large": False,
            "extra_files": [],
        },  # changed only after a variant
    }


def test_a_run_with_an_oversized_notes_file_is_not_active() -> None:
    refused = replace(record("v1", "D", 1, False), notes_changed=False, notes_bytes=200_000,
                      checker_detail="run failed: notes file too large: 200000 bytes")  # fmt: skip
    recs = [replace(record("o1", "D", 1, True), notes_changed=True, notes_bytes=200_000), refused]
    [run] = notes_activity(recs, {"o1"}).values()
    assert (run["too_large"], run["active"]) == (True, False)


def test_notes_activity_unites_the_extra_files_of_a_run() -> None:
    recs = [replace(record("o1", "D", 1, True), data_extra=["b", ".claude"]),
            replace(record("v1", "D", 1, True), data_extra=[".claude", "a"])]  # fmt: skip
    assert notes_activity(recs, {"o1"})[1]["extra_files"] == [".claude", "a", "b"]


def test_diff_with_standard_error() -> None:
    d, se = diff_with_se(successes_b=36, n_b=48, successes_a=24, n_a=48)
    assert round(d, 3) == 0.25 and 0.09 < se < 0.10


def test_diff_needs_runs_in_both_arms() -> None:
    with pytest.raises(ValueError, match="at least one run"):
        diff_with_se(0, 0, 1, 2)
    with pytest.raises(ValueError, match="at least one run"):
        diff_with_se(1, 2, 0, 0)


def test_a_task_run_is_solved_when_any_attempt_succeeded() -> None:
    records = [
        record("t1", "A", 1, False),
        record("t1", "A", 1, True, attempt=2),
        record("t1", "A", 2, False),
        record("h1", "A", 1, None),  # not machine-checked: no unit
        record("t1", "B", 1, True),
    ]
    assert solved_units(records, "A") == {"t1": [True, False]}
    assert solved_units(records, "A", {"other"}) == {}


def test_variant_diff_counts_only_the_given_variants() -> None:
    records = [
        record("o1", "A", 1, False), record("o1", "B", 1, True),  # an original: ignored
        record("v1", "A", 1, False), record("v1", "B", 1, True),
        record("v2", "A", 1, True), record("v2", "B", 1, True),
    ]  # fmt: skip
    diff, _ = variant_diff(records, {"v1", "v2"})
    assert diff == 0.5
    assert variant_diff(records, {"v2"})[0] == 0.0


def test_harm_rate_counts_tasks_a_solves_mostly_but_b_does_not() -> None:
    a = [record("t1", "A", r, True) for r in (1, 2, 3)] + [record("t2", "A", r, r == 1) for r in (1, 2, 3)]
    b = [record("t1", "B", r, r == 1) for r in (1, 2, 3)] + [record("t2", "B", r, False) for r in (1, 2, 3)]
    # t1: A majority, B 1/3 → harm; t2: A 1/3 → not a majority, no harm
    assert harm_rate(a, b) == 0.5
    assert harm_rate([], b) == 0.0
    assert harm_rate([record("x", "A", 1, True)], [record("y", "B", 1, True)]) == 0.0  # no common task


def test_cost_ratio_is_tokens_per_success_of_b_over_a_on_logic_tasks() -> None:
    a = [
        record("t1", "A", 1, True, tokens=100),
        record("t1", "A", 2, False, tokens=100),
        record("h", "A", 1, None, tokens=999),
    ]
    b = [record("t1", "B", 1, True, tokens=300), record("t1", "B", 2, True, tokens=300)]
    assert tokens_per_success(a) == 200.0  # 200 tokens, one success; the unchecked task does not count
    assert tokens_per_success(b) == 300.0
    assert cost_ratio(a, b) == 1.5


def test_cost_ratio_is_infinite_without_successes() -> None:
    assert tokens_per_success([record("t1", "A", 1, False)]) is None
    assert cost_ratio([record("t1", "A", 1, False)], [record("t1", "B", 1, True)]) == math.inf
    assert cost_ratio([record("t1", "A", 1, True)], [record("t1", "B", 1, False)]) == math.inf
