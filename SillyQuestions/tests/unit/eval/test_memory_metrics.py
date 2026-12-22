import sqlite3
from pathlib import Path

from silly_questions.eval.memory_metrics import collect_memory_metrics
from tests.unit.eval.rundirs import answer, event, make_run, protocol, record, task

ORIGINAL, VARIANT = task("o1", language="en"), task("v1", variant_of="o1", language="de")
SESSIONS = {"o1": ["s-o"], "v1": ["s-v"]}
NOW = "2026-01-01T00:00:00Z"


def seed(conn: sqlite3.Connection) -> None:
    answer(conn, "s-o", "a1", "alpha")
    event(conn, "shown_in_hint", "s-v", "a1")
    event(conn, "shown_in_hint", "s-v", "a1")  # one session counts once
    event(conn, "hint_followed", "s-v", "a1")
    event(conn, "shown_in_hint", "s-other", "a1")  # shown, never followed
    event(conn, "returned", "s-v", "a1")
    event(conn, "hint_followed", "s-real", "a1", run_kind="real")  # real events are ignored
    conn.execute("insert into task_family(id, created_at) values ('f1', ?)", (NOW,))
    for index, criterion_set_at in enumerate((NOW, None)):
        conn.execute(f"insert into memory_item(id, kind, created_at) values ('c{index}','case','{NOW}')")
        conn.execute(
            "insert into task_case(id, task, language, criterion_set_at, verifiability, outcome, verification, "
            "family_id, run_kind, recorded_at) values (?,'t','en',?,'logic','success','self','f1','evaluation',?)",
            (f"c{index}", criterion_set_at, NOW),
        )
    for qid, template in (("q1", "How do I rotate the key?"), ("q2", " how do i ROTATE the key? "), ("q3", "Other")):
        conn.execute("insert into question(id, template, created_at) values (?,?,?)", (qid, template, NOW))
        protocol(conn, "s-o", qid)
    conn.execute("insert into question(id, template, created_at) values ('q4','not created in evaluation',?)", (NOW,))


def test_metrics_from_the_event_and_write_tables(tmp_path: Path) -> None:
    make_run(tmp_path, "B", 1, sessions=SESSIONS, records=[record("o1", "B", 1, True)], seed=seed)
    make_run(tmp_path, "C", 1, sessions=SESSIONS, records=[record("o1", "C", 1, True)])  # nothing happened in C
    metrics = collect_memory_metrics(tmp_path, [ORIGINAL, VARIANT])
    assert metrics == {
        "B.hint_follow_up_rate": 0.5,  # 1 of 2 sessions that saw a hint followed it
        "B.criterion_before_solving_share": 0.5,
        "B.duplicate_question_rate": 2 / 3,  # q1 and q2 duplicate each other, q3 does not
        "B.hit_quality_de": 1.0,  # the German variant retrieved the item written in the original's session
        "C.hit_quality_de": 0.0,
    }


def test_metrics_without_runs_are_empty(tmp_path: Path) -> None:
    assert collect_memory_metrics(tmp_path, [ORIGINAL, VARIANT]) == {}
