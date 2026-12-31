import json
import os
import socket
import sqlite3
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from silly_questions.config import load_settings
from silly_questions.daemon.client import DaemonClient
from silly_questions.daemon.server import DaemonHandle, start_daemon
from silly_questions.hooks import common
from silly_questions.retrieval.fakes import FakeEmbedder, FakeReranker
from tests.helpers import HookedClient, write_answer

CTX = {"actor": "memory", "occasion": "case:c0", "justification": "hook test", "evidence": []}
MEMORY_TOOL = "mcp__silly_questions__propose_term"


@pytest.fixture
def env(tmp_path: Path) -> Iterator[tuple[dict[str, str], DaemonHandle]]:
    e = {**os.environ, "SQ_DATA_DIR": str(tmp_path), "SQ_VECTOR_DIM": "8"}
    e.pop("AI_AGENT", None)
    h = start_daemon(load_settings(e), embedder=FakeEmbedder(dim=8), reranker=FakeReranker())
    yield e, h
    h.stop()


def run(name: str, payload: dict[str, Any] | str, env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    stdin = payload if isinstance(payload, str) else json.dumps(payload)
    return subprocess.run(
        [sys.executable, "-m", f"silly_questions.hooks.{name}", *args],
        input=stdin,
        capture_output=True,
        text=True,
        env=env,
        timeout=15,
    )


def base(tmp_path: Path, **kw: Any) -> dict[str, Any]:
    t = tmp_path / "t.jsonl"
    t.write_text('{"a":1}\n')
    return {"session_id": "s", "transcript_path": str(t), "agent_type": "reasoner", **kw}


def query(env: dict[str, str], sql: str) -> list[Any]:
    db = sqlite3.connect(f"file:{load_settings(env).main_db}?mode=ro", uri=True)
    try:
        return db.execute(sql).fetchall()
    finally:
        db.close()


def test_prompt_hook_injects_bounded_hint(env: tuple[dict[str, str], DaemonHandle], tmp_path: Path) -> None:
    e, h = env
    c = HookedClient(h.socket_path)
    q = c.call(
        "create_question",
        {
            "template": "How do I use the billing api login?",
            "params_schema": {},
            "categories": [],
            "volatile": False,
            "why_no_existing": "empty",
        },
        CTX,
    )
    c.call(
        "map_alias", {"phrasing": "billing api login", "question_id": q, "mapped_by": "memory", "confidence": 0.9}, CTX
    )
    write_answer(load_settings(e).data_dir, q, "Use OAuth for the billing api login.")
    p = run("user_prompt_submit", base(tmp_path, hook_event_name="UserPromptSubmit", prompt="billing api login"), e)
    out = json.loads(p.stdout)["hookSpecificOutput"]
    assert p.returncode == 0 and out["hookEventName"] == "UserPromptSubmit"
    assert 0 < len(out["additionalContext"]) <= 600
    assert query(e, "select count(*) from raw_capture")[0][0] == 1  # the catch-up capture ran


def test_prompt_hook_is_silent_without_a_match(env: tuple[dict[str, str], DaemonHandle], tmp_path: Path) -> None:
    e, _ = env
    p = run("user_prompt_submit", base(tmp_path, prompt="nothing known about this"), e)
    assert (p.returncode, p.stdout) == (0, "")


def test_memory_subagent_gets_no_hint_and_no_capture(env: tuple[dict[str, str], DaemonHandle], tmp_path: Path) -> None:
    e, _ = env
    p = run("user_prompt_submit", base(tmp_path, agent_type="memory", prompt="billing api login"), e)
    assert (p.returncode, p.stdout) == (0, "")
    assert query(e, "select count(*) from raw_capture")[0][0] == 0


def test_hooks_are_silent_when_daemon_is_down(tmp_path: Path) -> None:
    data = tmp_path / "nodaemon"
    e = {**os.environ, "SQ_DATA_DIR": str(data)}
    secret = "very-secret-prompt-text"
    for name in ("session_start", "user_prompt_submit", "pre_tool_use", "post_tool_use", "stop"):
        payload = base(tmp_path, prompt=secret, tool_name=MEMORY_TOOL, tool_use_id="t", last_assistant_message=secret)
        p = run(name, payload, e)
        assert (p.returncode, p.stdout) == (0, ""), name
    log = (data / "silly-questions.log").read_text()
    assert "hook=stop error=DaemonUnavailable" in log
    assert secret not in log


@pytest.mark.parametrize("stdin", ["", "not json", "[1]", "{}"])
def test_invalid_input_is_silent(env: tuple[dict[str, str], DaemonHandle], stdin: str) -> None:
    e, _ = env
    for name in ("session_start", "user_prompt_submit", "pre_tool_use", "post_tool_use", "stop"):
        p = run(name, stdin, e)
        assert (p.returncode, p.stdout) == (0, ""), name


def test_stop_blocks_once_when_report_is_due(env: tuple[dict[str, str], DaemonHandle], tmp_path: Path) -> None:
    e, h = env
    make_due(h)
    first = run("stop", base(tmp_path, stop_hook_active=False, last_assistant_message="done"), e)
    answer = json.loads(first.stdout)
    assert answer["decision"] == "block" and "memory subagent" in answer["reason"]
    again = run("stop", base(tmp_path, stop_hook_active=True, last_assistant_message="done"), e)
    assert again.stdout == ""
    assert run("stop", base(tmp_path, last_assistant_message="done"), e).stdout == ""  # reminder already issued


def test_stop_does_not_remind_a_reasoner_that_said_it_has_nothing_to_report(
    env: tuple[dict[str, str], DaemonHandle], tmp_path: Path
) -> None:
    e, h = env
    make_due(h)
    option = ("--unless-said", "Nothing to report.")
    said = base(tmp_path, last_assistant_message="I waited.\nNothing to report.")
    assert run("stop", said, e, *option).stdout == ""
    for payload, args in (
        (base(tmp_path, last_assistant_message="I waited."), option),
        (base(tmp_path), option),
        (said, ()),
        (said, ("--unless-said", "")),
        (said, ("--unknown", "Nothing to report.")),
    ):
        make_due(h)
        assert json.loads(run("stop", payload, e, *args).stdout)["decision"] == "block"


def test_stop_without_memory_use_does_not_block_and_captures(
    env: tuple[dict[str, str], DaemonHandle], tmp_path: Path
) -> None:
    e, _ = env
    p = run("stop", base(tmp_path, last_assistant_message="final words"), e)
    assert (p.returncode, p.stdout) == (0, "")
    contents = [row[0] for row in query(e, "select content from raw_capture")]
    assert any("final words" in c for c in contents)


def test_stop_does_not_ask_when_stop_hook_is_active_even_if_due(
    env: tuple[dict[str, str], DaemonHandle], tmp_path: Path
) -> None:
    e, h = env
    make_due(h)
    p = run("stop", base(tmp_path, stop_hook_active=True), e)
    assert p.stdout == ""
    assert json.loads(run("stop", base(tmp_path), e).stdout)["decision"] == "block"  # still due afterwards


def test_out_of_scope_sessions_are_untouched(env: tuple[dict[str, str], DaemonHandle], tmp_path: Path) -> None:
    e, _ = env
    payload = base(tmp_path, prompt="work stuff", tool_name=MEMORY_TOOL, tool_use_id="t")
    payload.pop("agent_type")
    assert run("user_prompt_submit", payload, e).stdout == ""
    assert run("stop", {**payload, "last_assistant_message": "work result"}, e).stdout == ""
    assert run("session_start", payload, e).stdout == ""
    assert run("pre_tool_use", payload, e).stdout == ""
    assert query(e, "select count(*) from raw_capture")[0][0] == 0
    assert query(e, "select count(*) from session")[0][0] == 0


def test_session_start_registers_parsed_version(env: tuple[dict[str, str], DaemonHandle], tmp_path: Path) -> None:
    e, _ = env
    p = run("session_start", base(tmp_path), {**e, "AI_AGENT": "claude-code_2-1-355_harness"})
    assert (p.returncode, p.stdout) == (0, "")
    assert query(e, "select id, cc_version, agent_type from session") == [("s", "2.1.355", "reasoner")]


def test_session_start_falls_back_to_unknown_version(env: tuple[dict[str, str], DaemonHandle], tmp_path: Path) -> None:
    e, _ = env
    run("session_start", base(tmp_path, session_id="u", agent_type="memory"), e)
    assert query(e, "select cc_version, agent_type from session where id = 'u'") == [("unknown", "memory")]


def test_pre_report_for_memory_tool_joins_the_write_to_the_session(
    env: tuple[dict[str, str], DaemonHandle], tmp_path: Path
) -> None:
    e, h = env
    payload = base(
        tmp_path,
        agent_type="memory",
        agent_id="a1",
        tool_name=MEMORY_TOOL,
        tool_use_id="toolu_1",
        tool_input={},
        hook_event_name="PreToolUse",
    )
    p = run("pre_tool_use", payload, e)
    assert (p.returncode, p.stdout) == (0, "")
    DaemonClient(h.socket_path, 2.0).call(
        "propose_term",
        {"source_term": "PW", "target_term": "password", "definition": "d", "context": "auth"},
        {**CTX, "tool_use_id": "toolu_1"},
    )
    assert query(e, "select session_id, agent_type from protocol") == [("s", "memory")]
    # post report for the same tool is accepted silently; the subagent's own tool calls are no consultation
    assert run("post_tool_use", {**payload, "tool_response": {"content": "x"}}, e).stdout == ""
    assert run("stop", base(tmp_path), e).stdout == ""


def test_agent_call_to_memory_subagent_is_reported(env: tuple[dict[str, str], DaemonHandle], tmp_path: Path) -> None:
    e, _ = env
    payload = base(tmp_path, tool_name="Agent", tool_use_id="t1", tool_input={"subagent_type": "memory"})
    assert run("pre_tool_use", payload, e).stdout == ""
    assert json.loads(run("stop", base(tmp_path), e).stdout)["decision"] == "block"


@pytest.mark.parametrize(
    ("tool", "tool_input"),
    [("Read", {"file_path": "/x"}), ("Agent", {"subagent_type": "other"}), ("Agent", {})],
)
def test_other_tools_are_not_reported(
    env: tuple[dict[str, str], DaemonHandle], tmp_path: Path, tool: str, tool_input: dict[str, Any]
) -> None:
    e, _ = env
    payload = base(tmp_path, tool_name=tool, tool_use_id="t1", tool_input=tool_input)
    for name in ("pre_tool_use", "post_tool_use"):
        assert run(name, payload, e).stdout == ""
    assert run("stop", base(tmp_path), e).stdout == ""  # nothing due: no report reached the daemon


def test_prompt_hook_is_bounded_when_daemon_hangs(tmp_path: Path) -> None:
    e = {**os.environ, "SQ_DATA_DIR": str(tmp_path), "SQ_VECTOR_DIM": "8"}
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(load_settings(e).socket_path))
    server.listen(4)  # accepts connections in the kernel backlog but never answers
    try:
        started = time.monotonic()
        p = run("user_prompt_submit", base(tmp_path, prompt="x"), e)
        elapsed = time.monotonic() - started
    finally:
        server.close()
    assert (p.returncode, p.stdout) == (0, "")
    assert elapsed < load_settings(e).hint_timeout_s + 0.5 + 2.0  # budget plus interpreter start-up


@pytest.mark.parametrize(
    ("ai_agent", "expected"),
    [
        ("claude-code_2-1-355_harness", "2.1.355"),
        ("claude-code_2-1-355_agent", "2.1.355"),
        ("something-else", "unknown"),
        ("", "unknown"),
    ],
)
def test_claude_code_version_parsing(ai_agent: str, expected: str) -> None:
    assert common.claude_code_version({"AI_AGENT": ai_agent}) == expected
    assert common.claude_code_version({}) == "unknown"


def test_in_scope_only_for_reasoner_and_memory() -> None:
    assert common.in_scope({"agent_type": "reasoner"}) and common.in_scope({"agent_type": "memory"})
    assert not common.in_scope({"agent_type": "other"}) and not common.in_scope({})


def test_client_uses_hint_timeout_plus_slack(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("SQ_DATA_DIR", str(tmp_path))
    assert common.client_timeout_s() == load_settings().hint_timeout_s + 0.5
    assert isinstance(common.client(), DaemonClient)


def test_logging_failures_are_ignored(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    blocker = tmp_path / "file"
    blocker.write_text("x")
    monkeypatch.setenv("SQ_DATA_DIR", str(blocker))  # the data dir is a file: the log cannot be created
    common.log("x", time.monotonic(), ValueError("nope"))


def test_session_start_passes_the_transcript_path(env: tuple[dict[str, str], DaemonHandle], tmp_path: Path) -> None:
    e, _ = env
    payload = base(tmp_path)
    run("session_start", payload, e)
    assert query(e, "select transcript_path from session") == [(payload["transcript_path"],)]


def make_due(h: DaemonHandle) -> None:
    """Report a consultation of the memory subagent (``Agent`` pre report) without a recorded case."""
    DaemonClient(h.socket_path, 2.0).call(
        "report_tool_call",
        {"session_id": "s", "agent_type": "reasoner", "tool": "Agent", "subagent_type": "memory", "phase": "pre"},
    )


def test_stop_skips_the_reminder_while_the_memory_subagent_runs(
    env: tuple[dict[str, str], DaemonHandle], tmp_path: Path
) -> None:
    e, h = env
    make_due(h)
    tasks = [
        {"id": "b1", "type": "shell", "status": "running"},
        {"id": "b2", "type": "subagent", "status": "running", "agent_type": "memory"},
    ]
    p = run("stop", base(tmp_path, background_tasks=tasks, last_assistant_message="waiting"), e)
    assert (p.returncode, p.stdout) == (0, "")
    assert query(e, "select count(*) from raw_capture")[0][0] >= 1  # still captured
    assert json.loads(run("stop", base(tmp_path), e).stdout)["decision"] == "block"  # report is still due


@pytest.mark.parametrize("status", ["completed", "failed", "stopped", "killed", "cancelled"])
def test_stop_still_reminds_when_the_memory_task_is_finished(
    env: tuple[dict[str, str], DaemonHandle], tmp_path: Path, status: str
) -> None:
    e, h = env
    make_due(h)
    tasks = [{"id": "b2", "type": "subagent", "status": status, "agent_type": "memory"}]
    assert json.loads(run("stop", base(tmp_path, background_tasks=tasks), e).stdout)["decision"] == "block"


@pytest.mark.parametrize(
    "tasks",
    [
        [{"id": "b", "type": "subagent", "status": "running", "agent_type": "other"}],
        [{"id": "b", "type": "shell", "status": "running", "agent_type": "memory"}],
        ["junk", 3, None],
        "junk",
        {"type": "subagent"},
        None,
    ],
)
def test_stop_keeps_the_old_behaviour_for_other_or_malformed_background_tasks(
    env: tuple[dict[str, str], DaemonHandle], tmp_path: Path, tasks: Any
) -> None:
    e, h = env
    make_due(h)
    assert json.loads(run("stop", base(tmp_path, background_tasks=tasks), e).stdout)["decision"] == "block"


def test_stop_treats_a_memory_task_without_status_as_running(
    env: tuple[dict[str, str], DaemonHandle], tmp_path: Path
) -> None:
    e, h = env
    make_due(h)
    tasks = [{"type": "subagent", "agent_type": "memory"}]
    assert run("stop", base(tmp_path, background_tasks=tasks), e).stdout == ""


def test_stop_blocks_after_substantial_work_without_memory_use(
    env: tuple[dict[str, str], DaemonHandle], tmp_path: Path
) -> None:
    e, _ = env
    payload = base(tmp_path, stop_hook_active=False, last_assistant_message="done")
    entry = {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t"}]}}
    Path(payload["transcript_path"]).write_text("".join(json.dumps(entry) + "\n" for _ in range(5)))
    answer = json.loads(run("stop", payload, e).stdout)
    assert answer["decision"] == "block" and "memory subagent" in answer["reason"]
    assert run("stop", payload, e).stdout == ""  # the reminder reset the work


def test_prompt_hook_sends_the_absolute_deadline_of_its_budget(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from silly_questions.hooks import user_prompt_submit

    calls: list[tuple[str, dict[str, Any], float]] = []

    class Recording:
        def __init__(self, timeout_s: float) -> None:
            self.timeout_s = timeout_s

        def call(self, op: str, args: dict[str, Any]) -> dict[str, Any]:
            calls.append((op, args, self.timeout_s))
            return {"text": None} if op == "hint" else {}

    monkeypatch.setattr(user_prompt_submit, "client", Recording)
    monkeypatch.setattr(user_prompt_submit, "client_timeout_s", lambda: 2.0)
    before = time.time()
    assert user_prompt_submit.handle(base(tmp_path, prompt="p")) is None
    after = time.time()
    (capture_op, _, _), (hint_op, hint_args, budget) = calls
    assert (capture_op, hint_op) == ("capture", "hint")
    assert before + budget <= hint_args["deadline"] <= after + budget  # send time + the client budget of the call
    assert 0 < budget <= 2.0


def test_prompt_hook_captures_but_asks_no_hint_for_a_subagent_hand_back(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from silly_questions.hooks import user_prompt_submit

    ops: list[str] = []

    class Recording:
        def __init__(self, timeout_s: float) -> None:
            self.timeout_s = timeout_s

        def call(self, op: str, args: dict[str, Any]) -> dict[str, Any]:
            ops.append(op)
            return {"text": "- answer a1: a hint"} if op == "hint" else {}

    monkeypatch.setattr(user_prompt_submit, "client", Recording)
    hand_back = '<agent-message from="a832d4e542f1fb5b8">\n[Subagent hand-back] The text below is the final report.'
    assert user_prompt_submit.handle(base(tmp_path, prompt=hand_back)) is None
    assert ops == ["capture"]
    assert user_prompt_submit.handle(base(tmp_path, prompt="quote <agent-message from=x> in a prompt")) is not None
    assert ops == ["capture", "capture", "hint"]
