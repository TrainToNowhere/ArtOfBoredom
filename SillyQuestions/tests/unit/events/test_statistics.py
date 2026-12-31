import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from itertools import count
from pathlib import Path

import pytest

from silly_questions.events.recorder import EventRecorder
from silly_questions.events.statistics import Statistics, wilson_lower_bound, wilson_upper_bound
from silly_questions.store.db import open_store
from tests.helpers import seed_basic, seed_case, seed_entry, seed_lesson, seed_use

NOW = datetime(2026, 12, 22, tzinfo=UTC)
START = datetime(2026, 12, 1, tzinfo=UTC)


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


def test_wilson_upper_bound_mirrors_the_lower_bound() -> None:
    assert wilson_upper_bound(0, 0) == 1.0
    assert wilson_upper_bound(3, 10) == pytest.approx(1 - wilson_lower_bound(7, 10))
    assert wilson_upper_bound(3, 10, z=2.58) > wilson_upper_bound(3, 10)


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


def subtasks(conn: sqlite3.Connection, since: datetime = START) -> tuple[int, int, int, int, int]:
    s = stats(conn).subtasks(since=since)
    return s.cases, s.subtasks, s.needed_again, s.needed_elsewhere, s.answered_before


def two_cases(conn: sqlite3.Connection) -> None:
    seed_case(conn, "c1", family_id="f1", task="t1", recorded_at="2026-12-02T00:00:00Z")
    seed_case(conn, "c2", family_id="f2", task="t2", recorded_at="2026-12-03T00:00:00Z", follows="c1")


def test_a_question_with_a_new_entry_is_a_subtask(conn: sqlite3.Connection) -> None:
    two_cases(conn)
    seed_entry(conn, "a1", case_id="c1", question_id="q1")
    seed_entry(conn, "a2", case_id="c1", question_id="q1")  # two answers to one question: one subtask
    seed_entry(conn, "a3", case_id="c1", question_id="q2")
    assert subtasks(conn) == (1, 2, 0, 0, 0)  # c2 found nothing new and does not count


@pytest.mark.parametrize("used", ["a1", "a2"])
def test_a_subtask_is_needed_again_when_any_of_its_answers_is_used(conn: sqlite3.Connection, used: str) -> None:
    two_cases(conn)
    seed_entry(conn, "a1", case_id="c1", question_id="q1")
    seed_entry(conn, "a2", case_id="c1", question_id="q1")
    seed_use(conn, used, session_id="s2")
    assert subtasks(conn) == (1, 1, 1, 1, 0)


def test_every_step_with_a_new_entry_is_a_subtask_of_its_own(conn: sqlite3.Connection) -> None:
    two_cases(conn)
    for answer, position in (("x1", 0), ("x2", 0), ("y", 1)):  # the same question for ticket X and for ticket Y
        seed_entry(conn, answer, case_id="c1", question_id="q1", position=position)
    seed_use(conn, "y", session_id="s2")
    assert subtasks(conn) == (1, 2, 1, 1, 1)


def test_a_known_answer_of_a_step_is_no_subtask(conn: sqlite3.Connection) -> None:
    two_cases(conn)
    seed_entry(conn, "a1", case_id="c1", question_id="q1", position=0)
    conn.execute("insert into case_solution(case_id, position, item_id, new) values ('c1', 1, 'a1', 0)")
    assert subtasks(conn) == (1, 1, 0, 0, 0)


def test_looking_up_an_entry_is_no_subtask_but_shows_that_it_was_needed_again(conn: sqlite3.Connection) -> None:
    two_cases(conn)
    seed_entry(conn, "a1", case_id="c1", question_id="q1", session_id="s1")
    seed_entry(conn, "a2", case_id="c1", question_id="q2", session_id="s1")
    seed_use(conn, "a1", session_id="s1")
    assert subtasks(conn) == (1, 2, 1, 0, 0)
    seed_use(conn, "a1", session_id="s2")
    assert subtasks(conn) == (1, 2, 1, 1, 0)
    assert stats(conn).subtasks(since=START).rate == 0.5


def test_updating_an_entry_is_no_subtask_and_its_use_counts_for_the_first_entry(conn: sqlite3.Connection) -> None:
    two_cases(conn)
    seed_entry(conn, "a1", case_id="c1", question_id="q1")
    seed_entry(conn, "a2", case_id="c2", question_id="q1", supersedes="a1")
    seed_entry(conn, "a3", case_id="c2", question_id="q1", supersedes="a2")
    seed_use(conn, "a3", session_id="s2")
    assert subtasks(conn) == (1, 1, 1, 1, 0)


def test_a_new_entry_for_a_known_question_is_a_subtask_of_its_own(conn: sqlite3.Connection) -> None:
    two_cases(conn)
    seed_entry(conn, "a1", case_id="c1", question_id="q1")  # "Is ticket X implemented?"
    seed_entry(conn, "a2", case_id="c2", question_id="q1")  # the same for ticket Y
    assert subtasks(conn) == (2, 2, 0, 0, 1)
    assert subtasks(conn, since=datetime(2026, 12, 3, tzinfo=UTC)) == (1, 1, 0, 0, 1)  # c1 is before the start


def test_evaluation_runs_do_not_count(conn: sqlite3.Connection) -> None:
    two_cases(conn)
    seed_case(conn, "ev", family_id="f3", task="t3", run_kind="evaluation")
    seed_entry(conn, "a1", case_id="c1", question_id="q1")
    seed_entry(conn, "a2", case_id="ev", question_id="q2", run_kind="evaluation")
    seed_use(conn, "a1", session_id="s2", run_kind="evaluation")
    assert subtasks(conn) == (1, 1, 0, 0, 0)


def test_no_subtasks(conn: sqlite3.Connection) -> None:
    assert subtasks(conn) == (0, 0, 0, 0, 0) and stats(conn).subtasks(since=START).rate == 0.0


def test_a_lesson_counts_like_an_answer(conn: sqlite3.Connection) -> None:
    seed_case(conn, "c1", family_id="f1", task="t")
    seed_entry(conn, "a1", case_id="c1", question_id="q1", position=0)
    seed_lesson(conn, "l1", case_id="c1", question_id="q1", position=0)  # same step: one subtask
    seed_lesson(conn, "l2", case_id="c1", question_id="q2", position=1)
    seed_case(conn, "c2", family_id="f2", task="u")
    seed_lesson(conn, "l3", case_id="c2", question_id="q2", supersedes="l2")  # an update, no subtask
    seed_use(conn, "l3", session_id="s2")
    s = stats(conn).subtasks(since=datetime(2025, 1, 1, tzinfo=UTC))
    assert (s.cases, s.subtasks, s.needed_again, s.needed_elsewhere, s.answered_before) == (1, 2, 1, 1, 0)


def test_a_category_name_ignores_case_in_every_alphabet(conn: sqlite3.Connection) -> None:
    conn.execute("insert into category(id, name, created_at) values ('k1','Börse','2026-01-01T00:00:00Z')")
    seed_case(conn, "c1", family_id="f1", task="t")
    seed_lesson(conn, "l1", case_id="c1", question_id="q1")
    conn.execute("insert into item_category(item_id, category_id) values ('c1','k1')")
    since = datetime(2025, 1, 1, tzinfo=UTC)
    assert stats(conn).subtasks(since=since, category="BÖRSE").subtasks == 1
    assert stats(conn).subtasks(since=since, category="BÖRSE", exclude=True).subtasks == 0
    assert stats(conn).subtasks(since=since, category="unknown").subtasks == 0
    assert stats(conn).subtasks(since=since, category="unknown", exclude=True).subtasks == 1


def test_a_category_and_the_rest_add_up_to_the_total(conn: sqlite3.Connection) -> None:
    conn.execute("insert into category(id, name, created_at) values ('k1','Trading','2026-01-01T00:00:00Z')")
    conn.execute("insert into category(id, name, created_at) values ('k2','other','2026-01-01T00:00:00Z')")
    for number, categories in ((1, ("k1", "k2")), (2, ("k1",)), (3, ("k2",)), (4, ())):
        seed_case(conn, f"c{number}", family_id=f"f{number}", task="t")
        seed_lesson(conn, f"l{number}", case_id=f"c{number}", question_id=f"q{number}")
        for category in categories:
            conn.execute("insert into item_category(item_id, category_id) values (?,?)", (f"c{number}", category))
    seed_use(conn, "l1", session_id="s2")
    since = datetime(2025, 1, 1, tzinfo=UTC)
    total = stats(conn).subtasks(since=since)
    trading = stats(conn).subtasks(since=since, category="trading")
    rest = stats(conn).subtasks(since=since, category="trading", exclude=True)
    assert (total.subtasks, trading.subtasks, rest.subtasks) == (4, 2, 2)
    assert (total.cases, trading.cases, rest.cases) == (4, 2, 2)
    assert (total.needed_again, trading.needed_again, rest.needed_again) == (1, 1, 0)
