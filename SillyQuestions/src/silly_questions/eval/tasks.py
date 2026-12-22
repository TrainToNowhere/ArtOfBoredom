"""Evaluation task set: loading, workspace preparation and deterministic checking.

A task is one YAML file in ``eval/tasks/``. Its fields mirror :class:`EvalTask`; ``checker``, ``workspace`` and
``solution`` are paths relative to the ``eval/`` directory (the parent of the tasks directory). Unknown keys such as
``notes`` are ignored.

A checker is a Python file exposing ``check(workspace: Path, final_message: str) -> tuple[bool, str]``.
"""

import importlib.util
import shutil
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast, get_args

import yaml

from silly_questions.store.types import Language, Verifiability

_LANGUAGES = frozenset(get_args(Language))
_VERIFIABILITIES = frozenset(get_args(Verifiability))
_IGNORED = shutil.ignore_patterns("__pycache__")  # stale bytecode from manual runs must not leak into a workspace


@dataclass(frozen=True)
class EvalTask:
    id: str
    family: str
    variant_of: str | None
    language: Language
    domain: str
    prompt: str
    verifiability: Verifiability
    checker: str | None
    workspace: Path | None
    solution: Path | None
    reference_message: str


@dataclass(frozen=True)
class CheckResult:
    passed: bool
    detail: str


def load_tasks(directory: Path) -> list[EvalTask]:
    """Load and validate every ``*.yaml`` task in ``directory``; originals come first, then variants (each by id)."""
    base = directory.resolve().parent
    tasks = [_parse(path, base) for path in sorted(directory.glob("*.yaml"))]
    if not tasks:
        raise ValueError(f"no task files in {directory}")
    by_id: dict[str, EvalTask] = {}
    for task in tasks:
        if task.id in by_id:
            raise ValueError(f"duplicate task id {task.id!r}")
        by_id[task.id] = task
    for task in tasks:
        if task.variant_of is not None:
            _check_variant(task, by_id)
    originals = sorted((t for t in tasks if t.variant_of is None), key=lambda t: t.id)
    variants = sorted((t for t in tasks if t.variant_of is not None), key=lambda t: t.id)
    return originals + variants


def prepare_workspace(task: EvalTask, dest: Path, *, solution: bool) -> Path:
    """Copy the task's workspace to ``dest`` (which must not exist or be empty), overlaid with the solution if asked."""
    if dest.exists() and any(dest.iterdir()):
        raise ValueError(f"destination {dest} is not empty")
    if task.workspace is not None:
        shutil.copytree(task.workspace, dest, dirs_exist_ok=True, ignore=_IGNORED)
    else:
        dest.mkdir(parents=True, exist_ok=True)
    if solution and task.solution is not None:
        shutil.copytree(task.solution, dest, dirs_exist_ok=True, ignore=_IGNORED)
    return dest


def run_checker(task: EvalTask, workspace: Path, final_message: str) -> CheckResult:
    """Run the task's checker; a checker that cannot be loaded or raises counts as a failed check."""
    if task.checker is None:
        raise ValueError(f"task {task.id!r} has no checker")
    try:
        spec = importlib.util.spec_from_file_location(f"silly_questions_eval_checker_{task.id}", task.checker)
        if spec is None or spec.loader is None:
            raise ImportError(f"cannot load checker {task.checker}")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        passed, detail = module.check(workspace, final_message)
    except Exception as exc:  # crashing agent code, a missing deliverable or a timeout must not stop the harness
        return CheckResult(passed=False, detail=f"{type(exc).__name__}: {exc}")
    return CheckResult(passed=bool(passed), detail=str(detail))


def _parse(path: Path, base: Path) -> EvalTask:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, Mapping):
        raise ValueError(f"{path.name}: a task file must be a mapping")
    task_id = _text(data, "id", path)
    language = _text(data, "language", path)
    if language not in _LANGUAGES:
        raise ValueError(f"{task_id}: invalid language {language!r}")
    verifiability = _text(data, "verifiability", path)
    if verifiability not in _VERIFIABILITIES:
        raise ValueError(f"{task_id}: invalid verifiability {verifiability!r}")
    checker = _existing(data, "checker", base, task_id)
    if verifiability == "logic" and checker is None:
        raise ValueError(f"{task_id}: a logic task needs a checker")
    return EvalTask(
        id=task_id,
        family=_text(data, "family", path),
        variant_of=_optional_text(data, "variant_of", task_id),
        language=cast(Language, language),
        domain=_text(data, "domain", path),
        prompt=_text(data, "prompt", path),
        verifiability=cast(Verifiability, verifiability),
        checker=None if checker is None else str(checker),
        workspace=_existing(data, "workspace", base, task_id),
        solution=_existing(data, "solution", base, task_id),
        reference_message=_text(data, "reference_message", path),
    )


def _check_variant(task: EvalTask, by_id: Mapping[str, EvalTask]) -> None:
    original = by_id.get(cast(str, task.variant_of))
    if original is None:
        raise ValueError(f"{task.id}: variant_of refers to unknown task {task.variant_of!r}")
    if original.variant_of is not None:
        raise ValueError(f"{task.id}: original {original.id!r} is itself a variant")
    if original.family != task.family:
        raise ValueError(f"{task.id}: family {task.family!r} differs from original {original.family!r}")
    if original.verifiability != task.verifiability:
        raise ValueError(f"{task.id}: verifiability differs from original {original.id!r}")


def _text(data: Mapping[str, object], key: str, path: Path) -> str:
    value = data.get(key)
    if not isinstance(value, str):
        raise ValueError(f"{path.name}: field {key!r} must be a string")
    return value


def _optional_text(data: Mapping[str, object], key: str, task_id: str) -> str | None:
    value = data.get(key)
    if value is not None and not isinstance(value, str):
        raise ValueError(f"{task_id}: field {key!r} must be a string or null")
    return value


def _existing(data: Mapping[str, object], key: str, base: Path, task_id: str) -> Path | None:
    relative = _optional_text(data, key, task_id)
    if relative is None:
        return None
    path = (base / relative).resolve()
    if not path.exists():
        raise ValueError(f"{task_id}: {key} path {relative!r} does not exist")
    return path
