"""Helpers that build run directories like ``run_arm`` leaves them (store, ``run.json``) for funnel and report tests."""

import json
import sqlite3
from collections.abc import Callable, Sequence
from dataclasses import asdict
from pathlib import Path

from silly_questions.eval.runner import RunRecord
from silly_questions.eval.tasks import EvalTask
from silly_questions.store.db import open_store
from tests.helpers import NOW


def task(
    task_id: str, *, variant_of: str | None = None, language: str = "en", verifiability: str = "logic"
) -> EvalTask:
    return EvalTask(
        id=task_id,
        family=f"fam-{variant_of or task_id}",
        variant_of=variant_of,
        language=language,  # type: ignore[arg-type]
        domain="d",
        prompt="p",
        verifiability=verifiability,  # type: ignore[arg-type]
        checker=None,
        workspace=None,
        solution=None,
        reference_message="",
        knowledge="the fact",
        knowledge_markers=("Alpha Rule", "beta"),
    )


def record(task_id: str, arm: str, run: int, success: bool | None, *, attempt: int = 1, tokens: int = 10) -> RunRecord:
    return RunRecord(
        task_id=task_id,
        arm=arm,  # type: ignore[arg-type]
        run=run,
        attempt=attempt,
        success=success,
        input_tokens=tokens,
        output_tokens=0,
        cost_usd=0.01,
        duration_s=1.0,
        checker_detail="",
    )


def make_run(
    out: Path,
    arm: str,
    run: int,
    *,
    sessions: dict[str, list[str]],
    records: Sequence[RunRecord],
    seed: Callable[[sqlite3.Connection], None] = lambda conn: None,
) -> Path:
    run_dir = out / arm / f"run-{run}"
    data = run_dir / "data"
    data.mkdir(parents=True)
    conn = open_store(data / "memory.db", data / "quarantine.db", vector_dim=4)
    seed(conn)
    conn.close()
    (run_dir / "run.json").write_text(
        json.dumps({"arm": arm, "run": run, "sessions": sessions, "records": [asdict(r) for r in records]})
    )
    return run_dir


def protocol(conn: sqlite3.Connection, session: str, target: str, *, operation: str = "create") -> None:
    conn.execute(
        "insert into protocol(id, at, actor, session_id, operation, target_id, occasion, justification, run_kind) "
        "values (?,?,?,?,?,?,?,?,?)",
        (f"p-{session}-{target}", NOW, "memory", session, operation, target, "session:current", "test", "evaluation"),
    )


def answer(conn: sqlite3.Connection, session: str, answer_id: str, content: str, *, quarantined: bool = False) -> None:
    schema = "q." if quarantined else ""
    conn.execute(f"insert into {schema}memory_item(id, kind, created_at) values (?,'answer',?)", (answer_id, NOW))
    conn.execute(
        f"insert into {schema}answer(id, question_id, content, verification, recorded_at) values (?,?,?,?,?)",
        (answer_id, "q1", content, "self", NOW),
    )
    protocol(conn, session, answer_id)


def event(
    conn: sqlite3.Connection, kind: str, session: str, item: str | None = None, *, run_kind: str = "evaluation"
) -> None:
    count = conn.execute("select count(*) from event").fetchone()[0]
    conn.execute(
        "insert into event(id, at, type, session_id, item_id, run_kind) values (?,?,?,?,?,?)",
        (f"ev{count}", NOW, kind, session, item, run_kind),
    )
