import json
from pathlib import Path

import pytest

from silly_questions.eval.funnel import FunnelRow
from silly_questions.eval.report import write_report
from silly_questions.eval.runner import RunRecord
from tests.unit.eval.rundirs import record, task

TASKS = [
    task("o1"),
    task("o2"),
    task("v1", variant_of="o1"),
    task("v2", variant_of="o2"),
    task("h1", verifiability="human"),
    task("n1", verifiability="none"),
]


def records() -> list[RunRecord]:
    out: list[RunRecord] = []
    # originals: A and B both solve (must not influence B − A over the variants)
    for arm in "ABC":
        out += [record("o1", arm, 1, True), record("o2", arm, 1, True)]
    # variants: A solves v2 only; B solves both
    out += [record("v1", "A", 1, False), record("v2", "A", 1, True)]
    out += [record("v1", "B", 1, True), record("v2", "B", 1, True)]
    out += [record("v1", "C", 1, False), record("v2", "C", 1, False)]
    for arm in "ABC":
        out += [record("h1", arm, 1, None), record("n1", arm, 1, None)]
    failed = record("h1", "B", 2, None)
    out.append(RunRecord(**{**failed.__dict__, "checker_detail": "run failed: timeout after 5 s"}))
    return out


def test_report_json_keys_and_b_minus_a_over_variants_only(tmp_path: Path) -> None:
    out = tmp_path / "r" / "report.json"
    funnel_rows = [FunnelRow("o1", "v1", "B", 1, True, True, True, True, True)]
    write_report(records(), {"B.hint_follow_up_rate": 0.5}, out, tasks=TASKS, funnel_rows=funnel_rows)
    report = json.loads(out.read_text())
    assert {"diff", "se", "cost_ratio", "harm_rate", "decision"} <= report.keys()
    assert report["diff"] == 0.5  # B 2/2 − A 1/2 over v1 and v2; the originals (1.0 vs 1.0) are not mixed in
    assert 0 < report["se"] < 1
    assert report["decision"] == "go"  # diff 0.5, equal cost, no harm
    assert report["cost_ratio"] == pytest.approx(0.75)  # B: 40 tokens / 4 successes = 10; A: 40 / 3
    assert report["harm_rate"] == 0.0
    assert report["originals"]["A"] == {"units": 2, "solved": 2, "rate": 1.0}
    assert report["variants"]["A"]["rate"] == 0.5 and report["variants"]["C"]["rate"] == 0.0
    assert report["success"]["logic"]["B"]["units"] == 4
    assert report["success"]["human"]["B"] == {"runs": 2, "errors": 1}  # one human run failed
    assert report["success"]["none"]["A"] == {"runs": 1, "errors": 0}
    assert report["cost_per_success"]["A"] == {"tokens": 4 * 10 / 3, "usd": 4 * 0.01 / 3}
    assert report["cost_ratio_usd"] == pytest.approx(report["cost_ratio"])
    assert report["funnel"]["B"]["stored"] == 1.0
    assert report["memory_metrics"] == {"B.hint_follow_up_rate": 0.5}
    markdown = out.with_suffix(".md").read_text()
    assert "**Decision: go**" in markdown and "B − A over the variants: +50.0%" in markdown
    assert "B.hint_follow_up_rate" in markdown and "stored 100.0%" in markdown


def test_report_with_infinite_cost_ratio_stays_valid_json(tmp_path: Path) -> None:
    recs = [
        record("v1", "A", 1, False), record("v1", "B", 1, True),  # A has no success: ratio undefined
        record("o1", "A", 1, False), record("o1", "B", 1, True),
    ]  # fmt: skip
    out = tmp_path / "report.json"
    write_report(recs, {}, out, tasks=TASKS)
    report = json.loads(out.read_text())  # no `Infinity`
    assert report["cost_ratio"] is None and report["cost_ratio_usd"] is None
    assert report["decision"] == "grey"  # diff 1.0 but the cost ratio is not known to be ≤ 1.5
    assert "funnel" in report and report["funnel"] == {}
    assert "**Decision: grey**" in out.with_suffix(".md").read_text()


def test_report_defaults_to_the_task_set_and_rejects_unknown_tasks(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="unknown tasks"):
        write_report([record("nope", "A", 1, True)], {}, tmp_path / "r.json")
    write_report(
        [record("revenue-app-q2", "A", 1, False), record("revenue-app-q2", "B", 1, True)], {}, tmp_path / "r.json"
    )
    assert json.loads((tmp_path / "r.json").read_text())["variants"]["B"]["solved"] == 1


def test_report_needs_both_arms(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="at least one run"):
        write_report([record("v1", "A", 1, True)], {}, tmp_path / "r.json", tasks=TASKS)
