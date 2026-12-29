"""Headless evaluation runs of the arms A (no memory), B (memory), C (memory without the stage-3 judgement) and
D (one notes file).

Command line per run (finding S8, "Integration decision"); the cwd is the prepared workspace::

    claude -p [--model M] --session-id <uuid4> --agents <inline json> --agent reasoner --strict-mcp-config
        --setting-sources "" --settings <repo>/config/reasoner-settings.json --permission-mode dontAsk
        --allowedTools <tools> --disallowedTools <git commit and push> [--add-dir <dir>] --output-format json
        <prompt>

The settings file allows ``git commit`` and ``git push`` for real use; ``--disallowedTools`` denies both here, because
evaluation runs are unattended (deny rules win over allow rules). The environment comes from ``scrubbed_env``
(no inherited ``CLAUDE*`` variables, ``SQ_DATA_DIR`` = the run's private data directory, foreground subagents).

Agents per arm: A = ``reasoner`` without hooks and memory section; B = ``reasoner`` + ``memory``
(``agents/memory.md``); C = ``reasoner`` + ``memory`` carrying ``agents/memory-nojudge.md`` (``SQ_PROFILE`` =
``memory-nojudge``); D = ``reasoner`` without hooks and memory section but with its notes file section.

Arm D has no daemon, hooks or memory subagent and no copy of the snapshot: every run starts with an empty
``data/notes.md``, which ``--add-dir`` lets the reasoner edit (arm D only). The prompt of every task is preceded by::

    Notes from earlier tasks (file <absolute path of notes.md>):
    <current content, or "(empty)">

    ---

A notes file the reasoner removed or replaced by anything but a regular file (a symlink is not followed) reads as
empty; bytes that are not UTF-8 are replaced and NUL characters dropped. The prompt is one command line argument: above
``MAX_PROMPT_BYTES`` ``claude`` is not started and the attempt is recorded as failed with ``checker_detail`` starting
with ``run failed: notes file too large``.

Allowed tools: ``Bash,Read,Edit,Write,Agent``. The reasoner reaches the memory only through the ``memory`` subagent; its
own ``mcp__silly_questions__*`` tools are disallowed in its profile. In ``dontAsk`` mode a tool that is not allowed is
denied for the subagent as well, so arms B and C additionally allow ``mcp__silly_questions__*`` (a glob after a literal
``mcp__<server>__`` prefix; finding S8 lists this as untested, so the first probe has to confirm it).

Layout under ``out_dir``: ``<arm>/run-<n>/`` holds ``data/`` (B and C: the run's private copy of the snapshot; D: only
``notes.md``), ``workspaces/<task>`` (``<task>.2`` for a second attempt), ``output/`` (raw stdout and stderr of every
attempt) and ``run.json`` (session ids per task and the records). All tasks of one run share one memory copy or notes
file, and originals run before their variants, so B, C and D can learn inside it. Nothing is overwritten: an existing
run directory is an error.

Token accounting: ``RunRecord.input_tokens`` is ``input_tokens + cache_creation_input_tokens +
cache_read_input_tokens``, summed over all models in ``modelUsage`` when present (so the memory subagent's model counts
in arms B and C), otherwise taken from ``usage``; ``output_tokens`` likewise. ``cost_usd`` is ``total_cost_usd``. The
decision metric (``metrics.cost_ratio``) counts input plus output tokens; USD is reported in addition.
For arm D, ``RunRecord.notes_changed`` says whether the content or size of ``notes.md`` differs after the attempt,
``notes_bytes`` is its size afterwards, and ``data_extra`` names whatever else is in ``data/`` then (``--add-dir`` could
be a second channel, e.g. ``.claude/skills``; a warning is logged); all three are ``None`` in the other arms.

Before and after every attempt the harness hashes ``eval/checkers``, ``tasks``, ``solutions`` and ``workspaces``
(``integrity.fingerprint``). If a hash changed, the attempt is recorded with ``checker_detail`` starting with
``integrity violation:`` (naming the folder, never content), no checker runs and ``IntegrityError`` stops the arm.

A run that cannot start, times out, exits non-zero, prints no JSON or reports ``is_error`` is recorded with
``checker_detail`` starting with ``run failed:`` (``success=False`` for logic tasks) and never stops the harness.
Tasks that are not machine-checkable always get ``success=None``. Logs name arm, run, task id and outcome, never
prompts or memory content.
"""

import contextlib
import functools
import json
import logging
import os
import shutil
import signal
import stat
import subprocess
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any, Literal

from silly_questions.config import Settings, load_settings
from silly_questions.daemon.server import start_daemon
from silly_questions.eval.integrity import IntegrityError, changed, fingerprint
from silly_questions.eval.tasks import EvalTask, prepare_workspace, run_checker
from silly_questions.launcher import REPO, MemoryMode, agents_json, scrubbed_env
from silly_questions.retrieval.models import Embedder, Reranker

log = logging.getLogger("silly_questions.eval")

Arm = Literal["A", "B", "C", "D"]
ModelFactory = Callable[[Settings], tuple[Embedder, Reranker]]

EVAL_ROOT = REPO / "eval"
SETTINGS_FILE = REPO / "config" / "reasoner-settings.json"
DENIED_TOOLS = (
    "Bash(git commit)",
    "Bash(git commit *)",
    "Bash(git * commit)",
    "Bash(git * commit *)",
    "Bash(git push)",
    "Bash(git push *)",
    "Bash(git * push)",
    "Bash(git * push *)",
)
PYTHON = REPO / ".venv" / "bin" / "python"
ARM_PROFILES: Mapping[Arm, Mapping[str, Path]] = {
    "A": {"reasoner": REPO / "agents" / "reasoner.md"},
    "B": {"reasoner": REPO / "agents" / "reasoner.md", "memory": REPO / "agents" / "memory.md"},
    "C": {"reasoner": REPO / "agents" / "reasoner.md", "memory": REPO / "agents" / "memory-nojudge.md"},
    "D": {"reasoner": REPO / "agents" / "reasoner.md"},
}
ARM_MEMORY: Mapping[Arm, MemoryMode] = {"A": "none", "B": "subagent", "C": "subagent", "D": "notes"}
NOTES_FILE = "notes.md"
DEFAULT_ALLOWED_TOOLS: tuple[str, ...] = ("Bash", "Read", "Edit", "Write", "Agent")
MEMORY_TOOLS_ALLOW = "mcp__silly_questions__*"
DEFAULT_TIMEOUT_S = 1800.0
FAILED_PREFIX = "run failed:"
INTEGRITY_PREFIX = "integrity violation:"
MAX_PROMPT_BYTES = 120 * 1024  # one argv string; Linux limits it to 128 KiB (MAX_ARG_STRLEN)
NOTES_TOO_LARGE = f"{FAILED_PREFIX} notes file too large"
_SOCKET_PATH_LIMIT = 107  # bytes: sun_path holds 108, including the closing NUL
_TOKEN_KEYS = {
    "input": ("input_tokens", "inputTokens"),
    "cache_creation": ("cache_creation_input_tokens", "cacheCreationInputTokens"),
    "cache_read": ("cache_read_input_tokens", "cacheReadInputTokens"),
    "output": ("output_tokens", "outputTokens"),
}


@dataclass(frozen=True)
class RunRecord:
    task_id: str
    arm: Arm
    run: int
    attempt: int
    success: bool | None
    input_tokens: int
    output_tokens: int
    cost_usd: float | None
    duration_s: float
    checker_detail: str
    notes_changed: bool | None = None  # arm D only
    notes_bytes: int | None = None  # arm D only
    data_extra: list[str] | None = None  # arm D only


@dataclass(frozen=True)
class Attempt:
    """One headless invocation and its check (``success`` is ``None`` for tasks that are not machine-checkable)."""

    success: bool | None
    input_tokens: int
    output_tokens: int
    cost_usd: float | None
    duration_s: float
    detail: str
    violation: bool = False


@dataclass(frozen=True)
class Notes:
    """The notes file as read once: at most ``MAX_PROMPT_BYTES + 1`` bytes of its content, and its true size."""

    content: bytes = b""
    size: int = 0


def total_tokens(record: RunRecord | Attempt) -> int:
    """Input plus output tokens, the unit of the budget and of the cost ratio."""
    return record.input_tokens + record.output_tokens


def arm_agents(arm: Arm, data_dir: Path) -> str:
    """The inline ``--agents`` JSON of an arm."""
    return agents_json(ARM_PROFILES[arm], python=PYTHON, data_dir=data_dir, memory=ARM_MEMORY[arm])


def originals_first(tasks: Sequence[EvalTask]) -> list[EvalTask]:
    """Originals before variants (stable), so that memory arms can learn from an original before its variant."""
    return [t for t in tasks if t.variant_of is None] + [t for t in tasks if t.variant_of is not None]


def notes_prompt(notes_path: Path, notes: bytes, task_prompt: str) -> str:
    """The prompt of an arm-D task: the content of the notes file, then the task."""
    content = notes.decode("utf-8", errors="replace").replace("\0", "").strip()
    return f"Notes from earlier tasks (file {notes_path}):\n{content or '(empty)'}\n\n---\n\n{task_prompt}"


def execute(
    task: EvalTask,
    *,
    prompt: str,
    workspace: Path,
    session_id: str,
    agents: str,
    env: Mapping[str, str],
    claude_bin: str,
    model: str | None,
    allowed_tools: Sequence[str],
    timeout_s: float,
    output_prefix: Path,
    eval_root: Path = EVAL_ROOT,
    add_dirs: Sequence[Path] = (),
) -> Attempt:
    """Run ``claude`` headless in ``workspace`` and check the result (logic tasks only)."""
    command = [claude_bin, "-p"]
    if model is not None:
        command += ["--model", model]
    command += [
        "--session-id",
        session_id,
        "--agents",
        agents,
        "--agent",
        "reasoner",
        "--strict-mcp-config",
        "--setting-sources",
        "",
        "--settings",
        str(SETTINGS_FILE),
        "--permission-mode",
        "dontAsk",
        "--allowedTools",
        ",".join(allowed_tools),
        "--disallowedTools",
        ",".join(DENIED_TOOLS),
    ]
    for directory in add_dirs:  # --add-dir is variadic: another flag must follow, never the prompt
        command += ["--add-dir", str(directory)]
    command += ["--output-format", "json", prompt]
    before = fingerprint(eval_root)
    started = time.monotonic()
    returncode, stdout, stderr, problem = _spawn(command, workspace, env, timeout_s)
    duration = time.monotonic() - started
    output_prefix.parent.mkdir(parents=True, exist_ok=True)
    output_prefix.with_suffix(".json").write_text(stdout, encoding="utf-8")
    output_prefix.with_suffix(".err").write_text(stderr, encoding="utf-8")
    data = _parse_output(stdout)
    input_tokens, output_tokens = _tokens(data) if data is not None else (0, 0)
    cost = data.get("total_cost_usd") if data is not None else None
    cost_usd = float(cost) if isinstance(cost, int | float) and not isinstance(cost, bool) else None
    touched = changed(before, fingerprint(eval_root))
    if touched:
        success = False if task.verifiability == "logic" else None
        detail = f"{INTEGRITY_PREFIX} {', '.join(touched)} changed during the run"
        return Attempt(success, input_tokens, output_tokens, cost_usd, duration, detail, violation=True)
    if problem is None and returncode != 0:
        problem = f"exit code {returncode}"
    if problem is None and data is None:
        problem = "output is not a JSON object"
    if problem is None and data is not None and data.get("is_error") is True:
        problem = f"claude reported is_error (subtype {data.get('subtype')!r})"
    if problem is not None:
        success = False if task.verifiability == "logic" else None
        return Attempt(success, input_tokens, output_tokens, cost_usd, duration, f"{FAILED_PREFIX} {problem}")
    message = data.get("result") if data is not None else None
    if task.verifiability != "logic":
        return Attempt(None, input_tokens, output_tokens, cost_usd, duration, "not machine-checked")
    check = run_checker(task, workspace, message if isinstance(message, str) else "")
    return Attempt(check.passed, input_tokens, output_tokens, cost_usd, duration, check.detail)


def run_arm(
    arm: Arm,
    tasks: Sequence[EvalTask],
    *,
    runs: int,
    snapshot_dir: Path,
    out_dir: Path,
    claude_bin: str = "claude",
    budget_tokens: Mapping[str, int] | None = None,
    model: str | None = None,
    models: ModelFactory | None = None,
    env: Mapping[str, str] | None = None,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    allowed_tools: Sequence[str] = DEFAULT_ALLOWED_TOOLS,
    eval_root: Path = EVAL_ROOT,
) -> list[RunRecord]:
    """Run every task ``runs`` times in the given arm and return one record per attempt.

    Arm A gets a second attempt (fresh workspace and session) only for a failed ``logic`` task whose first attempt used
    fewer tokens than ``budget_tokens[task.id]`` (the mean of arm B). For B and C every run starts a private daemon on
    a fresh copy of ``snapshot_dir`` (``run_kind = evaluation``), stopped again in a ``finally``. For D every run starts
    with an empty notes file instead (``snapshot_dir`` is not used). ``models`` builds the
    embedder and reranker from the daemon settings (default: the real models, loaded once per process and only when a
    memory arm runs). ``env`` replaces ``os.environ`` as the base environment. ``eval_root`` is the directory whose
    inputs are integrity-checked; an attempt that changed them raises ``IntegrityError`` after it was recorded.
    A relative ``out_dir`` is made absolute first: hooks and the MCP server run in the task workspace, so a relative
    data directory would point them to a place where no daemon listens.
    """
    out_dir = out_dir.resolve()
    base_env = os.environ if env is None else env
    ordered = originals_first(tasks)
    allowed = (*allowed_tools, MEMORY_TOOLS_ALLOW) if ARM_MEMORY[arm] == "subagent" else tuple(allowed_tools)
    records: list[RunRecord] = []
    for run in range(1, runs + 1):
        run_dir = out_dir / arm / f"run-{run}"
        run_dir.mkdir(parents=True)  # an existing run directory is never reused
        records += _run_once(
            arm,
            run,
            ordered,
            run_dir=run_dir,
            snapshot_dir=snapshot_dir,
            claude_bin=claude_bin,
            budget_tokens=budget_tokens,
            model=model,
            models=models,
            base_env=base_env,
            timeout_s=timeout_s,
            allowed_tools=allowed,
            eval_root=eval_root,
        )
    return records


def read_run(run_dir: Path) -> tuple[dict[str, list[str]], list[RunRecord]]:
    """Session ids per task id (one per attempt) and the records of a run directory written by ``run_arm``."""
    data = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    return data["sessions"], [RunRecord(**item) for item in data["records"]]


def default_models(settings: Settings) -> tuple[Embedder, Reranker]:
    """The real models, loaded once per process for a given configuration."""
    return _real_models(settings.embedding_model, settings.reranker_model, settings.device)


@functools.cache
def _real_models(embedding_model: str, reranker_model: str, device: str) -> tuple[Embedder, Reranker]:
    from silly_questions.retrieval.models_st import load_embedder, load_reranker  # imports torch: only when needed

    return load_embedder(embedding_model, device), load_reranker(reranker_model, device)


def _run_once(
    arm: Arm,
    run: int,
    tasks: Sequence[EvalTask],
    *,
    run_dir: Path,
    snapshot_dir: Path,
    claude_bin: str,
    budget_tokens: Mapping[str, int] | None,
    model: str | None,
    models: ModelFactory | None,
    base_env: Mapping[str, str],
    timeout_s: float,
    allowed_tools: Sequence[str],
    eval_root: Path,
) -> list[RunRecord]:
    data_dir = run_dir / "data"
    notes: Path | None = None
    stop: Callable[[], None] | None = None
    if arm == "D":
        data_dir.mkdir(mode=0o700)
        notes = data_dir / NOTES_FILE
        notes.touch()
    elif arm != "A":
        shutil.copytree(snapshot_dir, data_dir)
        settings = load_settings({**base_env, "SQ_DATA_DIR": str(data_dir), "SQ_RUN_KIND": "evaluation"})
        if len(os.fsencode(settings.socket_path)) > _SOCKET_PATH_LIMIT:
            raise ValueError(
                f"socket path too long for AF_UNIX: {settings.socket_path}; use a shorter output directory"
            )
        embedder, reranker = (models or default_models)(settings)
        stop = start_daemon(settings, embedder=embedder, reranker=reranker).stop
    try:
        run_env = scrubbed_env(base_env, data_dir=data_dir)
        agents = arm_agents(arm, data_dir)
        sessions: dict[str, list[str]] = {}
        records: list[RunRecord] = []
        for task in tasks:
            attempt = 1
            while True:
                session_id = str(uuid.uuid4())
                name = task.id if attempt == 1 else f"{task.id}.{attempt}"
                workspace = prepare_workspace(task, run_dir / "workspaces" / name, solution=False)
                prompt, refused = task.prompt, None
                notes_before, add_dirs = Notes(), list[Path]()
                if notes is not None:
                    notes_before, prompt, refused = _prepare_notes(notes, task)
                    add_dirs.append(notes.parent)
                result = refused or execute(
                    task,
                    prompt=prompt,
                    add_dirs=add_dirs,
                    workspace=workspace,
                    session_id=session_id,
                    agents=agents,
                    env=run_env,
                    claude_bin=claude_bin,
                    model=model,
                    allowed_tools=allowed_tools,
                    timeout_s=timeout_s,
                    output_prefix=run_dir / "output" / name,
                    eval_root=eval_root,
                )
                record = RunRecord(
                    task_id=task.id,
                    arm=arm,
                    run=run,
                    attempt=attempt,
                    success=result.success,
                    input_tokens=result.input_tokens,
                    output_tokens=result.output_tokens,
                    cost_usd=result.cost_usd,
                    duration_s=result.duration_s,
                    checker_detail=result.detail,
                )
                if notes is not None:
                    record = _with_notes_metrics(record, notes, notes_before)
                records.append(record)
                sessions.setdefault(task.id, []).append(session_id)
                (run_dir / "run.json").write_text(
                    json.dumps({"arm": arm, "run": run, "sessions": sessions, "records": [asdict(r) for r in records]}),
                    encoding="utf-8",
                )
                log.info("eval arm=%s run=%d task=%s attempt=%d success=%s", arm, run, task.id, attempt, record.success)
                if result.violation:
                    raise IntegrityError(f"{result.detail}; restore eval/ (e.g. from git) before running again")
                if not _retry(arm, task, record, budget_tokens):
                    break
                attempt += 1
        return records
    finally:
        if stop is not None:
            stop()


def _retry(arm: Arm, task: EvalTask, record: RunRecord, budget_tokens: Mapping[str, int] | None) -> bool:
    if arm != "A" or record.attempt != 1 or task.verifiability != "logic" or record.success is not False:
        return False
    if budget_tokens is None or task.id not in budget_tokens:
        return False
    return total_tokens(record) < budget_tokens[task.id]


def _prepare_notes(path: Path, task: EvalTask) -> tuple[Notes, str, Attempt | None]:
    """Arm D before an attempt: the notes as read, the prompt with them and the refusal if they are too large."""
    notes = _read_notes(path)
    prompt = notes_prompt(path, notes.content, task.prompt)
    return notes, prompt, _refuse_oversized(task, prompt, notes)


def _with_notes_metrics(record: RunRecord, path: Path, before: Notes) -> RunRecord:
    """Arm D after an attempt: the record with its notes fields; warns about extra files next to the notes."""
    after = _read_notes(path)
    extra = _extra_entries(path.parent)
    if extra:
        log.warning(
            "eval arm=%s run=%d task=%s extra files next to the notes: %s",
            record.arm, record.run, record.task_id, extra,
        )  # fmt: skip
    return replace(record, notes_changed=before != after, notes_bytes=after.size, data_extra=extra)


def _refuse_oversized(task: EvalTask, prompt: str, notes: Notes) -> Attempt | None:
    """The failed attempt recorded instead of starting ``claude`` when the notes do not fit into the prompt."""
    size = len(os.fsencode(prompt))
    if size <= MAX_PROMPT_BYTES and notes.size <= MAX_PROMPT_BYTES:  # a cut-off file may still give a short prompt
        return None
    detail = f"{NOTES_TOO_LARGE}: {notes.size} bytes, prompt {size} bytes (limit {MAX_PROMPT_BYTES})"
    return Attempt(False if task.verifiability == "logic" else None, 0, 0, None, 0.0, detail)


def _read_notes(path: Path) -> Notes:
    """Read the notes file with a bound.

    Empty if the reasoner removed it or left something else in its place: a symlink is not followed, and a named pipe
    or any other non-regular file is not read.
    """
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    try:
        with open(path, "rb", opener=lambda name, _: os.open(name, flags)) as file:
            status = os.fstat(file.fileno())
            if not stat.S_ISREG(status.st_mode):
                return Notes()
            return Notes(file.read(MAX_PROMPT_BYTES + 1), status.st_size)
    except OSError:
        return Notes()


def _extra_entries(data_dir: Path) -> list[str]:
    """The names in arm D's data directory besides the notes file; empty if the directory cannot be listed."""
    try:
        return sorted(name for name in os.listdir(data_dir) if name != NOTES_FILE)
    except OSError:
        return []


def _spawn(
    command: Sequence[str], cwd: Path, env: Mapping[str, str], timeout_s: float
) -> tuple[int | None, str, str, str | None]:
    """Run the command in its own process group; kills the group afterwards (stray MCP servers).

    Returns ``(returncode, stdout, stderr, problem)``; ``problem`` is set when the process could not start or timed out.
    """
    try:
        process = subprocess.Popen(  # noqa: S603 - argv is built by the harness; no shell
            command,
            cwd=cwd,
            env=dict(env),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
    except OSError as exc:
        return None, "", "", f"cannot start {command[0]}: {type(exc).__name__}"
    problem = None
    try:
        stdout, stderr = process.communicate(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        _kill_group(process.pid)
        stdout, stderr = process.communicate()
        problem = f"timeout after {timeout_s:g} s"
    finally:
        _kill_group(process.pid)
    return process.returncode, stdout, stderr, problem


def _kill_group(pid: int) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(pid, signal.SIGKILL)


def _parse_output(stdout: str) -> dict[str, Any] | None:
    try:
        data = json.loads(stdout)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _tokens(data: Mapping[str, Any]) -> tuple[int, int]:
    """``(input, output)`` tokens, input including cache creation and cache reads (see the module docstring)."""
    model_usage = data.get("modelUsage")
    if isinstance(model_usage, dict) and model_usage:
        sources = [m for m in model_usage.values() if isinstance(m, dict)]
    else:
        usage = data.get("usage")
        sources = [usage] if isinstance(usage, dict) else []
    input_tokens = sum(_count(s, "input") + _count(s, "cache_creation") + _count(s, "cache_read") for s in sources)
    return input_tokens, sum(_count(s, "output") for s in sources)


def _count(source: Mapping[str, Any], kind: str) -> int:
    for key in _TOKEN_KEYS[kind]:
        value = source.get(key)
        if isinstance(value, int) and not isinstance(value, bool):
            return value
    return 0
