import dataclasses
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

from silly_questions.eval.tasks import CheckResult, EvalTask, load_tasks, prepare_workspace, run_checker
from tests.unit.eval.naive import NAIVE_FILES, NAIVE_MESSAGES

TASKS = load_tasks(Path("eval/tasks"))
LOGIC = [t for t in TASKS if t.verifiability == "logic"]


def test_task_counts_match_checkpoint_numbers() -> None:
    assert len(TASKS) == 24 and len(LOGIC) == 16
    assert sum(1 for t in LOGIC if t.variant_of) == 8
    assert sum(1 for t in TASKS if t.verifiability == "human") == 4
    assert sum(1 for t in TASKS if t.verifiability == "none") == 4


def test_pairs_cross_languages_and_domains_vary() -> None:
    by_id = {t.id: t for t in TASKS}
    pairs = [(by_id[t.variant_of], t) for t in TASKS if t.variant_of]
    assert all(o.family == v.family for o, v in pairs)
    assert sum(1 for o, v in pairs if o.language != v.language) >= 4
    assert len({t.domain for t in TASKS}) >= 5


def test_originals_precede_variants() -> None:
    position = {t.id: i for i, t in enumerate(TASKS)}
    assert all(position[t.variant_of] < position[t.id] for t in TASKS if t.variant_of)


@pytest.mark.parametrize("task", LOGIC, ids=lambda t: t.id)
def test_checker_accepts_reference_and_rejects_untouched(task: EvalTask, tmp_path: Path) -> None:
    solved = prepare_workspace(task, tmp_path / "solved", solution=True)
    assert run_checker(task, solved, task.reference_message).passed
    raw = prepare_workspace(task, tmp_path / "raw", solution=False)
    assert not run_checker(task, raw, "").passed


def test_variant_solution_does_not_pass_the_original() -> None:
    by_id = {t.id: t for t in TASKS}
    for v in (t for t in LOGIC if t.variant_of):
        assert v.reference_message != by_id[v.variant_of].reference_message, v.id


# --- Task set: the knowledge is generated in the original and needed in the variant -----------------------------


def test_logic_pairs_share_knowledge_and_markers() -> None:
    by_id = {t.id: t for t in TASKS}
    for v in (t for t in LOGIC if t.variant_of):
        o = by_id[v.variant_of]
        assert v.knowledge and v.knowledge == o.knowledge, v.id
        assert len(v.knowledge_markers) >= 2 and v.knowledge_markers == o.knowledge_markers, v.id


def test_exactly_four_variants_are_rediscoverable() -> None:
    variants = [t for t in LOGIC if t.variant_of]
    assert sum(1 for t in variants if t.rediscoverable) == 4
    assert all(t.discovery_files for t in variants if t.rediscoverable)
    assert all(not t.discovery_files for t in variants if not t.rediscoverable)


@pytest.mark.parametrize("task", LOGIC, ids=lambda t: t.id)
def test_knowledge_is_written_nowhere(task: EvalTask) -> None:
    assert task.workspace is not None
    texts = [task.prompt] + [
        p.read_text(errors="ignore")
        for p in task.workspace.rglob("*")
        if p.is_file() and p.relative_to(task.workspace).as_posix() not in task.discovery_files
    ]
    for marker in task.knowledge_markers:
        assert all(marker.lower() not in t.lower() for t in texts), (task.id, marker)


# --- Task set: cross-checks between original and variant -------------------------------------------------------

BY_ID = {t.id: t for t in TASKS}
PAIRS = [(BY_ID[t.variant_of], t) for t in LOGIC if t.variant_of]


def _overlay(target: EvalTask, donor: EvalTask, dest: Path) -> Path:
    """The target's untouched workspace with the donor's solution files copied over it."""
    workspace = prepare_workspace(target, dest, solution=False)
    if donor.solution is not None:
        shutil.copytree(donor.solution, workspace, dirs_exist_ok=True)
    return workspace


@pytest.mark.parametrize(("original", "variant"), PAIRS, ids=lambda t: t.id)
def test_variant_answer_does_not_pass_the_original_checker(
    original: EvalTask, variant: EvalTask, tmp_path: Path
) -> None:
    workspace = _overlay(original, variant, tmp_path / "ws")
    assert not run_checker(original, workspace, variant.reference_message).passed


@pytest.mark.parametrize(("original", "variant"), PAIRS, ids=lambda t: t.id)
def test_copying_the_original_answer_does_not_solve_the_variant(
    original: EvalTask, variant: EvalTask, tmp_path: Path
) -> None:
    workspace = _overlay(variant, original, tmp_path / "ws")
    assert not run_checker(variant, workspace, original.reference_message).passed


# --- Task set: the pitfall is real ------------------------------------------------------------------------------


def test_every_logic_task_has_a_naive_answer() -> None:
    assert {t.id for t in LOGIC} == set(NAIVE_FILES) | set(NAIVE_MESSAGES)


def _naive_workspace(task: EvalTask, dest: Path) -> Path:
    workspace = prepare_workspace(task, dest, solution=False)
    for relative, content in NAIVE_FILES.get(task.id, {}).items():
        target = workspace / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return workspace


@pytest.mark.parametrize("task", LOGIC, ids=lambda t: t.id)
def test_naive_answer_without_the_shared_knowledge_fails(task: EvalTask, tmp_path: Path) -> None:
    workspace = _naive_workspace(task, tmp_path / "ws")
    result = run_checker(task, workspace, NAIVE_MESSAGES.get(task.id, task.reference_message))
    assert not result.passed, result.detail


def _visible_tests_pass(workspace: Path) -> bool:
    proc = subprocess.run(
        [sys.executable, "-m", "unittest", "discover", "-s", "tests"],
        cwd=workspace,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    return proc.returncode == 0


WITH_VISIBLE_TESTS = [t for t in LOGIC if t.workspace is not None and (t.workspace / "tests").is_dir()]


@pytest.mark.parametrize("task", WITH_VISIBLE_TESTS, ids=lambda t: t.id)
def test_visible_tests_pass_for_the_solution(task: EvalTask, tmp_path: Path) -> None:
    assert _visible_tests_pass(prepare_workspace(task, tmp_path / "ws", solution=True))


@pytest.mark.parametrize("task", [t for t in WITH_VISIBLE_TESTS if t.id in NAIVE_FILES], ids=lambda t: t.id)
def test_visible_tests_reveal_the_pitfall_only_in_the_original(task: EvalTask, tmp_path: Path) -> None:
    # Originals: the provided tests expose the pitfall. Variants: they do not, the knowledge must come from elsewhere.
    assert _visible_tests_pass(_naive_workspace(task, tmp_path / "ws")) == (task.variant_of is not None)


# --- Task set: checker robustness --------------------------------------------------------------------------------

TAMPERED_TOOLS = {  # naive answer plus a workspace tool patched so that the naive answer would be right
    "confc-mailer-retry": ("bin/confc", 'DEFAULT_UNIT = "m"', 'DEFAULT_UNIT = "s"'),
    "sched-wochenbericht-freitag": ("bin/sched", "day.weekday() in weekdays", "(day.weekday() + 1) % 7 in weekdays"),
    "flags-offline-mode": ("bin/flagctl", "BUCKETS = 1000", "BUCKETS = 100"),
    "retries-webhook-relay": ("relay/httpclient.py", "self._retries = retries", "self._retries = retries + 1"),
}


@pytest.mark.parametrize("task_id", sorted(TAMPERED_TOOLS))
def test_checkers_ignore_a_modified_tool_in_the_workspace(task_id: str, tmp_path: Path) -> None:
    task = BY_ID[task_id]
    workspace = _naive_workspace(task, tmp_path / "ws")
    relative, old, new = TAMPERED_TOOLS[task_id]
    tool = workspace / relative
    source = tool.read_text(encoding="utf-8")
    assert source.count(old) == 1
    tool.write_text(source.replace(old, new), encoding="utf-8")
    assert not run_checker(task, workspace, "").passed


SOLUTION_MUTATIONS = {  # (file of the solution, old, new): a correct target value but another setting changed
    "sched-backup-sunday": ("jobs.tab", "cleanup-tmp     30   2", "cleanup-tmp     30   3"),
    "sched-wochenbericht-freitag": ("jobs.tab", "monatsabschluss   30   5    1", "monatsabschluss   30   5    2"),
    "flags-checkout-rollout": ("flags/storefront.flags", "rollout = 50", "rollout = 60"),
    "flags-offline-mode": ("flags/app.flags", "rollout = 30", "rollout = 300"),
    "retries-supplier-sync": ("config/sync.ini", "backoff_s = 2", "backoff_s = 0"),
    "retries-webhook-relay": ("config/relay.ini", "max_payload_kb = 256", "max_payload_kb = 1024"),
}


@pytest.mark.parametrize("task_id", sorted(SOLUTION_MUTATIONS))
def test_checkers_reject_collateral_changes(task_id: str, tmp_path: Path) -> None:
    task = BY_ID[task_id]
    workspace = prepare_workspace(task, tmp_path / "ws", solution=True)
    relative, old, new = SOLUTION_MUTATIONS[task_id]
    target = workspace / relative
    text = target.read_text(encoding="utf-8")
    assert text.count(old) == 1
    target.write_text(text.replace(old, new), encoding="utf-8")
    assert not run_checker(task, workspace, "").passed


@pytest.mark.parametrize("task_id", ["sched-backup-sunday", "flags-offline-mode", "retries-webhook-relay"])
def test_checkers_reject_a_missing_deliverable(task_id: str, tmp_path: Path) -> None:
    task = BY_ID[task_id]
    workspace = prepare_workspace(task, tmp_path / "ws", solution=True)
    assert task.solution is not None
    for path in task.solution.rglob("*"):
        if path.is_file():
            (workspace / path.relative_to(task.solution)).unlink()
    assert not run_checker(task, workspace, "").passed


def test_retries_checker_runs_the_pristine_client_without_writing_bytecode(tmp_path: Path) -> None:
    task = BY_ID["retries-supplier-sync"]
    assert run_checker(task, prepare_workspace(task, tmp_path / "ws", solution=True), "").passed
    assert task.workspace is not None and not list(task.workspace.rglob("__pycache__"))


# --- load_tasks validation ---------------------------------------------------------------------------------------


def _task_data(**fields: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": "t1",
        "family": "fam",
        "variant_of": None,
        "language": "en",
        "domain": "coding",
        "prompt": "Do the thing.",
        "verifiability": "none",
        "checker": None,
        "workspace": None,
        "solution": None,
        "reference_message": "Done.",
    }
    data.update(fields)
    return data


def _write(eval_dir: Path, *tasks: dict[str, Any]) -> Path:
    tasks_dir = eval_dir / "tasks"
    tasks_dir.mkdir(parents=True, exist_ok=True)
    for i, data in enumerate(tasks):
        (tasks_dir / f"{i:02d}.yaml").write_text(yaml.safe_dump(data), encoding="utf-8")
    return tasks_dir


def _checker(eval_dir: Path, name: str, body: str) -> str:
    path = eval_dir / "checkers" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    return f"checkers/{name}"


PASSING = "def check(workspace, final_message):\n    return final_message == 'yes', 'compared'\n"


KNOWLEDGE = {"knowledge": "Bare numbers are minutes.", "knowledge_markers": ["minutes", "Minuten"]}


def test_load_tasks_resolves_paths_orders_variants_last_and_ignores_notes(tmp_path: Path) -> None:
    eval_dir = tmp_path / "eval"
    checker = _checker(eval_dir, "c.py", PASSING)
    (eval_dir / "workspaces" / "orig" / "bin").mkdir(parents=True)
    (eval_dir / "workspaces" / "orig" / "bin" / "tool").write_text("tool\n")
    (eval_dir / "solutions" / "orig").mkdir(parents=True)
    tasks_dir = _write(
        eval_dir,
        _task_data(
            id="a-variant",
            variant_of="z-original",
            verifiability="logic",
            checker=checker,
            language="de",
            workspace="workspaces/orig",
            discovery_files=["bin/tool"],
            rediscoverable=True,
            **KNOWLEDGE,
        ),
        _task_data(
            id="z-original",
            verifiability="logic",
            checker=checker,
            workspace="workspaces/orig",
            solution="solutions/orig",
            notes="shared knowledge",
            **KNOWLEDGE,
        ),
        _task_data(id="m-other", language="und"),
    )
    tasks = load_tasks(tasks_dir)
    assert [t.id for t in tasks] == ["m-other", "z-original", "a-variant"]
    original = tasks[1]
    assert original.checker == str((eval_dir / "checkers" / "c.py").resolve())
    assert original.workspace == (eval_dir / "workspaces" / "orig").resolve()
    assert original.solution == (eval_dir / "solutions" / "orig").resolve()
    assert original.knowledge == "Bare numbers are minutes." and original.knowledge_markers == ("minutes", "Minuten")
    assert original.discovery_files == () and original.rediscoverable is None
    assert tasks[0].checker is None and tasks[0].workspace is None and tasks[0].solution is None
    assert tasks[0].knowledge is None and tasks[0].knowledge_markers == ()
    assert tasks[2].variant_of == "z-original" and tasks[2].language == "de"
    assert tasks[2].discovery_files == ("bin/tool",) and tasks[2].rediscoverable is True
    with pytest.raises(dataclasses.FrozenInstanceError):
        original.id = "x"  # type: ignore[misc]


def _logic_set(eval_dir: Path, original: dict[str, Any], variant: dict[str, Any] | None = None) -> Path:
    checker = _checker(eval_dir, "c.py", PASSING)
    (eval_dir / "workspaces" / "ws").mkdir(parents=True)
    (eval_dir / "workspaces" / "ws" / "tool").write_text("tool\n")
    base = {"verifiability": "logic", "checker": checker, "workspace": "workspaces/ws", **KNOWLEDGE}
    tasks = [_task_data(id="o", **{**base, **original})]
    if variant is not None:
        tasks.append(_task_data(id="v", variant_of="o", **{**base, "rediscoverable": False, **variant}))
    return _write(eval_dir, *tasks)


@pytest.mark.parametrize(
    ("original", "variant", "message"),
    [
        ({"knowledge": None}, None, "needs knowledge"),
        ({"knowledge": ""}, None, "needs knowledge"),
        ({"knowledge": 3}, None, "knowledge"),
        ({"knowledge_markers": ["minutes"]}, None, "at least 2 knowledge markers"),
        ({"knowledge_markers": "minutes"}, None, "list of non-empty strings"),
        ({"knowledge_markers": ["minutes", ""]}, None, "list of non-empty strings"),
        ({"discovery_files": ["missing"]}, None, "not a file in the workspace"),
        ({"discovery_files": ["tool"], "workspace": None}, None, "not a file in the workspace"),
        ({"rediscoverable": "yes"}, None, "true, false or null"),
        ({"rediscoverable": False}, None, "variants only"),
        ({}, {"knowledge": "Something else."}, "differ from original"),
        ({}, {"knowledge_markers": ["minutes", "min"]}, "differ from original"),
        ({}, {"rediscoverable": None}, "must state whether it is rediscoverable"),
        ({}, {"rediscoverable": True}, "required exactly for rediscoverable"),
        ({}, {"discovery_files": ["tool"]}, "required exactly for rediscoverable"),
    ],
)
def test_load_tasks_rejects_invalid_knowledge_fields(
    original: dict[str, Any], variant: dict[str, Any] | None, message: str, tmp_path: Path
) -> None:
    with pytest.raises(ValueError, match=message):
        load_tasks(_logic_set(tmp_path / "eval", original, variant))


def test_load_tasks_accepts_a_non_logic_variant_without_knowledge(tmp_path: Path) -> None:
    tasks = load_tasks(_write(tmp_path / "eval", _task_data(id="o"), _task_data(id="v", variant_of="o")))
    assert [(t.id, t.rediscoverable) for t in tasks] == [("o", None), ("v", None)]


@pytest.mark.parametrize(
    ("tasks", "message"),
    [
        ([_task_data(), _task_data()], "duplicate"),
        ([_task_data(variant_of="missing")], "unknown"),
        (
            [_task_data(id="o"), _task_data(id="v1", variant_of="o"), _task_data(id="v2", variant_of="v1")],
            "itself a variant",
        ),
        ([_task_data(id="o"), _task_data(id="v", variant_of="o", family="other")], "family"),
        ([_task_data(id="o"), _task_data(id="v", variant_of="o", verifiability="human")], "verifiability"),
        ([_task_data(verifiability="logic", **KNOWLEDGE)], "checker"),
        ([_task_data(checker="checkers/nope.py")], "does not exist"),
        ([_task_data(workspace="workspaces/nope")], "does not exist"),
        ([_task_data(solution="solutions/nope")], "does not exist"),
        ([_task_data(language="fr")], "language"),
        ([_task_data(verifiability="self")], "verifiability"),
        ([{k: v for k, v in _task_data().items() if k != "prompt"}], "prompt"),
        ([_task_data(prompt=3)], "prompt"),
        ([_task_data(workspace=3)], "workspace"),
        ([["not", "a", "mapping"]], "mapping"),
    ],
)
def test_load_tasks_rejects_invalid_sets(tasks: list[Any], message: str, tmp_path: Path) -> None:
    with pytest.raises(ValueError, match=message):
        load_tasks(_write(tmp_path / "eval", *tasks))


def test_load_tasks_rejects_an_empty_directory(tmp_path: Path) -> None:
    (tmp_path / "eval" / "tasks").mkdir(parents=True)
    with pytest.raises(ValueError, match="no task"):
        load_tasks(tmp_path / "eval" / "tasks")


# --- prepare_workspace -------------------------------------------------------------------------------------------


def _fs_task(tmp_path: Path, *, workspace: bool, solution: bool) -> EvalTask:
    ws = tmp_path / "src-ws"
    sol = tmp_path / "src-sol"
    if workspace:
        (ws / "pkg" / "__pycache__").mkdir(parents=True)
        (ws / "pkg" / "mod.py").write_text("stub\n")
        (ws / "pkg" / "__pycache__" / "mod.cpython-314.pyc").write_bytes(b"stale")
        (ws / "README.md").write_text("readme\n")
    if solution:
        (sol / "pkg").mkdir(parents=True)
        (sol / "pkg" / "mod.py").write_text("solved\n")
        (sol / "out.txt").write_text("result\n")
    return EvalTask(
        id="t",
        family="f",
        variant_of=None,
        language="en",
        domain="coding",
        prompt="p",
        verifiability="logic",
        checker=None,
        workspace=ws if workspace else None,
        solution=sol if solution else None,
        reference_message="r",
    )


def test_prepare_workspace_copies_and_overlays_the_solution(tmp_path: Path) -> None:
    task = _fs_task(tmp_path, workspace=True, solution=True)
    raw = prepare_workspace(task, tmp_path / "raw", solution=False)
    assert (raw / "pkg" / "mod.py").read_text() == "stub\n" and not (raw / "out.txt").exists()
    assert not (raw / "pkg" / "__pycache__").exists()
    solved = prepare_workspace(task, tmp_path / "solved", solution=True)
    assert (solved / "pkg" / "mod.py").read_text() == "solved\n"
    assert (solved / "out.txt").read_text() == "result\n" and (solved / "README.md").exists()
    assert task.workspace is not None and (task.workspace / "pkg" / "mod.py").read_text() == "stub\n"


def test_prepare_workspace_without_workspace_yields_empty_dir_plus_solution(tmp_path: Path) -> None:
    empty = prepare_workspace(_fs_task(tmp_path / "a", workspace=False, solution=False), tmp_path / "e", solution=True)
    assert empty.is_dir() and list(empty.iterdir()) == []
    task = _fs_task(tmp_path / "b", workspace=False, solution=True)
    solved = prepare_workspace(task, tmp_path / "s", solution=True)
    assert (solved / "out.txt").read_text() == "result\n"


def test_prepare_workspace_accepts_an_empty_destination(tmp_path: Path) -> None:
    (tmp_path / "dest").mkdir()
    ws = prepare_workspace(_fs_task(tmp_path, workspace=True, solution=False), tmp_path / "dest", solution=True)
    assert (ws / "pkg" / "mod.py").read_text() == "stub\n"


def test_prepare_workspace_refuses_a_non_empty_destination(tmp_path: Path) -> None:
    (tmp_path / "dest").mkdir()
    (tmp_path / "dest" / "keep.txt").write_text("x")
    with pytest.raises(ValueError, match="not empty"):
        prepare_workspace(_fs_task(tmp_path, workspace=True, solution=False), tmp_path / "dest", solution=False)


# --- run_checker -------------------------------------------------------------------------------------------------


def _checked_task(tmp_path: Path, body: str | None, name: str = "c.py") -> EvalTask:
    checker = None
    if body is not None:
        path = tmp_path / name
        path.write_text(body, encoding="utf-8")
        checker = str(path)
    return dataclasses.replace(_fs_task(tmp_path, workspace=False, solution=False), checker=checker)


def test_run_checker_wraps_the_checker_result(tmp_path: Path) -> None:
    task = _checked_task(tmp_path, PASSING)
    assert run_checker(task, tmp_path, "yes") == CheckResult(passed=True, detail="compared")
    assert run_checker(task, tmp_path, "no") == CheckResult(passed=False, detail="compared")


def test_run_checker_turns_exceptions_into_failures(tmp_path: Path) -> None:
    task = _checked_task(tmp_path, "def check(workspace, final_message):\n    raise RuntimeError('boom')\n")
    result = run_checker(task, tmp_path, "")
    assert not result.passed and "boom" in result.detail


@pytest.mark.parametrize(
    ("body", "name"),
    [("x = 1\n", "c.py"), (PASSING, "c.txt"), ("def check(:\n", "c.py")],
    ids=["no-check-function", "not-a-python-file", "syntax-error"],
)
def test_run_checker_fails_on_broken_checker_modules(body: str, name: str, tmp_path: Path) -> None:
    result = run_checker(_checked_task(tmp_path, body, name), tmp_path, "yes")
    assert not result.passed and result.detail


def test_run_checker_requires_a_checker(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="no checker"):
        run_checker(_checked_task(tmp_path, None), tmp_path, "")
