from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from silly_questions.events.statistics import ItemStats, wilson_lower_bound
from silly_questions.retrieval.candidates import Candidate
from silly_questions.retrieval.fakes import FakeReranker
from silly_questions.retrieval.lessons import LessonRecord
from silly_questions.retrieval.ranking import DEFAULT_WEIGHTS, SignalWeights, rank

NOW = datetime(2026, 12, 22, tzinfo=UTC)
BASE = Candidate(
    kind="answer",
    item_id="a",
    question_id="q",
    title="How to reset a password",
    text="Use the reset link.",
    origin="fts",
    base_score=1.0,
    verification="self",
    trust="high",
    categories=(),
    volatile=False,
    created_at=NOW,
)


class Stats:
    def __init__(self, table: dict[str, tuple[int, int, int]]) -> None:
        self.table = table  # item -> (exposures, verified_helped, self_helped)

    def item_stats(self, item_id: str) -> ItemStats:
        exp, ver, slf = self.table.get(item_id, (0, 0, 0))
        return ItemStats(
            retrieved=0,
            exposures=exp,
            returned=exp,
            used=0,
            helped={"logic": ver, "self": slf},
            harmed={},
            confirmed={},
            refuted={},
            last_used_at=None,
            last_confirmed_at=None,
        )


def run(cands, stats=None, limit=10, slots=0, query="reset password"):
    return rank(
        query,
        cands,
        reranker=FakeReranker(),
        stats=stats or Stats({}),
        weights=DEFAULT_WEIGHTS,
        query_categories=(),
        now=NOW,
        limit=limit,
        exploration_slots=slots,
    )


def test_verified_outranks_self_assessed_at_equal_relevance() -> None:
    r = run([replace(BASE, item_id="self"), replace(BASE, item_id="logic", verification="logic")])
    assert r[0].candidate.item_id == "logic"


class FixedReranker:
    def __init__(self, *scores: float) -> None:
        self.scores = list(scores)

    def score(self, query: str, docs: Sequence[str]) -> list[float]:
        return self.scores


def order(cands: Sequence[Candidate], *relevance: float, stats: Stats | None = None) -> list[str | None]:
    ranked = rank(
        "q",
        cands,
        reranker=FixedReranker(*relevance),
        stats=stats or Stats({}),
        weights=DEFAULT_WEIGHTS,
        query_categories=(),
        now=NOW,
        limit=10,
        exploration_slots=0,
    )
    return [s.candidate.item_id for s in ranked]


def test_a_verified_and_proven_but_unrelated_item_does_not_outrank_a_relevant_one() -> None:
    # a vaguely worded task: the reranker gives even the right entry only a few hundredths
    unrelated = replace(BASE, item_id="unrelated", verification="logic")
    relevant = replace(BASE, item_id="relevant", verification="self")
    stats = Stats({"unrelated": (50, 45, 0)})
    assert order([unrelated, relevant], 0.0005, 0.03, stats=stats) == ["relevant", "unrelated"]


def test_verification_decides_between_items_of_similar_relevance() -> None:
    cands = [replace(BASE, item_id="self"), replace(BASE, item_id="logic", verification="logic")]
    assert order(cands, 0.033, 0.03) == ["logic", "self"]


def test_the_standing_of_a_lesson_decides_between_lessons_of_the_same_relevance() -> None:
    confirmed, open_, refuted = LessonRecord(30, 0, 0, 0.5), LessonRecord(1, 0, 0, 0.5), LessonRecord(0, 30, 0, 0.5)
    lessons = [
        replace(
            BASE,
            kind="lesson",
            item_id=name,
            trust=None,
            verification="human" if name == "refuted" else "self",
            record=r,
        )
        for name, r in (("refuted", refuted), ("open", open_), ("confirmed", confirmed))
    ]
    assert order(lessons, 0.6, 0.6, 0.6) == ["confirmed", "open", "refuted"]


def test_order_is_defined_for_relevance_zero_and_one() -> None:
    assert order([replace(BASE, item_id="no"), replace(BASE, item_id="yes")], 0.0, 1.0) == ["yes", "no"]


def test_a_question_without_an_answer_gets_no_quality_bonus() -> None:
    question = replace(BASE, kind="question", item_id=None, verification=None, trust=None)
    assert order([question, replace(BASE, item_id="answer")], 0.5, 0.5) == ["answer", None]


def test_small_sample_does_not_outrank_proven_item() -> None:
    stats = Stats({"lucky": (1, 1, 0), "proven": (50, 45, 0)})
    r = run([replace(BASE, item_id="lucky"), replace(BASE, item_id="proven")], stats)
    assert r[0].candidate.item_id == "proven"


def test_exploration_slot_includes_low_exposure_candidate() -> None:
    stats = Stats({f"old{i}": (40, 30, 0) for i in range(5)})
    cands = [replace(BASE, item_id=f"old{i}", verification="logic") for i in range(5)]
    cands.append(replace(BASE, item_id="new", verification="none", title="Bake bread"))
    r = run(cands, stats, limit=3, slots=1)
    assert r[-1].candidate.item_id == "new" and r[-1].signals["exploration"] == 1.0


def test_recency_applies_only_to_volatile_items() -> None:
    old = NOW - timedelta(days=720)
    stable = run([replace(BASE, created_at=old)], limit=1)[0]
    volatile = run([replace(BASE, created_at=old, volatile=True)], limit=1)[0]
    assert stable.signals["recency"] == 1.0 and volatile.signals["recency"] < 0.2


def test_default_weights_put_a_relevant_new_answer_above_the_hint_threshold() -> None:
    relevant = run([replace(BASE, text="reset password via link")], limit=1)[0]
    irrelevant = run([replace(BASE, title="Bake bread", text="Use flour.")], limit=1)[0]
    assert relevant.score >= 0.5 > irrelevant.score


# ---- additional behaviour ---------------------------------------------------------------------


class Spy(Stats):
    def __init__(self, table: dict[str, tuple[int, int, int]]) -> None:
        super().__init__(table)
        self.asked: list[str] = []

    def item_stats(self, item_id: str) -> ItemStats:
        self.asked.append(item_id)
        return super().item_stats(item_id)


class CountingReranker(FakeReranker):
    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def score(self, query: str, docs: Sequence[str]) -> list[float]:
        self.calls.append(list(docs))
        return super().score(query, docs)


def rank_with(cands, weights=DEFAULT_WEIGHTS, query_categories=(), stats=None, limit=10, slots=0):
    return rank(
        "reset password",
        cands,
        reranker=FakeReranker(),
        stats=stats or Stats({}),
        weights=weights,
        query_categories=query_categories,
        now=NOW,
        limit=limit,
        exploration_slots=slots,
    )


def test_reranker_gets_one_batched_call_with_title_and_text() -> None:
    reranker = CountingReranker()
    rank(
        "q",
        [BASE, replace(BASE, item_id="b", title="T", text="X")],
        reranker=reranker,
        stats=Stats({}),
        weights=DEFAULT_WEIGHTS,
        query_categories=(),
        now=NOW,
        limit=5,
        exploration_slots=0,
    )
    assert reranker.calls == [["How to reset a password\nUse the reset link.", "T\nX"]]


def test_empty_input_and_bad_limit_return_nothing() -> None:
    assert run([]) == []
    assert run([BASE], limit=0) == []


def test_stats_only_requested_for_items_with_id() -> None:
    spy = Spy({})
    q = replace(BASE, kind="question", item_id=None, verification=None, trust=None)
    r = rank_with([q, BASE], stats=spy)
    assert spy.asked == ["a"] and len(r) == 2


def test_signals_are_reported_and_non_applicable_are_zero() -> None:
    q = replace(BASE, kind="question", item_id=None, verification=None, trust=None)
    s = rank_with([q])[0]
    assert set(s.signals) == {"rerank", "category", "verification", "trust", "proven", "recency", "exploration"}
    assert (s.signals["verification"], s.signals["trust"], s.signals["proven"], s.signals["category"]) == (0, 0, 0, 0)
    assert s.signals["rerank"] == 1.0 and s.signals["recency"] == 1.0
    # only rerank and recency apply
    assert s.score == 1.0


@pytest.mark.parametrize(("verification", "expected"), [("logic", 1.0), ("human", 0.9), ("self", 0.3), ("none", 0.1)])
def test_verification_signal_values(verification, expected) -> None:
    assert rank_with([replace(BASE, verification=verification)])[0].signals["verification"] == expected


@pytest.mark.parametrize(("trust", "expected"), [("high", 1.0), ("medium", 0.6), ("low", 0.2), ("unknown", 0.2)])
def test_trust_signal_values(trust, expected) -> None:
    assert rank_with([replace(BASE, trust=trust)])[0].signals["trust"] == expected


def test_trust_does_not_apply_without_trust() -> None:
    only_trust = SignalWeights(rerank=0, category=0, verification=0, trust=1, proven=0, recency=0)
    with_trust = rank_with([BASE], weights=only_trust)[0]
    without = rank_with([replace(BASE, kind="case", trust=None)], weights=only_trust)[0]
    assert with_trust.score == 1.0 and without.score == 0.0 and without.signals["trust"] == 0.0


def test_missing_verification_counts_as_none() -> None:
    assert rank_with([replace(BASE, verification=None)])[0].signals["verification"] == 0.1


def test_category_is_jaccard_and_only_applies_with_query_categories() -> None:
    cand = replace(BASE, categories=("auth", "web"))
    r = rank_with([cand], query_categories=("auth", "api"))[0]
    assert r.signals["category"] == pytest.approx(1 / 3)
    none = rank_with([cand], query_categories=())[0]
    assert none.signals["category"] == 0.0
    only_cat = SignalWeights(rerank=0, category=1, verification=0, trust=0, proven=0, recency=0)
    assert rank_with([cand], weights=only_cat, query_categories=("auth", "web"))[0].score == 1.0
    assert rank_with([cand], weights=only_cat)[0].score == 0.0  # nothing applicable -> 0


def test_category_without_overlap_is_zero() -> None:
    assert rank_with([BASE], query_categories=("x",))[0].signals["category"] == 0.0


def test_proven_mixes_verified_and_self_helped() -> None:
    stats = Stats({"a": (100, 50, 50)})
    p = rank_with([BASE], stats=stats)[0].signals["proven"]
    expected = 0.7 * wilson_lower_bound(50, 100) + 0.3 * wilson_lower_bound(50, 100)
    assert p == pytest.approx(expected)
    assert rank_with([BASE])[0].signals["proven"] == 0.0


def test_helped_is_capped_by_exposures() -> None:
    assert rank_with([BASE], stats=Stats({"a": (2, 9, 9)}))[0].signals["proven"] <= 1.0


def test_scores_stay_in_unit_interval_even_with_out_of_range_reranker() -> None:
    class Wild:
        def score(self, query: str, docs: Sequence[str]) -> list[float]:
            return [7.0 for _ in docs]

    r = rank(
        "q",
        [BASE],
        reranker=Wild(),
        stats=Stats({}),
        weights=DEFAULT_WEIGHTS,
        query_categories=(),
        now=NOW,
        limit=1,
        exploration_slots=0,
    )[0]
    assert 0.0 <= r.score <= 1.0 and r.signals["rerank"] == 1.0


def test_future_created_at_does_not_boost_recency_above_one() -> None:
    cand = replace(BASE, volatile=True, created_at=NOW + timedelta(days=5))
    assert rank_with([cand])[0].signals["recency"] == 1.0


def test_ties_keep_input_order_and_limit_is_applied() -> None:
    cands = [replace(BASE, item_id=f"x{i}") for i in range(5)]
    assert [s.candidate.item_id for s in rank_with(cands, limit=3)] == ["x0", "x1", "x2"]


def test_exploration_only_marks_reserved_positions() -> None:
    cands = [replace(BASE, item_id=f"old{i}") for i in range(4)] + [replace(BASE, item_id="new")]
    stats = Stats({f"old{i}": (10, 0, 0) for i in range(4)})
    r = rank_with(cands, stats=stats, limit=3, slots=1)
    assert [s.signals["exploration"] for s in r] == [0.0, 0.0, 1.0]
    assert r[-1].candidate.item_id == "new"


def test_candidate_already_ranked_above_is_not_an_explorer() -> None:
    cands = [replace(BASE, item_id="best", verification="logic"), replace(BASE, item_id="old")]
    r = rank_with(cands, stats=Stats({"old": (10, 0, 0)}), limit=2, slots=1)
    assert [s.signals["exploration"] for s in r] == [0.0, 0.0]


def test_fewer_explorers_than_slots_fill_with_next_best() -> None:
    cands = [replace(BASE, item_id=f"old{i}") for i in range(5)]
    stats = Stats({f"old{i}": (10, 0, 0) for i in range(5)})
    r = rank_with(cands, stats=stats, limit=4, slots=2)
    assert [s.candidate.item_id for s in r] == ["old0", "old1", "old2", "old3"]
    assert all(s.signals["exploration"] == 0.0 for s in r)


def test_slots_larger_than_limit_are_capped() -> None:
    r = rank_with([replace(BASE, item_id=f"n{i}") for i in range(3)], limit=2, slots=5)
    assert len(r) == 2 and all(s.signals["exploration"] == 1.0 for s in r)


def test_non_question_without_item_id_has_no_proven_signal() -> None:
    spy = Spy({})
    r = rank_with([replace(BASE, item_id=None)], stats=spy)[0]
    assert spy.asked == [] and r.signals["proven"] == 0.0


def test_question_candidates_never_take_exploration_slots() -> None:
    stats = Stats({f"old{i}": (40, 30, 0) for i in range(3)})
    cands = [replace(BASE, item_id=f"old{i}", verification="logic") for i in range(3)]
    cands.append(replace(BASE, kind="question", item_id=None, title="Bake bread"))
    r = run(cands, stats, limit=2, slots=1)
    assert all(s.candidate.kind != "question" for s in r)
    assert all(s.signals["exploration"] == 0.0 for s in r)
