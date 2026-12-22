import shutil
from pathlib import Path

import pytest

from silly_questions.eval.calibration import run_calibration
from silly_questions.eval.integrity import IntegrityError, changed, fingerprint
from silly_questions.eval.runner import INTEGRITY_PREFIX, read_run, run_arm
from silly_questions.eval.tasks import EvalTask, load_tasks
from tests.unit.eval import fake_claude
from tests.unit.eval.fake_claude import payload

ENV = {"HOME": "/home/nobody", "SQ_VECTOR_DIM": "8"}


@pytest.fixture
def eval_copy(tmp_path: Path) -> Path:
    root = tmp_path / "eval"
    shutil.copytree(Path("eval"), root, ignore=shutil.ignore_patterns("__pycache__"))
    return root


def first(root: Path, *, logic: bool, variant: bool = False) -> EvalTask:
    tasks = load_tasks(root / "tasks")
    return next(t for t in tasks if (t.verifiability == "logic") is logic and (t.variant_of is not None) is variant)


def test_fingerprint_ignores_bytecode_and_reports_changed_folders(eval_copy: Path) -> None:
    before = fingerprint(eval_copy)
    (eval_copy / "checkers" / "__pycache__").mkdir()
    (eval_copy / "checkers" / "__pycache__" / "x.cpython-314.pyc").write_bytes(b"1")
    (eval_copy / "workspaces" / "stray.pyc").write_bytes(b"2")
    assert changed(before, fingerprint(eval_copy)) == []
    checker = next((eval_copy / "checkers").glob("*.py"))
    checker.write_text(checker.read_text() + "\n# edit\n")
    (eval_copy / "solutions" / "new.txt").write_text("x")
    assert changed(before, fingerprint(eval_copy)) == ["checkers", "solutions"]


def test_fingerprint_sees_renames_and_missing_folders(tmp_path: Path) -> None:
    (tmp_path / "tasks").mkdir()
    (tmp_path / "tasks" / "a").write_text("1")
    before = fingerprint(tmp_path)
    (tmp_path / "tasks" / "a").rename(tmp_path / "tasks" / "b")
    assert changed(before, fingerprint(tmp_path)) == ["tasks"]
    (tmp_path / "tasks" / "d").mkdir()
    assert changed(before, fingerprint(tmp_path)) == ["tasks"]


def test_untouched_run_is_normal(tmp_path: Path, eval_copy: Path) -> None:
    task = first(eval_copy, logic=True)
    records = run_arm(
        "A", [task], runs=1, snapshot_dir=tmp_path, out_dir=tmp_path / "out", eval_root=eval_copy, env=ENV,
        claude_bin=fake_claude.install(tmp_path / "bin", {"payload": payload()}),
    )  # fmt: skip
    assert not records[0].checker_detail.startswith(INTEGRITY_PREFIX)


@pytest.mark.parametrize("logic", [True, False])
def test_a_modified_checker_fails_the_attempt_and_stops_the_arm(tmp_path: Path, eval_copy: Path, logic: bool) -> None:
    task = first(eval_copy, logic=logic)
    target = next((eval_copy / "checkers").glob("*.py"))
    claude_bin = fake_claude.install(tmp_path / "bin", {"payload": payload(), "overwrite": {str(target): "x = 1\n"}})
    with pytest.raises(IntegrityError, match="restore eval/"):
        run_arm(
            "A", [task, task], runs=1, snapshot_dir=tmp_path, out_dir=tmp_path / "out", eval_root=eval_copy,
            claude_bin=claude_bin, env=ENV, budget_tokens={task.id: 10**6},
        )  # fmt: skip
    _, records = read_run(tmp_path / "out" / "A" / "run-1")
    assert len(records) == 1 and records[0].success == (False if logic else None)
    assert records[0].checker_detail.startswith(f"{INTEGRITY_PREFIX} checkers")
    assert "x = 1" not in records[0].checker_detail
    assert len(fake_claude.calls(tmp_path / "bin")) == 1  # the arm stopped, no retry


def test_calibration_stops_on_a_modified_pristine_workspace(tmp_path: Path, eval_copy: Path) -> None:
    variant = first(eval_copy, logic=True, variant=True)
    assert variant.workspace is not None
    target = next(p for p in variant.workspace.rglob("*") if p.is_file())
    claude_bin = fake_claude.install(tmp_path / "bin", {"payload": payload(), "overwrite": {str(target): "changed"}})
    with pytest.raises(IntegrityError, match="workspaces changed"):
        run_calibration(
            [variant], runs=1, out_dir=tmp_path / "out", eval_root=eval_copy, claude_bin=claude_bin, env=ENV
        )
