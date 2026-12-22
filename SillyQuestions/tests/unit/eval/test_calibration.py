import json
from dataclasses import replace
from pathlib import Path

import pytest

from silly_questions.eval.calibration import CalibrationRecord, run_calibration
from silly_questions.eval.metrics import calibration_verdict
from silly_questions.eval.tasks import load_tasks
from tests.unit.eval import fake_claude


def rec(task_id: str, with_knowledge: bool, success: bool, run: int) -> CalibrationRecord:
    return CalibrationRecord(
        task_id=task_id, with_knowledge=with_knowledge, run=run, success=success, input_tokens=0, output_tokens=0
    )


def test_calibration_verdict() -> None:
    plan = {
        "v1": ([False, False, True], [True, True, False]),  # needed and sufficient
        "v2": ([True, True, False], [True, True, True]),  # solvable without the fact
        "v3": ([False, False, False], [False, True, False]),  # the fact does not make it solvable
    }
    records = [
        rec(t, k == 1, ok, i) for t, arms in plan.items() for k, runs in enumerate(arms) for i, ok in enumerate(runs)
    ]
    assert calibration_verdict(records) == {"v1": "valid", "v2": "not-needed", "v3": "not-sufficient"}


def test_calibration_verdict_scales_with_the_run_count() -> None:
    def verdict(without: list[bool], with_fact: list[bool]) -> str:
        records = [rec("v", False, ok, i) for i, ok in enumerate(without)]
        records += [rec("v", True, ok, i) for i, ok in enumerate(with_fact)]
        return calibration_verdict(records)["v"]

    assert verdict([False] * 6 + [True] * 0, [True] * 4 + [False] * 2) == "valid"  # 0/6 and 4/6 = ⅔
    assert verdict([True] * 2 + [False] * 4, [True] * 6) == "valid"  # 2/6 = ⅓ is still fine
    assert verdict([True] * 3 + [False] * 3, [True] * 6) == "not-needed"  # 3/6 > ⅓
    assert verdict([False] * 6, [True] * 3 + [False] * 3) == "not-sufficient"  # 3/6 < ⅔
    assert verdict([False], [True]) == "valid"  # a single run each


def test_calibration_verdict_needs_both_sides() -> None:
    with pytest.raises(ValueError, match="with and without"):
        calibration_verdict([rec("v", True, True, 0)])


def test_run_calibration_runs_every_variant_with_and_without_the_fact(tmp_path: Path) -> None:
    tasks = load_tasks(Path("eval/tasks"))
    variants = [t for t in tasks if t.variant_of is not None and t.verifiability == "logic"]
    assert len(variants) == 8
    bin_dir = tmp_path / "bin"
    claude_bin = fake_claude.install(bin_dir, {"payload": fake_claude.payload(tokens=7)})
    records = run_calibration(tasks, runs=3, out_dir=tmp_path / "out", claude_bin=claude_bin, env={"HOME": "/h"})
    assert len(records) == 8 * 2 * 3  # 48 runs
    assert {(r.with_knowledge, r.run) for r in records} == {(k, n) for k in (False, True) for n in (1, 2, 3)}
    assert all(r.input_tokens == 7 and r.output_tokens == 5 and r.success is False for r in records)
    calls = fake_claude.calls(bin_dir)
    task = variants[0]
    prompts = [
        c["argv"][-1]
        for c in calls
        if c["cwd"].endswith(task.id + "-fact-1") or c["cwd"].endswith(task.id + "-plain-1")
    ]
    assert sorted(prompts) == sorted([task.prompt, f"Project fact: {task.knowledge}\n\n{task.prompt}"])
    agents = json.loads(calls[0]["argv"][calls[0]["argv"].index("--agents") + 1])
    assert set(agents) == {"reasoner"} and "hooks" not in agents["reasoner"]  # arm A: no memory
    assert calibration_verdict(records) == {t.id: "not-sufficient" for t in variants}  # nothing solved without a solver


def test_run_calibration_refuses_a_variant_without_knowledge(tmp_path: Path) -> None:
    variant = next(t for t in load_tasks(Path("eval/tasks")) if t.variant_of is not None and t.verifiability == "logic")
    with pytest.raises(ValueError, match="needs knowledge"):
        run_calibration(
            [replace(variant, knowledge=None)],
            runs=1,
            out_dir=tmp_path / "out",
            claude_bin="unused",
            env={"HOME": "/h"},
        )
