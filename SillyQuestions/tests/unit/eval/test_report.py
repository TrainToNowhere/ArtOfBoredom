import json
from dataclasses import replace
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
    # D (notes file) writes notes after the originals and solves v1 only
    out += [replace(record(t, "D", 1, True), notes_changed=True, notes_bytes=12) for t in ("o1", "o2")]
    out += [replace(record("v1", "D", 1, True), notes_changed=False, notes_bytes=12)]
    out += [replace(record("v2", "D", 1, False), notes_changed=False, notes_bytes=12)]
    for arm in "ABC":
        out += [record("h1", arm, 1, None), record("n1", arm, 1, None)]
    out += [replace(record(t, "D", 1, None), notes_changed=False, notes_bytes=12) for t in ("h1", "n1")]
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
    assert report["diff_low"] == 0.0 and report["decision"] == "grey"  # the benefit rests on one of two variants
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
    assert "**Decision: grey**" in markdown and "B − A over the variants: +50.0%" in markdown
    assert markdown.count("95 % lower bound +0.0%") == 2
    assert "B.hint_follow_up_rate" in markdown and "stored 100.0%" in markdown


def test_report_says_go_when_every_variant_benefits(tmp_path: Path) -> None:
    recs = [record(t, arm, 1, arm == "B" or t[0] == "o") for t in ("o1", "o2", "v1", "v2") for arm in "ABD"]
    recs = [replace(r, notes_changed=r.arm == "D") for r in recs]
    write_report(recs, {}, tmp_path / "r.json", tasks=TASKS)
    report = json.loads((tmp_path / "r.json").read_text())
    assert (report["diff_low"], report["diff_b_d_low"], report["decision"]) == (1.0, 1.0, "go")


def test_report_with_infinite_cost_ratio_stays_valid_json(tmp_path: Path) -> None:
    recs = [
        record("v1", "A", 1, False), record("v1", "B", 1, True),  # A has no success: ratio undefined
        record("o1", "A", 1, False), record("o1", "B", 1, True),
        record("v1", "D", 1, False),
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
    recs = [record("revenue-app-q2", arm, 1, arm == "B") for arm in "ABD"]
    write_report(recs, {}, tmp_path / "r.json")
    assert json.loads((tmp_path / "r.json").read_text())["variants"]["B"]["solved"] == 1


def test_report_needs_both_arms(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="at least one run"):
        write_report([record("v1", "A", 1, True)], {}, tmp_path / "r.json", tasks=TASKS)


def test_report_has_the_notes_arm(tmp_path: Path) -> None:
    out = tmp_path / "report.json"
    write_report(records(), {}, out, tasks=TASKS)
    report = json.loads(out.read_text())
    assert report["diff_b_d"] == 0.5 and report["diff_d_a"] == 0.0 and report["notes_active"] is True
    assert report["se_b_d"] > 0 and report["se_d_a"] > 0
    assert report["cost_ratio_b_d"] == pytest.approx(0.75)  # B: 10 tokens per success; D: 40 / 3
    assert report["notes"] == {
        "1": {"changed_tasks": 2, "notes_bytes": 12, "active": True, "too_large": False, "extra_files": []}
    }
    assert report["variants"]["D"]["rate"] == 0.5 and report["originals"]["D"]["solved"] == 2
    assert report["cost_per_success"]["D"]["tokens"] == 40 / 3
    markdown = out.with_suffix(".md").read_text()
    assert "B − D" in report["rule"] and "B − D over the variants: +50.0%" in markdown
    assert "D − A over the variants: +0.0%" in markdown and "Cost ratio B/D" in markdown
    assert "run 1: notes changed in 2 attempts, 12 bytes, active" in markdown


def test_report_with_an_inactive_notes_run_is_grey(tmp_path: Path) -> None:
    out = tmp_path / "report.json"
    recs = [replace(r, notes_changed=False) if r.arm == "D" else r for r in records()]
    write_report(recs, {}, out, tasks=TASKS)
    report = json.loads(out.read_text())
    assert report["notes_active"] is False and report["decision"] == "grey"
    assert "12 bytes, inactive" in out.with_suffix(".md").read_text()


def test_report_names_an_oversized_notes_file_and_is_grey(tmp_path: Path) -> None:
    out = tmp_path / "report.json"
    detail = "run failed: notes file too large: 200000 bytes"
    recs = [replace(r, checker_detail=detail) if (r.arm, r.task_id) == ("D", "v2") else r for r in records()]
    write_report(recs, {}, out, tasks=TASKS)
    report = json.loads(out.read_text())
    assert report["notes"]["1"]["too_large"] is True and report["decision"] == "grey"
    assert "12 bytes, inactive, notes file too large" in out.with_suffix(".md").read_text()


def test_report_warns_about_extra_files_next_to_the_notes(tmp_path: Path) -> None:
    out = tmp_path / "report.json"
    recs = [replace(r, data_extra=[".claude"]) if (r.arm, r.task_id) == ("D", "o1") else r for r in records()]
    write_report(recs, {}, out, tasks=TASKS)
    assert json.loads(out.read_text())["notes"]["1"]["extra_files"] == [".claude"]
    assert "WARNING: run 1 of D left extra files next to the notes: .claude" in out.with_suffix(".md").read_text()


def test_report_needs_the_notes_arm(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="arm D"):
        write_report([r for r in records() if r.arm != "D"], {}, tmp_path / "r.json", tasks=TASKS)
