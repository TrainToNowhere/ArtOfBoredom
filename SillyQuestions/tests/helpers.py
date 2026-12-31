"""Shared test helpers."""

import sqlite3
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import sqlite_vec  # type: ignore[import-untyped]

import silly_questions.store
from silly_questions.daemon.client import DaemonClient
from silly_questions.daemon.operations import new_id
from silly_questions.store.db import open_store
from silly_questions.store.types import Trust, Verification
from silly_questions.write.service import RecordResult, WriteContext, WriteService

NOW = "2026-01-01T00:00:00Z"
HOOKED_ACTORS = frozenset({"memory", "curator"})
SCHEMA_DIR = Path(silly_questions.store.__file__).parent


class HookedClient(DaemonClient):
    """Daemon client that plays the PreToolUse hook for writes, for tests that are not about write authorization.

    Before a write as ``memory`` or ``curator`` whose ``ctx`` has no ``tool_use_id``, it sends the ``pre`` report the
    hook would send (``agent_type`` = actor, session from ``ctx`` or ``session_id``) and passes the report's id.
    """

    def __init__(self, socket_path: Path, timeout_s: float = 2.0, *, session_id: str = "hooked") -> None:
        super().__init__(socket_path, timeout_s)
        self._session_id = session_id

    def call(self, op: str, args: Mapping[str, Any], ctx: Mapping[str, Any] | None = None) -> Any:
        if ctx is not None and ctx.get("actor") in HOOKED_ACTORS and "tool_use_id" not in ctx:
            tool_use_id = f"toolu_{uuid.uuid4().hex}"
            report = {
                "session_id": ctx.get("session_id", self._session_id),
                "agent_type": ctx["actor"],
                "tool": f"mcp__silly_questions__{op}",
                "phase": "pre",
                "tool_use_id": tool_use_id,
            }
            super().call("report_tool_call", report)
            ctx = {**ctx, "tool_use_id": tool_use_id}
        return super().call(op, args, ctx)


def write_answer(
    data_dir: Path,
    question_id: str,
    content: str,
    *,
    verification: Verification = "self",
    trust: Trust = "high",
    evidence: Sequence[str] = (),
) -> tuple[str, RecordResult]:
    """Write a source and an answer directly into the store of a daemon, without the case a report would add."""
    conn = open_store(data_dir / "memory.db", data_dir / "quarantine.db", vector_dim=8)
    try:
        service = WriteService(conn, clock=lambda: datetime.now(UTC), new_id=new_id)
        ctx = WriteContext("memory", "seed", "memory", "session:current", "test data")
        source = service.create_source(ctx, kind="own_execution", location="run 1", trust=trust)
        answer = service.record_answer(
            replace(ctx, evidence=(source, *evidence)),
            question_id=question_id,
            context_values={},
            content=content,
            verification=verification,
            source_id=source,
            valid_from=datetime(2026, 1, 1, tzinfo=UTC),
        )
        return source, answer
    finally:
        conn.close()


def seed_basic(conn: sqlite3.Connection) -> dict[str, str]:
    """Insert source s1, question q1 and answer a1 (with its memory_item row)."""
    conn.execute(
        "insert into source(id, kind, location, trust, retrieved_at) values ('s1','test','loc','high',?)", (NOW,)
    )
    conn.execute(
        "insert into question(id, template, created_at) values ('q1','How do I reset the password?',?)", (NOW,)
    )
    conn.execute("insert into memory_item(id, kind, created_at) values ('a1','answer',?)", (NOW,))
    conn.execute(
        "insert into answer(id, question_id, content, verification, source_id, recorded_at) "
        "values ('a1','q1','Use the reset link.','self','s1',?)",
        (NOW,),
    )
    return {"source": "s1", "question": "q1", "answer": "a1"}


def seed_case(
    conn: sqlite3.Connection,
    case_id: str,
    *,
    family_id: str,
    task: str,
    run_kind: str = "real",
    follows: str | None = None,
    recorded_at: str = NOW,
) -> None:
    """Create the task family if missing, then a memory_item and task_case row (``follows``: the case it continues)."""
    conn.execute("insert or ignore into task_family(id, created_at) values (?,?)", (family_id, NOW))
    conn.execute("insert into memory_item(id, kind, created_at) values (?,'case',?)", (case_id, NOW))
    conn.execute(
        "insert into task_case(id, task, language, success_criterion, criterion_set_at, verifiability, outcome, "
        "verification, family_id, run_kind, recorded_at) values (?,?,'en','it works',?,'human','open','none',?,?,?)",
        (case_id, task, NOW, family_id, run_kind, recorded_at),
    )
    if follows is not None:
        conn.execute("update task_case set follows = ? where id = ?", (follows, case_id))


def seed_entry(
    conn: sqlite3.Connection,
    answer_id: str,
    *,
    case_id: str,
    question_id: str,
    session_id: str = "s1",
    supersedes: str | None = None,
    run_kind: str = "real",
    context_json: str = "{}",
    position: int | None = None,
) -> None:
    """Create the question if missing, then an answer and its protocol rows as a report for ``case_id`` writes them.

    ``position`` is the step of the case that the answer solved; ``None`` as before schema version 3."""
    conn.execute(
        "insert or ignore into question(id, template, created_at) values (?,?,?)",
        (question_id, f"Question {question_id}?", NOW),
    )
    conn.execute("insert into memory_item(id, kind, created_at) values (?,'answer',?)", (answer_id, NOW))
    conn.execute(
        "insert into answer(id, question_id, context_json, content, verification, recorded_at, supersedes) "
        "values (?,?,?,'found','self',?,?)",
        (answer_id, question_id, context_json, NOW, supersedes),
    )
    if position is not None:
        conn.execute(
            "insert into case_solution(case_id, position, item_id, new) values (?,?,?,1)",
            (case_id, position, answer_id),
        )
    rows = [("create", answer_id)]
    if supersedes is not None:
        conn.execute("update answer set status = 'invalidated', invalidated_at = ? where id = ?", (NOW, supersedes))
        rows.append(("invalidate", supersedes))
    for operation, target_id in rows:
        conn.execute(
            "insert into protocol(id, at, actor, session_id, operation, target_id, occasion, justification, run_kind) "
            "values (?,?,'memory',?,?,?,?,'test data',?)",
            (new_id("proto"), NOW, session_id, operation, target_id, f"case:{case_id}", run_kind),
        )


def seed_lesson(
    conn: sqlite3.Connection,
    lesson_id: str,
    *,
    case_id: str,
    question_id: str,
    session_id: str = "s1",
    supersedes: str | None = None,
    position: int = 0,
    base_rate: float = 0.5,
    run_kind: str = "real",
) -> None:
    """Create the question if missing, then a lesson, its origin and its protocol row as a report writes them."""
    conn.execute(
        "insert or ignore into question(id, template, created_at) values (?,?,?)",
        (question_id, f"Question {question_id}?", NOW),
    )
    conn.execute("insert into memory_item(id, kind, created_at) values (?,'lesson',?)", (lesson_id, NOW))
    conn.execute(
        "insert into lesson(id, kind, question_id, condition, content, applies_to_json, verification, recorded_at, "
        "base_rate, supersedes) values (?,'rule',?,'it rains','take an umbrella','{}','self',?,?,?)",
        (lesson_id, question_id, NOW, base_rate, supersedes),
    )
    if supersedes is not None:
        conn.execute("update lesson set status = 'invalidated', invalidated_at = ? where id = ?", (NOW, supersedes))
    conn.execute("insert into lesson_origin(lesson_id, case_id) values (?,?)", (lesson_id, case_id))
    conn.execute(
        "insert into case_solution(case_id, position, item_id, new) values (?,?,?,1)", (case_id, position, lesson_id)
    )
    conn.execute(
        "insert into protocol(id, at, actor, session_id, operation, target_id, occasion, justification, run_kind) "
        "values (?,?,'memory',?,'create',?,?,'test data',?)",
        (new_id("proto"), NOW, session_id, lesson_id, f"case:{case_id}", run_kind),
    )


def seed_evidence(
    conn: sqlite3.Connection, lesson_id: str, case_id: str, *, stance: str = "supports", verification: str = "logic"
) -> None:
    """Record what an existing case showed about the lesson."""
    conn.execute(
        "insert into lesson_evidence(lesson_id, case_id, stance, began_at, verification, recorded_at) "
        "values (?,?,?,?,?,?)",
        (lesson_id, case_id, stance, NOW, verification, NOW),
    )


def seed_step(
    conn: sqlite3.Connection, case_id: str, question_id: str, position: int, *, parent: str | None = None
) -> None:
    """Add an existing question to the case as before schema version 3: without origin and solutions."""
    conn.execute(
        "insert into case_question(case_id, question_id, parent_question_id, position) values (?,?,?,?)",
        (case_id, question_id, parent, position),
    )


def seed_use(conn: sqlite3.Connection, item_id: str, *, session_id: str, run_kind: str = "real") -> None:
    """Record that a report of ``session_id`` named the item as used."""
    conn.execute(
        "insert into event(id, at, type, session_id, item_id, run_kind) values (?,?,'used',?,?,?)",
        (new_id("event"), NOW, session_id, item_id, run_kind),
    )


def make_version_1_store(main_path: Path, quarantine_path: Path, *, vector_dim: int) -> None:
    """Create a store as schema version 1 left it (before ``task_case.follows``), with one case ``c1``."""
    conn = sqlite3.connect(main_path, isolation_level=None)
    conn.enable_load_extension(True)
    sqlite_vec.load(conn)
    conn.enable_load_extension(False)
    conn.execute("attach database ? as q", (str(quarantine_path),))
    script = (SCHEMA_DIR / "schema.sql").read_text(encoding="utf-8").replace("{VECTOR_DIM}", str(vector_dim))
    conn.executescript(f"begin immediate;\n{script}\npragma user_version = 1;\ncommit;")
    seed_case(conn, "c1", family_id="f1", task="a task recorded before version 2")
    conn.close()
