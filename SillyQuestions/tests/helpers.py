"""Shared test helpers."""

import sqlite3

NOW = "2026-01-01T00:00:00Z"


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
