import json
import signal
import sys
import threading
import types
import uuid
from pathlib import Path

import pytest

from silly_questions.config import Settings, load_settings
from silly_questions.eval import runner
from silly_questions.eval.runner import RunRecord, default_models, read_run, run_arm
from silly_questions.eval.snapshot import snapshot
from silly_questions.eval.tasks import EvalTask, load_tasks
from silly_questions.retrieval.fakes import FakeEmbedder, FakeReranker
from tests.unit.eval import fake_claude
from tests.unit.eval.fake_claude import payload

TASKS = load_tasks(Path("eval/tasks"))
ENV = {"HOME": "/home/nobody", "SQ_VECTOR_DIM": "8", "CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": "outer"}


def logic_task() -> EvalTask:
    return next(t for t in TASKS if t.verifiability == "logic" and t.variant_of is None and t.solution is not None)


def pair() -> tuple[EvalTask, EvalTask]:
    original = logic_task()
    return original, next(t for t in TASKS if t.variant_of == original.id)


def fakes(settings: Settings) -> tuple[FakeEmbedder, FakeReranker]:
    return FakeEmbedder(dim=settings.vector_dim), FakeReranker()


@pytest.fixture
def snap(tmp_path: Path) -> Path:
    src = load_settings({"SQ_DATA_DIR": str(tmp_path / "s"), "SQ_VECTOR_DIM": "8"})
    from silly_questions.store.db import open_store

    src.data_dir.mkdir(parents=True)
    open_store(src.main_db, src.quarantine_db, vector_dim=8).close()
    return snapshot(src, tmp_path / "snap")


def argv_value(call: dict[str, object], flag: str) -> str:
    argv = call["argv"]
    assert isinstance(argv, list)
    return str(argv[argv.index(flag) + 1])


def no_daemon_threads() -> bool:
    return not [t for t in threading.enumerate() if t.name.startswith("sq-")]


def test_runner_records_runs_and_retries_arm_a_within_budget(tmp_path: Path) -> None:
    task = logic_task()
    records = run_arm(
        "A",
        [task],
        runs=1,
        snapshot_dir=tmp_path / "snap",
        out_dir=tmp_path / "out",
        claude_bin=fake_claude.install(tmp_path / "bin", {"payload": payload(10)}),
        budget_tokens={task.id: 1000},
        env=ENV,
    )
    assert [r.attempt for r in records] == [1, 2]  # untouched workspace fails the checker → second attempt
    assert records[0].input_tokens == 10 and records[0].output_tokens == 5 and records[0].success is False
    assert records[0].cost_usd == 0.01 and records[0].arm == "A" and records[0].run == 1
    sessions, stored = read_run(tmp_path / "out" / "A" / "run-1")
    assert [r.attempt for r in stored] == [1, 2] and len(set(sessions[task.id])) == 2
    assert (tmp_path / "out/A/run-1/workspaces" / f"{task.id}.2").is_dir()


@pytest.mark.parametrize("budget", [None, {}, {"other": 1000}, {"logic": 15}])
def test_arm_a_does_not_retry_without_budget_or_over_budget(tmp_path: Path, budget: dict[str, int] | None) -> None:
    task = logic_task()
    if budget == {"logic": 15}:
        budget = {task.id: 15}  # the first attempt used exactly 15 tokens: not fewer than the budget
    records = run_arm(
        "A", [task], runs=1, snapshot_dir=tmp_path, out_dir=tmp_path / "out",
        claude_bin=fake_claude.install(tmp_path / "bin", {"payload": payload(10)}), budget_tokens=budget, env=ENV,
    )  # fmt: skip
    assert [r.attempt for r in records] == [1]


def test_arm_a_does_not_retry_a_solved_task_or_a_task_that_is_not_checked(tmp_path: Path) -> None:
    task = logic_task()
    assert task.solution is not None
    human = next(t for t in TASKS if t.verifiability == "human")
    bin_dir = tmp_path / "bin"
    claude_bin = fake_claude.install(
        bin_dir, {"payload": payload(10), "solve_from": str(task.solution)}, {"payload": payload(10)}
    )
    records = run_arm(
        "A", [task, human], runs=1, snapshot_dir=tmp_path, out_dir=tmp_path / "out", claude_bin=claude_bin,
        budget_tokens={task.id: 1000, human.id: 1000}, env=ENV,
    )  # fmt: skip
    assert [(r.task_id, r.success, r.attempt) for r in records] == [(task.id, True, 1), (human.id, None, 1)]


def test_only_the_first_failed_attempt_is_retried_once(tmp_path: Path) -> None:
    task = logic_task()
    records = run_arm(
        "A", [task], runs=2, snapshot_dir=tmp_path, out_dir=tmp_path / "out",
        claude_bin=fake_claude.install(tmp_path / "bin", {"payload": payload(10)}),
        budget_tokens={task.id: 1000},
        env=ENV,
    )  # fmt: skip
    assert [(r.run, r.attempt) for r in records] == [(1, 1), (1, 2), (2, 1), (2, 2)]


def test_command_line_environment_and_session_ids(tmp_path: Path) -> None:
    task = logic_task()
    bin_dir = tmp_path / "bin"
    run_arm(
        "A", [task], runs=2, snapshot_dir=tmp_path, out_dir=tmp_path / "out",
        claude_bin=fake_claude.install(bin_dir, {"payload": payload()}), model="sonnet", env=ENV,
    )  # fmt: skip
    first, second = fake_claude.calls(bin_dir)
    argv = first["argv"]
    assert argv[0] == "-p" and argv[-1] == task.prompt
    assert argv_value(first, "--model") == "sonnet"
    assert argv_value(first, "--agent") == "reasoner"
    assert "--strict-mcp-config" in argv
    assert argv_value(first, "--setting-sources") == ""
    settings_file = Path(argv_value(first, "--settings"))
    assert settings_file.is_absolute() and settings_file.name == "reasoner-settings.json" and settings_file.is_file()
    denied = set(argv_value(first, "--disallowedTools").split(","))  # the settings file allows commit and push
    for name in ("commit", "push"):  # a rule with two wildcards needs an argument at the end: the bare form is separate
        assert {f"Bash(git {name})", f"Bash(git {name} *)", f"Bash(git * {name})", f"Bash(git * {name} *)"} <= denied
    assert argv_value(first, "--permission-mode") == "dontAsk"
    assert argv_value(first, "--allowedTools") == "Bash,Read,Edit,Write,Agent"
    assert argv_value(first, "--output-format") == "json"
    ids = [argv_value(c, "--session-id") for c in (first, second)]
    assert len({uuid.UUID(i, version=4) for i in ids}) == 2  # a fresh uuid4 per task run
    assert first["cwd"].endswith(f"A/run-1/workspaces/{task.id}")
    assert first["env_has_session_vars"] == [] and first["fork"] == "0"
    assert first["sq_data_dir"].endswith("A/run-1/data")
    agents = json.loads(argv_value(first, "--agents"))
    assert set(agents) == {"reasoner"} and "hooks" not in agents["reasoner"]


def test_no_model_flag_by_default_and_existing_run_directory_is_refused(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    claude_bin = fake_claude.install(bin_dir, {"payload": payload()})
    kwargs = {"claude_bin": claude_bin, "snapshot_dir": tmp_path, "out_dir": tmp_path / "out", "env": ENV}
    run_arm("A", [logic_task()], runs=1, **kwargs)  # type: ignore[arg-type]
    assert "--model" not in fake_claude.calls(bin_dir)[0]["argv"]
    with pytest.raises(FileExistsError):
        run_arm("A", [logic_task()], runs=1, **kwargs)  # type: ignore[arg-type]


@pytest.mark.parametrize("arm, profile", [("B", "memory"), ("C", "memory-nojudge")])
def test_memory_arms_start_and_stop_a_private_daemon(tmp_path: Path, snap: Path, arm: str, profile: str) -> None:
    original, variant = pair()
    bin_dir = tmp_path / "bin"
    claude_bin = fake_claude.install(bin_dir, {"payload": payload(), "health": True})
    records = run_arm(
        arm,  # type: ignore[arg-type]
        [variant, original],
        runs=1,
        snapshot_dir=snap,
        out_dir=tmp_path / "o",
        claude_bin=claude_bin,
        models=fakes,
        env=ENV,
    )
    assert [r.task_id for r in records] == [original.id, variant.id]  # originals before variants
    calls = fake_claude.calls(bin_dir)
    for call in calls:  # the daemon answered during the run, as an evaluation daemon
        assert call["health"]["ok"] is True and call["health"]["result"]["run_kind"] == "evaluation"
        assert call["sq_data_dir"].endswith(f"o/{arm}/run-1/data")
    agents = json.loads(argv_value(calls[0], "--agents"))
    assert set(agents) == {"reasoner", "memory"} and "hooks" in agents["reasoner"]
    assert agents["memory"]["mcpServers"][0]["silly_questions"]["env"]["SQ_PROFILE"] == profile
    assert argv_value(calls[0], "--allowedTools") == "Bash,Read,Edit,Write,Agent,mcp__silly_questions__*"
    assert no_daemon_threads()
    assert not (tmp_path / "o" / arm / "run-1" / "data" / "daemon.sock").exists()
    # the run works on its own copy: the snapshot stays untouched
    assert sorted(p.name for p in snap.iterdir()) == ["memory.db", "quarantine.db"]


def test_each_run_gets_a_fresh_copy_of_the_snapshot(tmp_path: Path, snap: Path) -> None:
    original, _ = pair()
    run_arm(
        "B", [original], runs=2, snapshot_dir=snap, out_dir=tmp_path / "o",
        claude_bin=fake_claude.install(tmp_path / "bin", {"payload": payload()}), models=fakes, env=ENV,
    )  # fmt: skip
    assert (tmp_path / "o/B/run-1/data/memory.db").is_file() and (tmp_path / "o/B/run-2/data/memory.db").is_file()


def test_daemon_is_stopped_when_a_run_raises(tmp_path: Path, snap: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    original, _ = pair()

    def boom(*args: object, **kwargs: object) -> None:
        raise RuntimeError("workspace failure")

    monkeypatch.setattr(runner, "prepare_workspace", boom)
    with pytest.raises(RuntimeError):
        run_arm(
            "B", [original], runs=1, snapshot_dir=snap, out_dir=tmp_path / "o",
            claude_bin=fake_claude.install(tmp_path / "bin", {}), models=fakes, env=ENV,
        )  # fmt: skip
    assert no_daemon_threads()


def test_a_too_long_socket_path_is_refused_before_a_daemon_starts(tmp_path: Path, snap: Path) -> None:
    original, _ = pair()
    with pytest.raises(ValueError, match="socket path too long"):
        run_arm(
            "B", [original], runs=1, snapshot_dir=snap, out_dir=tmp_path / ("d" * 100),
            claude_bin="unused", models=fakes, env=ENV,
        )  # fmt: skip
    assert no_daemon_threads()


def test_a_socket_path_of_107_bytes_still_starts_the_daemon(tmp_path: Path, snap: Path) -> None:
    suffix = "/B/run-1/data/daemon.sock"
    padding = 107 - len(str(tmp_path)) - 1 - len(suffix)  # sun_path holds 108 bytes: 107 plus the closing NUL
    assert padding > 0
    out_dir = tmp_path / ("d" * padding)
    bin_dir = tmp_path / "bin"
    run_arm(
        "B", [logic_task()], runs=1, snapshot_dir=snap, out_dir=out_dir,
        claude_bin=fake_claude.install(bin_dir, {"payload": payload(), "health": True}), models=fakes, env=ENV,
    )  # fmt: skip
    [call] = fake_claude.calls(bin_dir)
    assert len(call["sq_data_dir"] + "/daemon.sock") == 107 and call["health"]["ok"] is True


def test_real_models_are_loaded_lazily_once_per_configuration(monkeypatch: pytest.MonkeyPatch) -> None:
    loaded: list[str] = []
    stub = types.ModuleType("silly_questions.retrieval.models_st")
    stub.load_embedder = lambda name, device: loaded.append(f"e:{name}:{device}") or FakeEmbedder(dim=8)  # type: ignore[attr-defined]
    stub.load_reranker = lambda name, device: loaded.append(f"r:{name}:{device}") or FakeReranker()  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "silly_questions.retrieval.models_st", stub)
    runner._real_models.cache_clear()
    settings = load_settings({"SQ_DATA_DIR": "/x", "SQ_DEVICE": "cpu", "SQ_VECTOR_DIM": "8"})
    first = default_models(settings)
    again = default_models(load_settings({"SQ_DATA_DIR": "/y", "SQ_DEVICE": "cpu", "SQ_VECTOR_DIM": "8"}))
    assert first is again and len(loaded) == 2
    runner._real_models.cache_clear()


def test_memory_arm_without_models_factory_uses_the_default_loader(
    tmp_path: Path, snap: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original, _ = pair()
    monkeypatch.setattr(runner, "default_models", fakes)
    run_arm(
        "B", [original], runs=1, snapshot_dir=snap, out_dir=tmp_path / "o",
        claude_bin=fake_claude.install(tmp_path / "bin", {"payload": payload()}), env=ENV,
    )  # fmt: skip
    assert no_daemon_threads()


def failed(records: list[RunRecord]) -> RunRecord:
    [record] = records
    assert record.success is False and record.checker_detail.startswith("run failed:")
    return record


def one(
    tmp_path: Path, behaviour: dict[str, object], *, task: EvalTask | None = None, timeout_s: float = 30.0
) -> list[RunRecord]:
    return run_arm(
        "A", [task or logic_task()], runs=1, snapshot_dir=tmp_path, out_dir=tmp_path / "out",
        claude_bin=fake_claude.install(tmp_path / "bin", behaviour), env=ENV, timeout_s=timeout_s,
    )  # fmt: skip


def test_nonzero_exit_is_a_failed_run(tmp_path: Path) -> None:
    record = failed(one(tmp_path, {"exit": 3, "payload": payload(4)}))
    assert "exit code 3" in record.checker_detail and record.input_tokens == 4  # tokens of a parseable output count


def test_timeout_is_a_failed_run_and_does_not_hang(tmp_path: Path) -> None:
    record = failed(one(tmp_path, {"sleep": 30, "payload": payload()}, timeout_s=0.5))
    assert "timeout after 0.5 s" in record.checker_detail and record.duration_s < 20


def test_is_error_is_a_failed_run(tmp_path: Path) -> None:
    record = failed(one(tmp_path, {"payload": payload(is_error=True, subtype="error_max_turns")}))
    assert "is_error" in record.checker_detail and "error_max_turns" in record.checker_detail


def test_invalid_output_is_a_failed_run(tmp_path: Path) -> None:
    assert "not a JSON object" in failed(one(tmp_path, {"stdout": "not json"})).checker_detail
    assert "not a JSON object" in failed(one(tmp_path / "b", {"stdout": "[1]"})).checker_detail


def test_missing_binary_is_a_failed_run(tmp_path: Path) -> None:
    records = run_arm(
        "A", [logic_task()], runs=1, snapshot_dir=tmp_path, out_dir=tmp_path / "out",
        claude_bin=str(tmp_path / "does-not-exist"), env=ENV,
    )  # fmt: skip
    assert "cannot start" in failed(records).checker_detail


def test_failed_run_of_a_task_that_is_not_checked_stays_unscored_but_marked(tmp_path: Path) -> None:
    human = next(t for t in TASKS if t.verifiability == "human")
    [record] = one(tmp_path, {"exit": 1}, task=human)
    assert record.success is None and record.checker_detail.startswith("run failed:")


def test_tokens_sum_over_all_models_of_model_usage(tmp_path: Path) -> None:
    usage = {
        "claude-opus-5-5": {
            "inputTokens": 10,
            "outputTokens": 5,
            "cacheCreationInputTokens": 100,
            "cacheReadInputTokens": 1000,
        },
        "claude-sonnet-5-5": {
            "input_tokens": 1,
            "output_tokens": 2,
            "cache_creation_input_tokens": 3,
            "cache_read_input_tokens": 4,
        },
        "odd": "ignored",
    }  # fmt: skip
    [record] = one(tmp_path, {"payload": payload(999, modelUsage=usage, total_cost_usd=0.5)})
    assert record.input_tokens == 10 + 100 + 1000 + 1 + 3 + 4  # the subagent's model counts, `usage` is ignored
    assert record.output_tokens == 7 and record.cost_usd == 0.5


def test_tokens_from_usage_include_cache_and_missing_fields_count_zero(tmp_path: Path) -> None:
    usage = {
        "input_tokens": 3,
        "cache_creation_input_tokens": 20,
        "cache_read_input_tokens": 100,
        "output_tokens": True,
    }
    [record] = one(tmp_path, {"payload": {"result": "x", "usage": usage}})
    assert (record.input_tokens, record.output_tokens, record.cost_usd) == (123, 0, None)
    [bare] = one(tmp_path / "b", {"payload": {"result": "x"}})
    assert (bare.input_tokens, bare.output_tokens) == (0, 0)


def test_a_solving_run_passes_the_checker_with_the_final_message(tmp_path: Path) -> None:
    task = logic_task()
    assert task.solution is not None
    [record] = one(tmp_path, {"payload": payload(), "solve_from": str(task.solution)})
    assert record.success is True and record.attempt == 1


def test_raw_output_is_kept_next_to_the_run(tmp_path: Path) -> None:
    task = logic_task()
    one(tmp_path, {"payload": payload()})
    assert json.loads((tmp_path / "out/A/run-1/output" / f"{task.id}.json").read_text())["result"] == "done"
    assert (tmp_path / "out/A/run-1/output" / f"{task.id}.err").is_file()


def test_arm_d_shows_its_notes_file_before_every_task_and_lets_the_reasoner_edit_it(tmp_path: Path) -> None:
    original, variant = pair()
    bin_dir = tmp_path / "bin"
    notes = tmp_path / "o" / "D" / "run-1" / "data" / "notes.md"
    claude_bin = fake_claude.install(
        bin_dir,
        {"payload": payload(), "overwrite": {str(notes): "- the build needs --strict\n"}},
        {"payload": payload()},
    )
    records = run_arm(
        "D", [variant, original], runs=1, snapshot_dir=tmp_path, out_dir=tmp_path / "o", claude_bin=claude_bin, env=ENV
    )
    first, second = fake_claude.calls(bin_dir)
    header = f"Notes from earlier tasks (file {notes}):\n"
    assert first["argv"][-1] == f"{header}(empty)\n\n---\n\n{original.prompt}"
    assert second["argv"][-1] == f"{header}- the build needs --strict\n\n---\n\n{variant.prompt}"
    assert argv_value(first, "--add-dir") == str(notes.parent)
    assert argv_value(first, "--allowedTools") == "Bash,Read,Edit,Write,Agent"
    agents = json.loads(argv_value(first, "--agents"))
    assert set(agents) == {"reasoner"} and "## Notes file" in agents["reasoner"]["prompt"]
    assert [(r.task_id, r.notes_changed, r.notes_bytes) for r in records] == [
        (original.id, True, 27),
        (variant.id, False, 27),
    ]
    assert no_daemon_threads() and not (notes.parent / "daemon.sock").exists()
    assert notes.parent.stat().st_mode & 0o777 == 0o700


def test_arm_d_never_retries(tmp_path: Path) -> None:
    task = logic_task()
    records = run_arm(
        "D", [task], runs=1, snapshot_dir=tmp_path, out_dir=tmp_path / "o",
        claude_bin=fake_claude.install(tmp_path / "bin", {"payload": payload(1)}),
        budget_tokens={task.id: 10**6}, env=ENV,
    )  # fmt: skip
    assert [r.attempt for r in records] == [1] and records[0].success is False


def test_arms_without_notes_record_no_notes_metrics_and_get_no_add_dir(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    [record] = run_arm(
        "A", [logic_task()], runs=1, snapshot_dir=tmp_path, out_dir=tmp_path / "o",
        claude_bin=fake_claude.install(bin_dir, {"payload": payload()}), env=ENV,
    )  # fmt: skip
    assert (record.notes_changed, record.notes_bytes, record.data_extra) == (None, None, None)
    assert "--add-dir" not in fake_claude.calls(bin_dir)[0]["argv"]


def test_run_files_written_before_arm_d_stay_readable(tmp_path: Path) -> None:
    run_arm(
        "A", [logic_task()], runs=1, snapshot_dir=tmp_path, out_dir=tmp_path / "o",
        claude_bin=fake_claude.install(tmp_path / "bin", {"payload": payload()}), env=ENV,
    )  # fmt: skip
    run_json = tmp_path / "o" / "A" / "run-1" / "run.json"
    data = json.loads(run_json.read_text())
    for item in data["records"]:
        del item["notes_changed"], item["notes_bytes"], item["data_extra"]  # a run.json written before arm D existed
    run_json.write_text(json.dumps(data))
    assert read_run(run_json.parent)[1][0].notes_changed is None


@pytest.mark.parametrize("arm", ["B", "C"])
def test_memory_arms_reach_their_daemon_for_a_relative_output_directory(
    tmp_path: Path, snap: Path, monkeypatch: pytest.MonkeyPatch, arm: str
) -> None:
    bin_dir = tmp_path / "bin"
    claude_bin = fake_claude.install(bin_dir, {"payload": payload(), "health": True})
    eval_root = Path("eval").resolve()
    monkeypatch.chdir(tmp_path)
    run_arm(
        arm, [logic_task()], runs=1, snapshot_dir=snap, out_dir=Path("o"), claude_bin=claude_bin,  # type: ignore[arg-type]
        models=fakes, env=ENV, eval_root=eval_root,
    )  # fmt: skip
    [call] = fake_claude.calls(bin_dir)  # hooks and the MCP server run in the task workspace, not in the cwd
    data_dir = tmp_path / "o" / arm / "run-1" / "data"
    assert call["sq_data_dir"] == str(data_dir) and call["health"]["ok"] is True
    agents = json.loads(argv_value(call, "--agents"))
    assert agents["memory"]["mcpServers"][0]["silly_questions"]["env"]["SQ_DATA_DIR"] == str(data_dir)


def test_arm_d_names_its_notes_file_absolutely_for_a_relative_output_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    claude_bin = fake_claude.install(tmp_path / "bin", {"payload": payload()})
    task = logic_task()
    monkeypatch.setattr(runner, "prepare_workspace", lambda task, target, solution: tmp_path)
    monkeypatch.setattr(
        runner, "run_checker", lambda task, workspace, message: types.SimpleNamespace(passed=True, detail="")
    )
    monkeypatch.chdir(tmp_path)
    run_arm(
        "D", [task], runs=1, snapshot_dir=tmp_path, out_dir=Path("o"), claude_bin=claude_bin,
        env=ENV, eval_root=tmp_path / "eval",
    )  # fmt: skip
    [call] = fake_claude.calls(tmp_path / "bin")
    data_dir = tmp_path / "o" / "D" / "run-1" / "data"
    assert argv_value(call, "--add-dir") == str(data_dir)
    assert f"(file {data_dir / 'notes.md'}):" in call["argv"][-1]


def test_arm_d_survives_a_reasoner_that_removes_or_garbles_its_notes(tmp_path: Path) -> None:
    original, variant = pair()
    bin_dir = tmp_path / "bin"
    notes = tmp_path / "o" / "D" / "run-1" / "data" / "notes.md"
    claude_bin = fake_claude.install(
        bin_dir,
        {"payload": payload(), "overwrite": {str(notes): "a\0b\n"}},
        {"payload": payload(), "remove": [str(notes)]},
    )
    records = run_arm(
        "D", [original, variant], runs=1, snapshot_dir=tmp_path, out_dir=tmp_path / "o", claude_bin=claude_bin, env=ENV
    )
    assert "\nab\n\n---\n\n" in fake_claude.calls(bin_dir)[1]["argv"][-1]  # NUL cannot be passed in an argument
    assert [(r.notes_changed, r.notes_bytes) for r in records] == [(True, 4), (True, 0)]
    assert runner.notes_prompt(notes, b"", "task").startswith(f"Notes from earlier tasks (file {notes}):\n(empty)\n")


def test_arm_d_does_not_start_claude_with_an_oversized_notes_file(tmp_path: Path) -> None:
    original, variant = pair()
    bin_dir = tmp_path / "bin"
    notes = tmp_path / "o" / "D" / "run-1" / "data" / "notes.md"
    size = 130 * 1024
    claude_bin = fake_claude.install(bin_dir, {"payload": payload(), "overwrite": {str(notes): "x" * size}})
    records = run_arm(
        "D", [original, variant], runs=1, snapshot_dir=tmp_path, out_dir=tmp_path / "o", claude_bin=claude_bin, env=ENV
    )
    refused = records[1]
    assert refused.checker_detail.startswith("run failed: notes file too large")
    assert f"{size} bytes" in refused.checker_detail
    assert len(fake_claude.calls(bin_dir)) == 1
    assert (refused.success, refused.input_tokens, refused.output_tokens) == (False, 0, 0)
    assert (refused.notes_changed, refused.notes_bytes) == (False, size)
    assert read_run(notes.parents[1])[1] == records


@pytest.mark.parametrize("kind", ["symlink", "fifo"])
def test_arm_d_reads_a_notes_file_that_is_not_a_regular_file_as_empty(tmp_path: Path, kind: str) -> None:
    original, variant = pair()
    bin_dir = tmp_path / "bin"
    notes = tmp_path / "o" / "D" / "run-1" / "data" / "notes.md"
    elsewhere = tmp_path / "elsewhere"
    elsewhere.write_text("not the notes")
    replace = {"symlink": {str(notes): str(elsewhere)}} if kind == "symlink" else {"fifo": [str(notes)]}
    claude_bin = fake_claude.install(bin_dir, {"payload": payload(), **replace}, {"payload": payload()})
    previous = signal.signal(signal.SIGALRM, lambda *_: pytest.fail("reading the notes blocked"))
    signal.alarm(20)
    try:
        records = run_arm(
            "D", [original, variant], runs=1, snapshot_dir=tmp_path, out_dir=tmp_path / "o",
            claude_bin=claude_bin, env=ENV,
        )  # fmt: skip
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)
    assert "\n(empty)\n\n---\n\n" in fake_claude.calls(bin_dir)[1]["argv"][-1]
    assert [r.notes_bytes for r in records] == [0, 0]


def test_the_notes_are_read_with_a_bound_but_report_their_true_size(tmp_path: Path) -> None:
    path = tmp_path / "notes.md"
    path.write_bytes(b"x" * (120 * 1024 + 10))
    notes = runner._read_notes(path)
    assert (len(notes.content), notes.size) == (runner.MAX_PROMPT_BYTES + 1, 120 * 1024 + 10)


def test_a_notes_file_of_blanks_beyond_the_bound_is_refused_too(tmp_path: Path) -> None:
    original, variant = pair()
    bin_dir = tmp_path / "bin"
    notes = tmp_path / "o" / "D" / "run-1" / "data" / "notes.md"
    claude_bin = fake_claude.install(bin_dir, {"payload": payload(), "overwrite": {str(notes): " " * (130 * 1024)}})
    records = run_arm(
        "D", [original, variant], runs=1, snapshot_dir=tmp_path, out_dir=tmp_path / "o", claude_bin=claude_bin, env=ENV
    )
    assert records[1].checker_detail.startswith(runner.NOTES_TOO_LARGE)


def test_arm_d_records_files_it_finds_next_to_the_notes(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    original, variant = pair()
    data_dir = tmp_path / "o" / "D" / "run-1" / "data"
    skill = data_dir / ".claude" / "skills" / "x" / "SKILL.md"
    claude_bin = fake_claude.install(
        tmp_path / "bin",
        {"payload": payload(), "overwrite": {str(skill): "do this"}},
        {"payload": payload(), "overwrite": {str(data_dir / "a.txt"): "more"}},
    )
    records = run_arm(
        "D", [original, variant], runs=1, snapshot_dir=tmp_path, out_dir=tmp_path / "o", claude_bin=claude_bin, env=ENV
    )
    assert [r.data_extra for r in records] == [[".claude"], [".claude", "a.txt"]]
    assert any(r.levelname == "WARNING" and ".claude" in r.getMessage() for r in caplog.records)
    assert read_run(data_dir.parent)[1] == records


def test_a_removed_data_directory_has_no_extra_files(tmp_path: Path) -> None:
    assert runner._extra_entries(tmp_path / "gone") == []
