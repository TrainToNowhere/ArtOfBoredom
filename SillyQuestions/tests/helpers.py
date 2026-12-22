"""Shared test helpers."""

import sqlite3
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from silly_questions.daemon.client import DaemonClient

NOW = "2026-01-01T00:00:00Z"
HOOKED_ACTORS = frozenset({"memory", "curator"})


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


def seed_case(conn: sqlite3.Connection, case_id: str, *, family_id: str, task: str, run_kind: str = "real") -> None:
    """Create the task family if missing, then a memory_item and task_case row."""
    conn.execute("insert or ignore into task_family(id, created_at) values (?,?)", (family_id, NOW))
    conn.execute("insert into memory_item(id, kind, created_at) values (?,'case',?)", (case_id, NOW))
    conn.execute(
        "insert into task_case(id, task, language, success_criterion, criterion_set_at, verifiability, outcome, "
        "verification, family_id, run_kind, recorded_at) values (?,?,'en','it works',?,'human','open','none',?,?,?)",
        (case_id, task, NOW, family_id, run_kind, NOW),
    )
