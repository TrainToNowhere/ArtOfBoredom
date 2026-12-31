import sqlite3
from pathlib import Path

from silly_questions.eval.funnel import FunnelRow, funnel, funnel_rates
from tests.unit.eval.rundirs import answer, event, make_run, protocol, record, task

ORIGINAL, VARIANT = task("o1", language="en"), task("v1", variant_of="o1", language="de")
OTHER = task("human1", verifiability="human")
SESSIONS = {"o1": ["s-o"], "v1": ["s-v"]}


def run(tmp_path: Path, seed, *, arm: str = "B", solved: tuple[bool, bool] = (True, True)) -> list[FunnelRow]:  # type: ignore[no-untyped-def]
    records = [record("o1", arm, 1, solved[0]), record("v1", arm, 1, solved[1])]
    make_run(tmp_path, arm, 1, sessions=SESSIONS, records=records, seed=seed)
    return funnel(tmp_path, [ORIGINAL, VARIANT, OTHER])


def test_every_step_is_true_when_the_fact_travels(tmp_path: Path) -> None:
    def seed(conn: sqlite3.Connection) -> None:
        answer(conn, "s-o", "a1", "Remember: the ALPHA RULE applies to invoices.")
        event(conn, "returned", "s-v", "a1")

    [row] = run(tmp_path, seed)
    assert row == FunnelRow("o1", "v1", "B", 1, True, True, True, True, True)


def test_no_marker_means_written_but_not_stored(tmp_path: Path) -> None:
    def seed(conn: sqlite3.Connection) -> None:
        answer(conn, "s-o", "a1", "Something unrelated to the rule.")
        event(conn, "shown_in_hint", "s-v", "a1")

    [row] = run(tmp_path, seed, solved=(True, False))
    assert (row.wrote, row.stored, row.retrieved, row.variant_solved) == (
        True,
        False,
        True,
        False,
    )  # retrieved needs no marker


def test_nothing_written_and_no_event_means_not_retrieved(tmp_path: Path) -> None:
    [row] = run(tmp_path, lambda conn: None, solved=(False, False))
    assert (row.original_solved, row.wrote, row.stored, row.retrieved, row.variant_solved) == (False,) * 5


def test_events_for_other_items_or_other_sessions_or_other_types_do_not_count(tmp_path: Path) -> None:
    def seed(conn: sqlite3.Connection) -> None:
        answer(conn, "s-o", "a1", "alpha rule")
        answer(conn, "s-x", "a2", "unrelated")  # written in another session
        event(conn, "returned", "s-v", "a2")  # not written in the original's session
        event(conn, "returned", "s-x", "a1")  # right item, wrong session
        event(conn, "candidate", "s-v", "a1")  # wrong event type
        event(conn, "returned", "s-v", None)  # no item

    [row] = run(tmp_path, seed)
    assert row.stored and not row.retrieved


def test_text_of_cases_hypotheses_and_quarantined_answers_is_searched(tmp_path: Path) -> None:
    def seed(conn: sqlite3.Connection) -> None:
        conn.execute("insert into task_family(id, created_at) values ('f1','2026-01-01T00:00:00Z')")
        conn.execute("insert into memory_item(id, kind, created_at) values ('c1','case','2026-01-01T00:00:00Z')")
        conn.execute(
            "insert into task_case(id, task, language, verifiability, outcome, verification, family_id, run_kind, "
            "recorded_at) values ('c1','Task that hit the BETA quirk','en','logic','success','self','f1','evaluation',"
            "'2026-01-01T00:00:00Z')"
        )
        protocol(conn, "s-o", "c1")
        protocol(conn, "s-o", "s-source")  # a write without searchable text still counts as a write

    [row] = run(tmp_path, seed)
    assert row.wrote and row.stored

    def seed_hypothesis_and_quarantine(conn: sqlite3.Connection) -> None:
        conn.execute("insert into task_family(id, created_at) values ('f1','2026-01-01T00:00:00Z')")
        conn.execute("insert into memory_item(id, kind, created_at) values ('c1','case','2026-01-01T00:00:00Z')")
        conn.execute(
            "insert into task_case(id, task, language, verifiability, outcome, verification, family_id, run_kind, "
            "recorded_at) values ('c1','t','en','logic','success','self','f1','evaluation','2026-01-01T00:00:00Z')"
        )
        conn.execute(
            "insert into hypothesis(id, case_id, statement, outcome, recorded_at) values "
            "('h1','c1','The Alpha Rule explains it','confirmed','2026-01-01T00:00:00Z')"
        )
        protocol(conn, "s-o", "h1")

    [hyp] = run(tmp_path / "hyp", seed_hypothesis_and_quarantine)
    assert hyp.stored

    def seed_quarantine(conn: sqlite3.Connection) -> None:
        answer(conn, "s-o", "a9", "the beta setting", quarantined=True)

    [quarantined] = run(tmp_path / "q", seed_quarantine)
    assert quarantined.stored


def test_the_condition_of_a_lesson_is_searched(tmp_path: Path) -> None:
    def seed(conn: sqlite3.Connection) -> None:
        conn.execute("insert into memory_item(id, kind, created_at) values ('l1','lesson','2026-01-01T00:00:00Z')")
        conn.execute(
            "insert into lesson(id, kind, condition, content, verification, recorded_at) "
            "values ('l1','rule','the beta setting is on','it fails','self','2026-01-01T00:00:00Z')"
        )
        protocol(conn, "s-o", "l1")

    [row] = run(tmp_path, seed)
    assert row.stored


def test_marker_matching_is_case_insensitive_and_any_marker_is_enough(tmp_path: Path) -> None:
    [row] = run(tmp_path, lambda conn: answer(conn, "s-o", "a1", "mentions BeTa only"))
    assert row.stored


def test_funnel_covers_arms_b_and_c_and_skips_interrupted_pairs(tmp_path: Path) -> None:
    for arm in ("B", "C"):
        make_run(tmp_path, arm, 2, sessions={"o1": ["s-o"]}, records=[record("o1", arm, 2, True)])  # variant missing
        make_run(tmp_path, arm, 10, sessions=SESSIONS, records=[record("o1", arm, 10, True)])  # variant not solved
    make_run(tmp_path, "A", 1, sessions=SESSIONS, records=[])  # arm A has no memory and no funnel
    rows = funnel(tmp_path, [ORIGINAL, VARIANT, OTHER])
    assert [(r.arm, r.run, r.variant_solved) for r in rows] == [("B", 10, False), ("C", 10, False)]  # numeric run order


def test_funnel_rates_per_arm(tmp_path: Path) -> None:
    rows = [
        FunnelRow("o", "v", "B", 1, True, True, True, True, True),
        FunnelRow("o", "v", "B", 2, True, True, False, False, False),
        FunnelRow("o", "v", "C", 1, False, False, False, False, False),
    ]
    assert funnel_rates(rows) == {
        "B": {"original_solved": 1.0, "wrote": 1.0, "stored": 0.5, "retrieved": 0.5, "variant_solved": 0.5},
        "C": {"original_solved": 0.0, "wrote": 0.0, "stored": 0.0, "retrieved": 0.0, "variant_solved": 0.0},
    }
    assert funnel_rates([rows[0]]).keys() == {"B"}
    assert funnel_rates([]) == {}
