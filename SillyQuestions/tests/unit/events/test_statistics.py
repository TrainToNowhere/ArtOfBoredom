import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from itertools import count
from pathlib import Path

import pytest

from silly_questions.events.recorder import EventRecorder
from silly_questions.events.statistics import Statistics, wilson_lower_bound
from silly_questions.store.db import open_store
from tests.helpers import seed_basic, seed_case

NOW = datetime(2026, 12, 22, tzinfo=UTC)


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    c = open_store(tmp_path / "m.db", tmp_path / "q.db", vector_dim=4)
    yield c
    c.close()


_IDS = count()


def recorder(conn: sqlite3.Connection, at: datetime = NOW) -> EventRecorder:
    return EventRecorder(conn, clock=lambda: at, new_id=lambda p: f"{p}{next(_IDS)}")


def stats(conn: sqlite3.Connection) -> Statistics:
    return Statistics(conn, clock=lambda: NOW)


def test_wilson_lower_bound_penalises_small_samples() -> None:
    assert wilson_lower_bound(0, 0) == 0.0
    assert wilson_lower_bound(1, 1) < wilson_lower_bound(45, 50)


def test_evaluation_events_are_kept_apart(conn: sqlite3.Connection) -> None:
    ids = seed_basic(conn)
    rec = recorder(conn)
    rec.record("returned", item_id=ids["answer"], run_kind="evaluation")
    rec.record("returned", item_id=ids["answer"])
    st = stats(conn)
    assert st.item_stats(ids["answer"]).returned == 1
    assert st.item_stats(ids["answer"], run_kind="evaluation").returned == 1


def test_feedback_is_counted_per_verification(conn: sqlite3.Connection) -> None:
    ids = seed_basic(conn)
    rec = recorder(conn)
    rec.record("feedback", item_id=ids["answer"], payload={"helped": "yes", "verification": "logic"})
    rec.record("feedback", item_id=ids["answer"], payload={"helped": "yes", "verification": "self"})
    rec.record("feedback", item_id=ids["answer"], payload={"helped": "no", "verification": "self"})
    rec.record("feedback", item_id=ids["answer"], payload={"helped": "neutral", "verification": "self"})
    s = stats(conn).item_stats(ids["answer"])
    assert dict(s.helped) == {"logic": 1, "self": 1} and dict(s.harmed) == {"self": 1}


def test_exposures_count_hint_and_returned(conn: sqlite3.Connection) -> None:
    ids = seed_basic(conn)
    rec = recorder(conn)
    rec.record("shown_in_hint", item_id=ids["answer"])
    rec.record("returned", item_id=ids["answer"])
    rec.record("candidate", item_id=ids["answer"])
    rec.record("scored", item_id=ids["answer"])
    s = stats(conn).item_stats(ids["answer"])
    assert (s.exposures, s.retrieved, s.returned, s.used) == (2, 1, 1, 0)


def test_empty_item_stats(conn: sqlite3.Connection) -> None:
    s = stats(conn).item_stats("nothing")
    assert (s.retrieved, s.exposures, s.returned, s.used) == (0, 0, 0, 0)
    assert dict(s.helped) == dict(s.harmed) == dict(s.confirmed) == dict(s.refuted) == {}
    assert s.last_used_at is None and s.last_confirmed_at is None


def test_confirmed_refuted_keys_and_timestamps(conn: sqlite3.Connection) -> None:
    ids = seed_basic(conn)
    item = ids["answer"]
    day = timedelta(days=1)
    recorder(conn, NOW - 3 * day).record("confirmed", item_id=item, payload={"verification": "logic"})
    recorder(conn, NOW - day).record("confirmed", item_id=item)
    recorder(conn, NOW - 2 * day).record("confirmed", item_id=item, payload={"verification": "logic"})
    recorder(conn, NOW - day).record("refuted", item_id=item, payload={"verification": "human"})
    recorder(conn, NOW - 5 * day).record("used", item_id=item)
    recorder(conn, NOW - 4 * day).record("used", item_id=item)
    s = stats(conn).item_stats(item)
    assert dict(s.confirmed) == {"logic": 2, "unknown": 1}
    assert dict(s.refuted) == {"human": 1}
    assert s.used == 2
    assert s.last_used_at == NOW - 4 * day
    assert s.last_confirmed_at == NOW - day
    assert s.last_used_at is not None and s.last_used_at.tzinfo is not None


def test_window_days_restricts_item_events(conn: sqlite3.Connection) -> None:
    ids = seed_basic(conn)
    item = ids["answer"]
    recorder(conn, NOW - timedelta(days=40)).record("returned", item_id=item)
    recorder(conn, NOW - timedelta(days=10)).record("returned", item_id=item)
    st = stats(conn)
    assert st.item_stats(item).returned == 2
    assert st.item_stats(item, window_days=30).returned == 1
    assert st.item_stats(item, window_days=5).returned == 0


def test_question_stats_follow_merge(conn: sqlite3.Connection) -> None:
    ids = seed_basic(conn)
    conn.execute(
        "insert into question(id, template, params_schema_json, volatile, status, merged_into, created_at) "
        "values ('q2','Old {x}?','{}',0,'merged',?, '2026-01-01T00:00:00Z')",
        (ids["question"],),
    )
    rec = recorder(conn)
    rec.record("question_asked", question_id=ids["question"])
    rec.record("question_asked", question_id="q2")
    assert stats(conn).question_stats(ids["question"]).asked_total == 2
    assert stats(conn).question_stats("q2").asked_total == 1


def test_question_stats_windows_aliases_corrections(conn: sqlite3.Connection) -> None:
    ids = seed_basic(conn)
    q = ids["question"]
    conn.execute(
        "insert into question(id, template, status, merged_into, created_at) "
        "values ('q2','Old?','merged',?, '2026-01-01T00:00:00Z')",
        (q,),
    )
    for alias_id, phrasing, owner in (("al1", "reset pw", q), ("al2", "forgot password", q), ("al3", "pw lost", "q2")):
        conn.execute(
            "insert into alias(id, phrasing, question_id, mapped_by, confidence, created_at) "
            "values (?,?,?,'exact',1.0,'2026-01-01T00:00:00Z')",
            (alias_id, phrasing, owner),
        )
    recorder(conn, NOW - timedelta(days=60)).record("question_asked", question_id=q)
    recorder(conn, NOW - timedelta(days=3)).record("question_asked", question_id=q)
    recorder(conn, NOW - timedelta(days=1)).record("question_asked", question_id="q2")
    recorder(conn).record("question_asked", question_id=q, run_kind="evaluation")
    recorder(conn).record("mapping_corrected", question_id=q)
    recorder(conn).record("mapping_corrected", question_id="q2")
    recorder(conn).record("mapping_corrected", question_id=q, run_kind="evaluation")
    s = stats(conn).question_stats(q)
    assert (s.asked_total, s.asked_30d, s.distinct_phrasings, s.mapping_corrections) == (3, 2, 3, 2)
    e = stats(conn).question_stats(q, run_kind="evaluation")
    assert (e.asked_total, e.asked_30d, e.mapping_corrections) == (1, 1, 1)


def test_question_stats_empty(conn: sqlite3.Connection) -> None:
    s = stats(conn).question_stats("none")
    assert (s.asked_total, s.asked_30d, s.distinct_phrasings, s.mapping_corrections) == (0, 0, 0, 0)


def test_repetition_rate(conn: sqlite3.Connection) -> None:
    seed_case(conn, "c1", family_id="f1", task="t1")
    seed_case(conn, "c2", family_id="f1", task="t1 again")
    seed_case(conn, "c3", family_id="f2", task="other")
    seed_case(conn, "c4", family_id="f3", task="eval", run_kind="evaluation")
    r = stats(conn).repetition_rate()
    assert (r.cases, r.tasks, r.recurring_tasks) == (3, 3, 2) and abs(r.rate - 2 / 3) < 1e-9
    e = stats(conn).repetition_rate(run_kind="evaluation")
    assert (e.cases, e.tasks, e.recurring_tasks, e.rate) == (1, 1, 0, 0.0)


def test_a_chain_of_follow_ups_is_one_task_that_does_not_recur_with_itself(conn: sqlite3.Connection) -> None:
    seed_case(conn, "c1", family_id="f1", task="step 1")
    seed_case(conn, "c2", family_id="f1", task="step 2", follows="c1")
    seed_case(conn, "c3", family_id="f2", task="step 3", follows="c2")
    seed_case(conn, "c4", family_id="f2", task="another branch of step 1", follows="c1")
    r = stats(conn).repetition_rate()
    assert (r.cases, r.tasks, r.recurring_tasks, r.rate) == (4, 1, 0, 0.0)


def test_a_chain_recurs_when_another_task_shares_a_family_with_any_of_its_cases(conn: sqlite3.Connection) -> None:
    seed_case(conn, "c1", family_id="f1", task="step 1")
    seed_case(conn, "c2", family_id="f2", task="step 2", follows="c1")
    seed_case(conn, "c3", family_id="f2", task="a later, similar task")
    seed_case(conn, "c4", family_id="f3", task="unrelated")
    r = stats(conn).repetition_rate()
    assert (r.cases, r.tasks, r.recurring_tasks) == (4, 3, 2) and abs(r.rate - 2 / 3) < 1e-9


def test_family_mixing_run_kinds_does_not_recur(conn: sqlite3.Connection) -> None:
    seed_case(conn, "c1", family_id="f1", task="t1")
    seed_case(conn, "c2", family_id="f1", task="t1 eval", run_kind="evaluation")
    assert stats(conn).repetition_rate().recurring_tasks == 0


def test_repetition_rate_empty(conn: sqlite3.Connection) -> None:
    r = stats(conn).repetition_rate()
    assert (r.cases, r.tasks, r.recurring_tasks, r.rate) == (0, 0, 0, 0.0)
