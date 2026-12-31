import functools
import inspect
import json
import sqlite3
import uuid
from collections.abc import Awaitable, Callable, Iterator, Mapping
from pathlib import Path
from typing import Any

import pytest
from mcp import Client
from mcp.server.mcpserver import MCPServer

from silly_questions.config import Settings, load_settings
from silly_questions.daemon.client import DaemonClient
from silly_questions.daemon.server import DaemonHandle, start_daemon
from silly_questions.mcp_adapter.server import actor_from_env, build_server
from silly_questions.retrieval.fakes import FakeEmbedder, FakeReranker

READ = {"search", "get", "get_raw_evidence", "get_session_evidence", "lookup_terms"}
WRITE = {"map_alias", "propose_term", "record_report"}
STAGE1 = READ | WRITE
META_KEY = "claudecode/toolUseId"


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return load_settings({"SQ_DATA_DIR": str(tmp_path), "SQ_VECTOR_DIM": "8"})


@pytest.fixture
def daemon(settings: Settings) -> Iterator[DaemonHandle]:
    h = start_daemon(settings, embedder=FakeEmbedder(dim=8), reranker=FakeReranker())
    yield h
    h.stop()


@pytest.fixture(autouse=True)
def no_session_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)


def server_for(daemon: DaemonHandle, actor: str | None = "memory") -> MCPServer:
    return build_server(lambda: DaemonClient(daemon.socket_path, 2.0), actor=actor)


class HookedSession:
    """MCP client that plays Claude Code for write tools: without explicit ``meta`` it first sends the PreToolUse
    hook's ``pre`` report (``agent_type`` = the server's actor) and then passes the report's id as
    ``_meta["claudecode/toolUseId"]``, as Claude Code does (findings S9)."""

    def __init__(self, session: Client, daemon: DaemonHandle, actor: str = "memory") -> None:
        self._session = session
        self._daemon = daemon
        self._actor = actor

    async def list_tools(self) -> Any:
        return await self._session.list_tools()

    async def call_tool(self, name: str, arguments: dict[str, Any], meta: dict[str, Any] | None = None) -> Any:
        if name in WRITE and meta is None:
            tool_use_id = f"toolu_{uuid.uuid4().hex}"
            report = {"session_id": "s", "agent_type": self._actor, "tool": f"mcp__silly_questions__{name}"}
            DaemonClient(self._daemon.socket_path, 2.0).call(
                "report_tool_call", {**report, "phase": "pre", "tool_use_id": tool_use_id}
            )
            meta = {META_KEY: tool_use_id}
        return await self._session.call_tool(name, arguments, meta=meta)


def with_session(test: Callable[..., Awaitable[None]]) -> Callable[..., Awaitable[None]]:
    """Run ``test`` with a connected in-memory MCP client as ``session`` (a ``HookedSession``).

    The client is opened inside the test task: an async fixture would enter and leave the client's
    task group in different tasks, which anyio rejects.
    """
    signature = inspect.signature(test)
    params = [p for name, p in signature.parameters.items() if name != "session"]
    if "daemon" not in signature.parameters:
        params.append(inspect.Parameter("daemon", inspect.Parameter.POSITIONAL_OR_KEYWORD))

    @functools.wraps(test)
    async def wrapper(*args: Any, **kwargs: Any) -> None:
        daemon = kwargs["daemon"]
        if "daemon" not in signature.parameters:
            del kwargs["daemon"]
        async with Client(server_for(daemon)) as session:
            await test(*args, session=HookedSession(session, daemon), **kwargs)

    wrapper.__signature__ = signature.replace(parameters=params)  # type: ignore[attr-defined]
    return wrapper


def payload(result: Any) -> dict[str, Any]:
    assert not result.is_error, result.content
    data: dict[str, Any] = json.loads(result.content[0].text)
    return data


def error_text(result: Any) -> str:
    assert result.is_error
    return str(result.content[0].text)


def write_args(**extra: Any) -> dict[str, Any]:
    return {"occasion": "case:c0", "justification": "test", **extra}


TERM = {"source_term": "PW", "target_term": "password", "definition": "secret word", "context": "auth"}


async def new_term(s: HookedSession, **meta: Any) -> str:
    return str(payload(await s.call_tool("propose_term", write_args(**TERM), meta=meta or None))["id"])


def protocol_rows(settings: Settings, where: str = "1") -> list[sqlite3.Row]:
    conn = sqlite3.connect(settings.main_db)
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(f"select * from protocol where {where}").fetchall()
    finally:
        conn.close()


@with_session
async def test_exposes_exactly_the_stage1_tools(session: HookedSession) -> None:
    assert {t.name for t in (await session.list_tools()).tools} == STAGE1


@with_session
async def test_write_tools_require_occasion_and_justification(session: HookedSession) -> None:
    tools = {t.name: t for t in (await session.list_tools()).tools}
    for name in WRITE - {"record_report"}:  # its entries carry their own justification
        assert {"occasion", "justification"} <= set(tools[name].input_schema["required"]), name
    for name in STAGE1:
        assert tools[name].description, name
        assert not {"actor", "run_kind", "tool_use_id"} & set(tools[name].input_schema["properties"]), name


@with_session
async def test_tool_descriptions_match_the_agent_instructions(session: HookedSession) -> None:
    tools = {t.name: t for t in (await session.list_tools()).tools}
    occasion = tools["propose_term"].input_schema["properties"]["occasion"]["description"]
    assert "session:current" in occasion and "daemon" in occasion and "session:<id>" not in occasion
    entries = tools["record_report"].input_schema["$defs"]
    source = entries["ReportSource"]["properties"]
    assert "own_execution" in source["kind"]["description"] and "low or unknown" in source["trust"]["description"]
    for name in ("ReportCase", "ReportAnswer"):
        assert "only if the check covered" in entries[name]["properties"]["verification"]["description"], name
    assert "secret" in tools["record_report"].description


async def test_writes_refused_without_actor(daemon: DaemonHandle) -> None:
    async with Client(server_for(daemon, actor=None)) as s:
        r = await s.call_tool("propose_term", write_args(**TERM))
        assert r.is_error
        assert not (await s.call_tool("search", {"question": "x", "context": {}, "limit": 5})).is_error


async def test_writes_refused_with_unknown_actor(daemon: DaemonHandle) -> None:
    async with Client(server_for(daemon, actor="human")) as s:
        r = await s.call_tool("propose_term", write_args(**TERM))
        assert "no valid actor" in error_text(r)


async def test_unavailable_daemon_gives_clear_error(tmp_path: Path) -> None:
    server = build_server(lambda: DaemonClient(tmp_path / "missing.sock", 0.5), actor="memory")
    async with Client(server) as s:
        r = await s.call_tool("search", {"question": "x", "context": {}, "limit": 5})
        assert "memory service unavailable" in error_text(r)


@with_session
async def test_daemon_error_is_mapped_to_code_and_message(session: HookedSession) -> None:
    r = await session.call_tool("get", {"id": "nope"})
    assert "invalid: unknown id" in error_text(r)
    r = await session.call_tool(
        "map_alias", write_args(phrasing="p", question_id="q_unknown", mapped_by="memory", confidence=0.5)
    )
    assert error_text(r).count("rejected: ") == 1


@with_session
async def test_invalid_enum_is_rejected_by_the_schema(session: HookedSession, settings: Settings) -> None:
    r = await session.call_tool("record_report", {"report": {"case": report_case(questions=[], outcome="great")}})
    assert r.is_error
    assert protocol_rows(settings) == []


@with_session
async def test_every_tool_round_trips(session: HookedSession) -> None:
    source = {"ref": "new:s1", "kind": "test", "location": "l", "trust": "high", "justification": "own test"}
    answer = {
        "step": 1,
        "source": "new:s1",
        "context_values": {},
        "content": "Use the reset link.",
        "verification": "self",
        "raw_capture_ids": [],
        "justification": "knowledge gained",
    }
    sections = {"questions": [report_question()], "sources": [source], "answers": [answer]}
    written = payload(await session.call_tool("record_report", {"report": {"case": report_case(), **sections}}))
    question_id, answer_id, case_id = written["questions"]["new:q1"], written["answers"][0]["id"], written["case"]

    alias = payload(
        await session.call_tool(
            "map_alias",
            write_args(phrasing="forgot password", question_id=question_id, mapped_by="memory", confidence=0.9),
        )
    )
    assert alias["id"]

    term = payload(
        await session.call_tool(
            "propose_term",
            write_args(source_term="PW", target_term="password", definition="secret", context="auth"),
        )
    )
    assert term["id"]

    found = payload(
        await session.call_tool(
            "search", {"question": "How do I reset the password?", "context": {}, "limit": 5, "categories": ["auth"]}
        )
    )
    assert any(item["id"] == answer_id for item in found["items"])

    assert payload(await session.call_tool("get", {"id": question_id}))["kind"] == "question"
    assert payload(await session.call_tool("get", {"id": answer_id}))["content"] == "Use the reset link."
    assert payload(await session.call_tool("get", {"id": case_id}))["task"] == "Find out how to reset the password"
    assert payload(await session.call_tool("get_raw_evidence", {"case_id": case_id}))["excerpts"] == []
    assert (
        payload(await session.call_tool("get_raw_evidence", {"capture_ids": ["x"], "max_chars": 10}))["excerpts"] == []
    )
    terms = payload(await session.call_tool("lookup_terms", {"text": "reset the PW"}))
    assert isinstance(terms["terms"], list)


async def test_actor_comes_from_the_server_and_tool_arguments_cannot_set_it(
    daemon: DaemonHandle, settings: Settings
) -> None:
    async with Client(server_for(daemon, actor="curator")) as client:
        s = HookedSession(client, daemon, actor="curator")
        await new_term(s)
        # unknown arguments are ignored by the schema and never reach the daemon ctx
        await s.call_tool("propose_term", write_args(**TERM, actor="human"))
    assert {row["actor"] for row in protocol_rows(settings)} == {"curator"}


@with_session
async def test_tool_use_id_meta_stamps_session_from_the_pre_report(
    session: HookedSession, daemon: DaemonHandle, settings: Settings
) -> None:
    DaemonClient(daemon.socket_path, 2.0).call(
        "report_tool_call",
        {"session_id": "s9", "tool": "mcp__silly_questions__propose_term", "phase": "pre", "tool_use_id": "toolu_1"}
        | {"agent_type": "memory"},
    )
    term_id = await new_term(session, **{META_KEY: "toolu_1"})
    assert [row["session_id"] for row in protocol_rows(settings, f"target_id = '{term_id}'")] == ["s9"]


@with_session
async def test_the_pre_report_session_wins_over_the_session_env(
    session: HookedSession, daemon: DaemonHandle, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "stale")
    DaemonClient(daemon.socket_path, 2.0).call(
        "report_tool_call",
        {
            "session_id": "fresh",
            "agent_type": "memory",
            "tool": "mcp__silly_questions__propose_term",
            "phase": "pre",
            "tool_use_id": "toolu_2",
        },
    )
    term_id = await new_term(session, **{META_KEY: "toolu_2"})
    assert [row["session_id"] for row in protocol_rows(settings, f"target_id = '{term_id}'")] == ["fresh"]


@with_session
async def test_a_write_without_a_usable_tool_use_id_meta_is_not_authorized(
    session: HookedSession, settings: Settings
) -> None:
    for meta in ({}, {META_KEY: 42}, {META_KEY: ""}):  # the adapter drops a malformed value
        result = await session.call_tool("propose_term", write_args(**TERM), meta)
        assert error_text(result).endswith("rejected: not authorized: no tool_use_id")
    assert protocol_rows(settings) == []


@with_session
async def test_session_env_is_forwarded_to_read_events(
    session: HookedSession, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "s5")
    await session.call_tool("search", {"question": "x", "context": {}, "limit": 3})
    conn = sqlite3.connect(settings.main_db)
    try:
        rows = conn.execute("select session_id from event where type = 'question_asked'").fetchall()
    finally:
        conn.close()
    assert rows == [("s5",)]


@pytest.mark.parametrize(
    ("env", "expected"),
    [
        ({"SQ_ACTOR": "memory"}, "memory"),
        ({"SQ_ACTOR": "curator"}, "curator"),
        ({"SQ_ACTOR": "root"}, None),
        ({}, None),
    ],
)
def test_actor_from_env(env: dict[str, str], expected: str | None) -> None:
    assert actor_from_env(env) == expected


def seed_transcript(daemon: DaemonHandle, tmp_path: Path, session_id: str) -> None:
    transcript = tmp_path / f"{session_id}.jsonl"
    transcript.write_text('{"text": "work done"}\n', encoding="utf-8")
    DaemonClient(daemon.socket_path, 2.0).call(
        "register_session", {"session_id": session_id, "transcript_path": str(transcript)}
    )


@with_session
async def test_get_session_evidence_uses_the_session_env(
    session: HookedSession, daemon: DaemonHandle, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed_transcript(daemon, tmp_path, "s7")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "s7")
    result = payload(await session.call_tool("get_session_evidence", {}))
    assert result["session_id"] == "s7" and len(result["capture_ids"]) == 1 and result["chars"] > 0
    excerpts = payload(await session.call_tool("get_raw_evidence", {"capture_ids": result["capture_ids"]}))
    assert "work done" in excerpts["excerpts"][0]["content"]
    paged = {"capture_ids": result["capture_ids"], "offset": 1}
    page = payload(await session.call_tool("get_raw_evidence", paged))
    assert page["excerpts"][0]["content"] == excerpts["excerpts"][0]["content"][1:]
    searched = {"capture_ids": result["capture_ids"], "contains": ["WORK", "nowhere"]}
    matches = payload(await session.call_tool("get_raw_evidence", searched))["matches"]
    assert [(m["contains"], m["hits"]) for m in matches] == [("WORK", 1), ("nowhere", 0)]


@with_session
async def test_get_session_evidence_forwards_the_tool_use_id_meta(
    session: HookedSession, daemon: DaemonHandle, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed_transcript(daemon, tmp_path, "fresh")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "stale")
    DaemonClient(daemon.socket_path, 2.0).call(
        "report_tool_call",
        {
            "session_id": "fresh",
            "tool": "mcp__silly_questions__get_session_evidence",
            "phase": "pre",
            "tool_use_id": "toolu_3",
        },
    )
    result = payload(await session.call_tool("get_session_evidence", {}, meta={META_KEY: "toolu_3"}))
    assert result["session_id"] == "fresh"
    # malformed meta is ignored and the environment session (unknown here) decides
    assert "invalid" in error_text(await session.call_tool("get_session_evidence", {}, meta={META_KEY: 42}))


@with_session
async def test_get_session_evidence_without_any_session_is_an_error(session: HookedSession) -> None:
    assert "invalid" in error_text(await session.call_tool("get_session_evidence", {}))


# ---- record_report ---------------------------------------------------------------------------------


def report_case(**changes: Any) -> dict[str, Any]:
    case = {
        "task": "Find out how to reset the password",
        "language": "de",
        "questions": [{"step": 1, "question": "new:q1", "asked": "How do I reset it?", "user_input": "Bitte lösen"}],
        "success_criterion": None,
        "verifiability": "logic",
        "outcome": "success",
        "verification": "self",
        "raw_capture_ids": [],
        "categories": ["auth"],
        "justification": "finished task",
    }
    return {**case, **changes}


def report_question(ref: str = "new:q1", **changes: Any) -> dict[str, Any]:
    question = {
        "ref": ref,
        "template": "How do I reset the password?",
        "categories": ["auth"],
        "volatile": False,
        "why_no_existing": "none exists",
        "justification": "asked in the task",
    }
    return {**question, **changes}


@with_session
async def test_record_report_writes_all_sections_in_one_call(session: HookedSession, settings: Settings) -> None:
    source = {"ref": "new:s1", "kind": "test", "location": "l", "trust": "high", "justification": "own test"}
    answer = {
        "step": 1,
        "source": "new:s1",
        "context_values": {},
        "content": "Ask the admin.",
        "verification": "self",
        "raw_capture_ids": [],
        "valid_from": "2026-01-01T00:00:00Z",
        "valid_to": "2027-01-01T00:00:00Z",
        "justification": "knowledge gained",
    }
    first_answer = {"sources": [source], "answers": [answer]}
    first = payload(
        await session.call_tool(
            "record_report", {"report": {"case": report_case(), "questions": [report_question()], **first_answer}}
        )
    )
    assert "warning" not in first
    result = payload(
        await session.call_tool(
            "record_report",
            {
                "report": {
                    "case": report_case(
                        questions=[{**report_case()["questions"][0], "question": first["questions"]["new:q1"]}],
                        follows=first["case"],
                    ),
                    "aliases": [
                        {
                            "phrasing": "forgot password",
                            "question": first["questions"]["new:q1"],
                            "confidence": 0.9,
                            "justification": "same question",
                        }
                    ],
                    "answers": [
                        {
                            **answer,
                            "source": first["sources"]["new:s1"],
                            "content": "Use the reset link.",
                            "supersedes": first["answers"][0]["id"],
                        }
                    ],
                    "hypotheses": [
                        {
                            "step": 1,
                            "statement": "The reset link works",
                            "context_values": {},
                            "outcome": "confirmed",
                            "raw_capture_ids": [],
                            "justification": "tested",
                        }
                    ],
                    "feedback": [{"item_id": first["case"], "helped": "yes", "verification": "self"}],
                }
            },
        )
    )
    assert "warning" not in result
    assert payload(await session.call_tool("get", {"id": result["case"]}))["follows"] == first["case"]
    written = [result["aliases"][0], result["case"], result["answers"][0]["id"], result["hypotheses"][0]]
    created = protocol_rows(settings, "operation = 'create'")
    assert [r["target_id"] for r in created][-4:] == written
    assert {(r["actor"], r["session_id"]) for r in created[-4:]} == {("memory", "s")}


@with_session
async def test_a_misspelt_report_field_is_refused_and_a_rejection_names_the_entry(
    session: HookedSession, settings: Settings
) -> None:
    wrong = await session.call_tool("record_report", {"report": {"case": report_case(folows="case_1", questions=[])}})
    assert "folows" in error_text(wrong)
    section = {"report": {"case": report_case(questions=[]), "hypothesis": []}}
    assert "hypothesis" in error_text(await session.call_tool("record_report", section))
    unused = {"report": {"case": report_case(questions=[]), "questions": [report_question()]}}
    assert "rejected: questions[0]: new question 'new:q1' is not used" in error_text(
        await session.call_tool("record_report", unused)
    )
    assert protocol_rows(settings) == []


LESSON = {
    "step": 1,
    "condition": "it rains",
    "content": "take an umbrella",
    "context_values": {},
    "base_rate": 0.5,
    "verification": "self",
    "raw_capture_ids": [],
    "justification": "seen in this task",
}
LESSON_EVIDENCE = {
    "lesson": "lesson_1",
    "stance": "supports",
    "began_at": "2026-01-01T00:00:00Z",
    "verification": "self",
    "raw_capture_ids": [],
    "justification": "tested in this task",
}


async def test_lesson_sections_are_only_sent_when_used_because_an_old_daemon_refuses_them() -> None:
    sent: list[dict[str, Any]] = []

    class Recorder(DaemonClient):
        def call(self, op: str, args: Mapping[str, Any], ctx: Mapping[str, Any] | None = None) -> Any:
            sent.append(dict(args))
            return {}

    async with Client(build_server(lambda: Recorder(Path("unused"), 1.0), actor="memory")) as s:
        for sections in ({}, {"lessons": [LESSON]}, {"lesson_evidence": [LESSON_EVIDENCE]}):
            result = await s.call_tool("record_report", {"report": {"case": report_case(), **sections}})
            assert not result.is_error, error_text(result)
    names = [{"lessons", "lesson_evidence"} & set(args) for args in sent]
    assert names == [set(), {"lessons"}, {"lesson_evidence"}]
    assert "answers" in sent[0]


@with_session
async def test_a_lesson_is_written_and_read_through_the_adapter(session: HookedSession) -> None:
    report = {"case": report_case(), "questions": [report_question()], "lessons": [LESSON]}
    written = payload(await session.call_tool("record_report", {"report": report}))
    lesson = payload(await session.call_tool("get", {"id": written["lessons"][0]}))
    assert (lesson["kind"], lesson["condition"], lesson["standing"]) == ("lesson", "it rains", "untested")


async def test_record_report_is_refused_without_an_actor(daemon: DaemonHandle) -> None:
    async with Client(server_for(daemon, actor=None)) as s:
        assert "no valid actor" in error_text(
            await s.call_tool("record_report", {"report": {"case": report_case(questions=[])}})
        )
