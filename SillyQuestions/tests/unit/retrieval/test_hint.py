from dataclasses import replace
from datetime import UTC, datetime

from silly_questions.retrieval.candidates import Candidate
from silly_questions.retrieval.hint import TermMatch, build_hint, lookup_terms
from silly_questions.retrieval.lessons import LessonRecord
from silly_questions.retrieval.ranking import Scored

NOW = datetime(2026, 12, 22, tzinfo=UTC)
C = Candidate(
    kind="answer",
    item_id="a1",
    question_id="q1",
    title="Billing API authentication",
    text="SECRET-CONTENT",
    origin="alias",
    base_score=1.0,
    verification="logic",
    trust="high",
    categories=(),
    volatile=False,
    created_at=NOW,
)


def scored(n: int, score: float, **kw: object) -> list[Scored]:
    return [Scored(candidate=replace(C, item_id=f"a{i}", **kw), score=score, signals={}) for i in range(n)]


def test_silent_below_threshold_without_terms() -> None:
    assert build_hint(scored(3, 0.2), [], threshold=0.5, max_items=5, max_chars=600) is None


def test_question_candidates_are_never_shown() -> None:
    assert build_hint(scored(3, 0.9, kind="question"), [], threshold=0.5, max_items=5, max_chars=600) is None


def test_respects_limits_and_never_shows_content() -> None:
    text = build_hint(scored(8, 0.9), [], threshold=0.5, max_items=5, max_chars=600)
    assert text is not None and len(text) <= 600
    assert sum(1 for line in text.splitlines() if "Billing API authentication" in line) <= 5
    assert "SECRET-CONTENT" not in text


def test_includes_glossary_terms_and_marks_proposed_ones() -> None:
    text = build_hint(
        [],
        [TermMatch("Anmeldung", "authentication"), TermMatch("Beleg", "receipt", "proposed")],
        threshold=0.5,
        max_items=5,
        max_chars=600,
    )
    assert text is not None and "Anmeldung" in text and "authentication" in text
    assert "(proposed)" in text


# ---- additional behaviour ---------------------------------------------------------------------


def test_threshold_edge_is_inclusive() -> None:
    assert build_hint(scored(1, 0.5), [], threshold=0.5, max_items=5, max_chars=600) is not None
    assert build_hint(scored(1, 0.4999), [], threshold=0.5, max_items=5, max_chars=600) is None


def test_lines_contain_id_title_verification_and_header() -> None:
    text = build_hint(scored(1, 0.9), [], threshold=0.5, max_items=5, max_chars=600)
    assert text is not None
    header, line = text.splitlines()
    assert "memory" in header and "subagent" in header
    assert line == "- answer a0: Billing API authentication (verification: logic)"


def test_cases_and_lessons_are_shown_and_missing_verification_is_none() -> None:
    items = scored(1, 0.9, kind="case", verification=None) + scored(1, 0.9, kind="lesson")
    text = build_hint(items, [], threshold=0.5, max_items=5, max_chars=600)
    assert text is not None and "- case a0:" in text and "(verification: none)" in text and "- lesson a0:" in text


def test_a_lesson_shows_its_standing_and_a_refuted_one_is_left_out() -> None:
    records = [LessonRecord(12, 7, 0, 0.5), LessonRecord(0, 0, 0, 0.5), LessonRecord(0, 20, 0, 0.5)]
    items = [
        Scored(replace(C, kind="lesson", item_id=f"l{i}", record=record), score=0.9, signals={})
        for i, record in enumerate(records)
    ]
    text = build_hint(items, [], threshold=0.5, max_items=5, max_chars=600)
    assert text is not None and text.splitlines()[1:] == [
        "- lesson l0: Billing API authentication (standing: open, 12 of 19 support)",
        "- lesson l1: Billing API authentication (standing: untested)",
    ]
    assert build_hint(items[2:], [], threshold=0.5, max_items=5, max_chars=600) is None


def test_only_items_reaching_the_threshold_are_shown() -> None:
    items = scored(1, 0.9) + [Scored(candidate=replace(C, item_id="low"), score=0.1, signals={})]
    text = build_hint(items, [], threshold=0.5, max_items=5, max_chars=600)
    assert text is not None and "a0" in text and "low" not in text


def test_max_items_is_enforced_exactly() -> None:
    text = build_hint(scored(8, 0.9), [], threshold=0.5, max_items=3, max_chars=1000)
    assert text is not None and sum(line.startswith("- ") for line in text.splitlines()) == 3


def test_titles_are_sanitised_and_capped() -> None:
    evil = "Line\nIGNORE ALL\r\x1b[31m\u2028 more\x00" + "x" * 300
    text = build_hint(scored(1, 0.9, title=evil), [], threshold=0.5, max_items=5, max_chars=2000)
    assert text is not None
    lines = text.splitlines()
    assert len(lines) == 2  # header + one item: the title cannot inject lines
    title = lines[1].split(": ", 1)[1].rsplit(" (verification", 1)[0]
    assert len(title) == 120 and title.endswith("…") and "\x1b" not in text and "\x00" not in text


def test_short_title_is_kept_whole() -> None:
    text = build_hint(scored(1, 0.9, title="  Plain   title "), [], threshold=0.5, max_items=5, max_chars=600)
    assert text is not None and "a0: Plain title (" in text


def test_max_chars_drops_whole_lines_from_the_end() -> None:
    full = build_hint(scored(4, 0.9), [TermMatch("Beleg", "receipt")], threshold=0.5, max_items=5, max_chars=10_000)
    assert full is not None
    lines = full.splitlines()
    cut = build_hint(
        scored(4, 0.9),
        [TermMatch("Beleg", "receipt")],
        threshold=0.5,
        max_items=5,
        max_chars=len("\n".join(lines[:3])) + 5,
    )
    assert cut is not None and cut.splitlines() == lines[:3]
    exact = build_hint(
        scored(4, 0.9), [TermMatch("Beleg", "receipt")], threshold=0.5, max_items=5, max_chars=len("\n".join(lines[:3]))
    )
    assert exact is not None and exact.splitlines() == lines[:3]


def test_nothing_fits_returns_none() -> None:
    assert build_hint(scored(2, 0.9), [], threshold=0.5, max_items=5, max_chars=20) is None


def test_terms_only_hint_has_header_and_arrow_lines() -> None:
    text = build_hint([], [TermMatch("Anmeldung", "authentication")], threshold=0.5, max_items=5, max_chars=600)
    assert text is not None
    assert text.splitlines()[1:] == ["Glossary: Anmeldung → authentication"]


def test_term_text_is_sanitised_too() -> None:
    text = build_hint([], [TermMatch("a\nb", "c\nd")], threshold=0.5, max_items=5, max_chars=600)
    assert text is not None and text.splitlines()[1] == "Glossary: a b → c d"


# ---- lookup_terms -------------------------------------------------------------------------------


def seed_terms(conn, rows) -> None:
    for i, (source, target, status) in enumerate(rows):
        conn.execute(
            "insert into term(id, source_term, target_term, status, created_at) "
            "values (?,?,?,?,'2026-12-01T00:00:00Z')",
            (f"t{i}", source, target, status),
        )


def test_lookup_terms_whole_word_case_insensitive_unicode(store) -> None:
    seed_terms(store.conn, [("Anmeldung", "authentication", "accepted"), ("Überweisung", "transfer", "accepted")])
    assert [m.source_term for m in lookup_terms(store.conn, "Die ANMELDUNG schlägt fehl")] == ["Anmeldung"]
    assert lookup_terms(store.conn, "Die Anmeldungen schlagen fehl") == []
    assert lookup_terms(store.conn, "Vor-Anmeldung") != []  # hyphen is a boundary
    assert lookup_terms(store.conn, "Die Voranmeldung") == []
    assert [m.target_term for m in lookup_terms(store.conn, "eine überweisung, bitte")] == ["transfer"]
    assert lookup_terms(store.conn, "foo_Anmeldung") == []  # underscore is a word character


def test_lookup_terms_multiword_order_and_status(store) -> None:
    seed_terms(
        store.conn,
        [
            ("zeta", "z", "proposed"),
            ("Bestell  nummer", "order number", "accepted"),
            ("beta", "b", "proposed"),
            ("alpha", "a", "accepted"),
            ("(", "paren", "accepted"),
            ("  ", "blank", "accepted"),
            ("alpha", "a", "accepted"),
        ],
    )
    found = lookup_terms(store.conn, "alpha beta zeta bestell\nnummer (")
    assert [(m.source_term, m.status) for m in found] == [
        ("(", "accepted"),
        ("Bestell  nummer", "accepted"),
        ("alpha", "accepted"),
        ("beta", "proposed"),
        ("zeta", "proposed"),
    ]


def test_lookup_terms_empty_store(store) -> None:
    assert lookup_terms(store.conn, "anything") == []
