import math

import pytest

from silly_questions.eval.metrics import (
    cost_ratio,
    decide_checkpoint,
    diff_with_se,
    harm_rate,
    solved_units,
    tokens_per_success,
    variant_diff,
)
from tests.unit.eval.rundirs import record


def test_decide_checkpoint_boundaries() -> None:
    assert decide_checkpoint(diff=0.20, cost_ratio=1.5, harm_rate=0.05) == "go"
    assert decide_checkpoint(diff=0.25, cost_ratio=1.6, harm_rate=0.0) == "grey"
    assert decide_checkpoint(diff=0.25, cost_ratio=1.0, harm_rate=0.06) == "grey"
    assert decide_checkpoint(diff=0.10, cost_ratio=1.0, harm_rate=0.0) == "grey"
    assert decide_checkpoint(diff=0.0, cost_ratio=1.0, harm_rate=0.0) == "no-go"
    assert decide_checkpoint(diff=-0.1, cost_ratio=0.5, harm_rate=0.0) == "no-go"
    assert decide_checkpoint(diff=0.3, cost_ratio=math.inf, harm_rate=0.0) == "grey"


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
