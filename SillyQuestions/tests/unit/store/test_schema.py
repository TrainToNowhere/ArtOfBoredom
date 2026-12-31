import sqlite3
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import cast

import pytest

from silly_questions.store import db
from silly_questions.store.db import SCHEMA_VERSION, VecTable, open_store, transaction, vec_knn, vec_upsert
from tests.helpers import (
    make_version_1_store,
    seed_basic,
    seed_case,
    seed_entry,
    seed_evidence,
    seed_lesson,
    seed_step,
)

T = "2026-01-01T00:00:00Z"


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    c = open_store(tmp_path / "memory.db", tmp_path / "quarantine.db", vector_dim=4)
    yield c
    c.close()


def _tables(conn: sqlite3.Connection, schema: str = "main") -> set[str]:
    return {r[0] for r in conn.execute(f"select name from {schema}.sqlite_master where type='table'")}


def _protocol(conn: sqlite3.Connection, pid: str = "p1", verb: str = "insert into") -> None:
    conn.execute(
        f"{verb} protocol(id, at, actor, operation, target_id, occasion, justification, run_kind) "
        f"values ('{pid}','{T}','memory','create','x','case:c1','because','real')"
    )


def _event(conn: sqlite3.Connection, verb: str = "insert into") -> None:
    conn.execute(f"{verb} event(id, at, type, run_kind) values ('e1','{T}','shown','real')")


def _raw(conn: sqlite3.Connection, verb: str = "insert into") -> None:
    conn.execute(
        f"{verb} raw_capture(id, session_id, kind, byte_start, byte_end, content, language, captured_at) "
        f"values ('r1','s','transcript',0,5,'hello','en','{T}')"
    )


def test_schema_and_version(conn: sqlite3.Connection) -> None:
    assert {
        "question", "alias", "memory_item", "answer", "task_case", "hypothesis", "lesson", "source",
        "category", "term", "protocol", "event", "raw_capture", "session", "task_family",
    } <= _tables(conn)  # fmt: skip
    assert {"answer", "memory_item"} <= _tables(conn, "q")
    assert conn.execute("pragma user_version").fetchone()[0] == SCHEMA_VERSION
    assert conn.execute("pragma journal_mode").fetchone()[0] == "delete"


def test_a_case_can_name_the_case_it_follows(conn: sqlite3.Connection) -> None:
    seed_case(conn, "c1", family_id="f1", task="first step")
    seed_case(conn, "c2", family_id="f2", task="second step", follows="c1")
    assert conn.execute("select follows from task_case where id = 'c2'").fetchone() == ("c1",)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("update task_case set follows = 'ghost' where id = 'c2'")


def test_a_version_1_store_is_migrated_and_keeps_its_cases(tmp_path: Path) -> None:
    make_version_1_store(tmp_path / "m.db", tmp_path / "q.db", vector_dim=4)
    conn = open_store(tmp_path / "m.db", tmp_path / "q.db", vector_dim=4)
    assert conn.execute("pragma user_version").fetchone()[0] == SCHEMA_VERSION == 4
    assert conn.execute("select id, follows from task_case").fetchall() == [("c1", None)]
    seed_case(conn, "c2", family_id="f1", task="continued", follows="c1")
    assert conn.execute("select asked, user_input from case_question").fetchall() == []
    assert conn.execute("select count(*) from case_solution").fetchone() == (0,)
    seed_lesson(conn, "l1", case_id="c1", question_id="q1")
    assert conn.execute("select id from fts_lesson where fts_lesson match 'rains'").fetchall() == [("l1",)]
    assert conn.execute("select id from fts_lesson where fts_lesson match 'umbrella'").fetchall() == [("l1",)]
    conn.close()


def test_a_version_3_store_keeps_all_its_rows(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    main, quarantine = tmp_path / "m.db", tmp_path / "q.db"
    make_version_1_store(main, quarantine, vector_dim=4)
    with monkeypatch.context() as patch:
        patch.setattr(db, "SCHEMA_VERSION", 3)
        old = open_store(main, quarantine, vector_dim=4)
    assert old.execute("pragma user_version").fetchone() == (3,)
    seed_entry(old, "a1", case_id="c1", question_id="q1", position=0)
    seed_entry(old, "a2", case_id="c1", question_id="q1", position=0, supersedes="a1")
    seed_step(old, "c1", "q1", 0)
    tables = _tables(old)
    before = {table: old.execute(f"select * from {table}").fetchall() for table in tables}
    old.close()
    conn = open_store(main, quarantine, vector_dim=4)
    assert conn.execute("pragma user_version").fetchone() == (SCHEMA_VERSION,)
    assert {table: conn.execute(f"select * from {table}").fetchall() for table in tables} == before
    assert conn.execute("pragma integrity_check").fetchall() == [("ok",)]
    assert conn.execute("pragma foreign_key_check").fetchall() == []
    conn.close()


def test_version_4_refuses_a_store_that_already_holds_lessons(tmp_path: Path) -> None:
    main, quarantine = tmp_path / "m.db", tmp_path / "q.db"
    make_version_1_store(main, quarantine, vector_dim=4)
    with closing(sqlite3.connect(main)) as conn, conn:
        conn.execute("insert into memory_item(id, kind, created_at) values ('l1','lesson',?)", (T,))
        conn.execute(
            "insert into lesson(id, kind, content, verification, recorded_at) values ('l1','x','y','self',?)", (T,)
        )
    with pytest.raises(sqlite3.IntegrityError):
        open_store(main, quarantine, vector_dim=4)
    with closing(sqlite3.connect(main)) as conn:
        assert conn.execute("pragma user_version").fetchone()[0] == 1


def test_reopen_is_idempotent(tmp_path: Path) -> None:
    first = open_store(tmp_path / "m.db", tmp_path / "q.db", vector_dim=4)
    seed_basic(first)
    first.close()
    second = open_store(tmp_path / "m.db", tmp_path / "q.db", vector_dim=4)
    assert second.execute("select count(*) from answer").fetchone()[0] == 1
    second.close()


def test_protocol_is_append_only(conn: sqlite3.Connection) -> None:
    _protocol(conn)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("update protocol set justification='changed' where id='p1'")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("delete from protocol where id='p1'")


def test_event_and_raw_capture_are_append_only(conn: sqlite3.Connection) -> None:
    _event(conn)
    _raw(conn)
    for stmt in (
        "update event set type='x'",
        "delete from event",
        "update raw_capture set content='x'",
        "delete from raw_capture",
    ):
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(stmt)


def test_insert_or_replace_cannot_bypass_append_only(conn: sqlite3.Connection) -> None:
    _protocol(conn)
    _event(conn)
    _raw(conn)
    for fn in (_protocol, _event, _raw):
        with pytest.raises(sqlite3.IntegrityError):
            fn(conn, verb="insert or replace into")
    assert conn.execute("select count(*) from protocol").fetchone()[0] == 1
    assert conn.execute("select count(*) from raw_capture").fetchone()[0] == 1
    assert conn.execute("select count(*) from event").fetchone()[0] == 1


def test_update_of_other_columns_is_blocked(conn: sqlite3.Connection) -> None:
    _protocol(conn)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("update protocol set run_kind='evaluation', occasion='z'")


def test_answer_content_is_immutable_but_status_may_change(conn: sqlite3.Connection) -> None:
    ids = seed_basic(conn)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("update answer set content='new' where id=?", (ids["answer"],))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("update answer set valid_to='2030-01-01T00:00:00Z' where id=?", (ids["answer"],))
    conn.execute(
        "update answer set status='invalidated', invalidated_at='2026-01-02T00:00:00Z' where id=?", (ids["answer"],)
    )
    assert conn.execute("select status from answer").fetchone()[0] == "invalidated"


def test_quarantine_answer_is_immutable(conn: sqlite3.Connection) -> None:
    conn.execute("insert into q.memory_item(id, kind, created_at) values ('qa','answer',?)", (T,))
    conn.execute(
        "insert into q.answer(id, question_id, content, verification, recorded_at) values ('qa','q1','text','none',?)",
        (T,),
    )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("update q.answer set content='new'")
    conn.execute("update q.answer set status='refuted'")


def test_hypothesis_and_lesson_are_immutable(conn: sqlite3.Connection) -> None:
    seed_basic(conn)
    seed_case(conn, "c1", family_id="f1", task="fix the login")
    conn.execute(
        "insert into hypothesis(id, case_id, question_id, statement, outcome, recorded_at) "
        "values ('h1','c1','q1','cache is stale','open',?)",
        (T,),
    )
    conn.execute("insert into memory_item(id, kind, created_at) values ('l1','lesson',?)", (T,))
    conn.execute(
        "insert into lesson(id, kind, content, verification, recorded_at) "
        "values ('l1','strategy','ask first','none',?)",
        (T,),
    )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("update hypothesis set outcome='refuted'")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("update hypothesis set position = 1")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("update lesson set content='changed'")


def test_knowledge_rows_cannot_be_deleted_or_replaced(conn: sqlite3.Connection) -> None:
    ids = seed_basic(conn)
    seed_case(conn, "c1", family_id="f1", task="fix the login")
    conn.execute(
        "insert into hypothesis(id, case_id, statement, outcome, recorded_at) values ('h1','c1','stale','open',?)",
        (T,),
    )
    conn.execute("insert into memory_item(id, kind, created_at) values ('l1','lesson',?)", (T,))
    conn.execute(
        "insert into lesson(id, kind, content, verification, recorded_at) values ('l1','strategy','ask','none',?)",
        (T,),
    )
    conn.execute("insert into q.memory_item(id, kind, created_at) values ('qa','answer',?)", (T,))
    conn.execute(
        "insert into q.answer(id, question_id, content, verification, recorded_at) values ('qa','q1','text','none',?)",
        (T,),
    )
    for stmt in ("delete from answer", "delete from q.answer", "delete from hypothesis", "delete from lesson"):
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(stmt)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "insert or replace into answer(id, question_id, content, verification, source_id, recorded_at) "
            "values (?, 'q1', 'overwritten', 'self', 's1', ?)",
            (ids["answer"], T),
        )
    assert conn.execute("select content from answer where id=?", (ids["answer"],)).fetchone()[0] != "overwritten"


@pytest.mark.parametrize(
    "change",
    [
        "question_id = 'q2'",
        "condition = 'it snows'",
        "base_rate = 0.1",
        "supersedes = 'l0'",
        "version = 2",
    ],
)
def test_a_lesson_may_only_change_its_status(conn: sqlite3.Connection, change: str) -> None:
    seed_case(conn, "c1", family_id="f1", task="t")
    seed_lesson(conn, "l1", case_id="c1", question_id="q1")
    conn.execute("insert into question(id, template, created_at) values ('q2','Other?',?)", (T,))
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        conn.execute(f"update lesson set {change}")
    conn.execute("update lesson set status = 'invalidated', invalidated_at = ?", (T,))


def test_origin_and_evidence_of_a_lesson_are_append_only(conn: sqlite3.Connection) -> None:
    for case_id in ("c1", "c2"):
        seed_case(conn, case_id, family_id="f1", task="t")
    seed_lesson(conn, "l1", case_id="c1", question_id="q1")
    seed_evidence(conn, "l1", "c2")
    for stmt in (
        "update lesson_evidence set stance = 'contradicts'",
        "delete from lesson_evidence",
        "insert or replace into lesson_evidence select lesson_id, case_id, 'contradicts', began_at, verification, "
        "recorded_at from lesson_evidence",
        "update lesson_origin set case_id = 'c2'",
        "delete from lesson_origin",
        "insert or replace into lesson_origin select * from lesson_origin",
    ):
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute(stmt)
    assert conn.execute("select stance from lesson_evidence").fetchall() == [("supports",)]


def test_foreign_keys_are_enforced(conn: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "insert into alias(id, phrasing, question_id, mapped_by, confidence, created_at) "
            "values ('al1','x','missing','exact',1.0,'2026-01-01T00:00:00Z')"
        )


def test_check_constraint_rejects_invalid_enum(conn: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("insert into source(id, kind, location, trust, retrieved_at) values ('s','k','l','bogus',?)", (T,))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "insert into protocol(id, at, actor, operation, target_id, occasion, justification, run_kind) "
            "values ('p','x','memory','create','t',NULL,'j','real')"
        )


def test_fts_rows_are_created_on_insert(conn: sqlite3.Connection) -> None:
    seed_basic(conn)
    conn.execute(
        "insert into alias(id, phrasing, question_id, mapped_by, confidence, created_at) "
        "values ('al1','forgot password','q1','exact',1.0,?)",
        (T,),
    )
    seed_case(conn, "c1", family_id="f1", task="reset password flow")
    for table in ("fts_question", "fts_alias", "fts_answer", "fts_case"):
        hits = conn.execute(f"select id from {table} where {table} match 'password' or {table} match 'reset'")
        assert hits.fetchall(), table


def test_transaction_commits(conn: sqlite3.Connection) -> None:
    with transaction(conn):
        conn.execute("insert into category(id, name, created_at) values ('k1','a',?)", (T,))
    assert not conn.in_transaction
    assert conn.execute("select count(*) from category").fetchone()[0] == 1


def test_nested_transaction_rolls_back_as_one(conn: sqlite3.Connection) -> None:
    with pytest.raises(RuntimeError), transaction(conn):
        conn.execute("insert into category(id, name, created_at) values ('k1','a','2026-01-01T00:00:00Z')")
        with transaction(conn):
            conn.execute("insert into category(id, name, created_at) values ('k2','b','2026-01-01T00:00:00Z')")
        raise RuntimeError("abort")
    assert conn.execute("select count(*) from category").fetchone()[0] == 0


def test_vector_knn_returns_nearest(conn: sqlite3.Connection) -> None:
    vec_upsert(conn, "vec_question", "q1", [1.0, 0.0, 0.0, 0.0])
    vec_upsert(conn, "vec_question", "q2", [0.0, 1.0, 0.0, 0.0])
    assert vec_knn(conn, "vec_question", [0.9, 0.1, 0.0, 0.0], k=1)[0][0] == "q1"


def test_vec_upsert_replaces_existing_key(conn: sqlite3.Connection) -> None:
    vec_upsert(conn, "vec_alias", "a", [1.0, 0.0, 0.0, 0.0])
    vec_upsert(conn, "vec_alias", "a", [0.0, 1.0, 0.0, 0.0])
    result = vec_knn(conn, "vec_alias", [0.0, 1.0, 0.0, 0.0], k=5)
    assert [key for key, _ in result] == ["a"]
    assert result[0][1] == pytest.approx(0.0, abs=1e-6)


def test_invalid_vec_table_is_rejected(conn: sqlite3.Connection) -> None:
    bad = cast(VecTable, "vec_question; drop table question")
    with pytest.raises(ValueError):
        vec_upsert(conn, bad, "k", [0.0] * 4)
    with pytest.raises(ValueError):
        vec_knn(conn, bad, [0.0] * 4, k=1)
