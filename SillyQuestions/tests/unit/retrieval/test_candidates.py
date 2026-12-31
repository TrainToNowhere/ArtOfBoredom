from datetime import UTC, datetime, timedelta

import pytest

from silly_questions.retrieval.candidates import find_candidates, find_family
from silly_questions.store.db import vec_knn
from tests.helpers import seed_case, seed_evidence, seed_lesson
from tests.unit.retrieval.conftest import Store

NOW = datetime(2026, 12, 22, tzinfo=UTC)
STAMP = "2026-12-01T00:00:00Z"


def test_exact_alias_hit_is_first_and_deterministic(store) -> None:
    q = store.question("Which authentication does {api} require?")
    store.alias("How do I log in to the billing API?", q)
    store.question("How do I bake bread?")
    for _ in range(3):
        c = find_candidates(store.conn, store.emb, "how do i log in to the billing api", {}, limit=10, now=NOW)
        assert (c[0].question_id, c[0].origin) == (q, "alias")


def test_expired_and_invalidated_answers_are_filtered(store) -> None:
    q = store.question("What is the VAT rate in {country}?")
    store.alias("vat rate germany", q)
    store.answer(q, "16 %", valid_to=NOW - timedelta(days=1))
    live = store.answer(q, "19 %")
    ids = {c.item_id for c in find_candidates(store.conn, store.emb, "vat rate germany", {}, limit=10, now=NOW)}
    assert {i for i in ids if i} == {live}


def test_context_mismatch_is_filtered(store) -> None:
    q = store.question("Which authentication does {api} require in {version}?")
    store.alias("billing api auth", q)
    v1 = store.answer(q, "basic auth", context={"version": "1"})
    found_v2 = {
        c.item_id
        for c in find_candidates(store.conn, store.emb, "billing api auth", {"version": "2"}, limit=10, now=NOW)
    }
    found_any = {c.item_id for c in find_candidates(store.conn, store.emb, "billing api auth", {}, limit=10, now=NOW)}
    assert v1 not in found_v2 and v1 in found_any


def test_quarantined_answers_are_never_returned(store) -> None:
    q = store.question("What is the capital of {country}?")
    store.alias("capital of france", q)
    store.answer(q, "Lyon", trust="unknown")
    c = find_candidates(store.conn, store.emb, "capital of france", {}, limit=10, now=NOW)
    assert all(x.text != "Lyon" for x in c)


def test_limit_is_respected(store) -> None:
    for i in range(20):
        store.question(f"Question number {i} about invoices?")
    assert len(find_candidates(store.conn, store.emb, "invoices", {}, limit=5, now=NOW)) == 5


def test_similar_case_joins_existing_family(store) -> None:
    first = store.case("Convert the CSV export to JSON lines")
    family = store.conn.execute("select family_id from task_case where id=?", (first,)).fetchone()[0]
    similar = store.case("Convert the CSV export to JSON lines")
    other = store.case("Plan a weekend bike trip")
    assert find_family(store.conn, store.emb, similar, threshold=0.85) == family
    assert find_family(store.conn, store.emb, other, threshold=0.85) is None


# ---- additional behaviour ---------------------------------------------------------------------


def search(store: Store, query: str, context=None, limit: int = 10, now: datetime = NOW):
    return find_candidates(store.conn, store.emb, query, context or {}, limit=limit, now=now)


@pytest.mark.parametrize("query", ['say "hi" OR (x:y) NEAR*', "AND", '"', "a* b: c(d)", "", "   ", "!!!"])
def test_fts_hostile_input_does_not_raise(store, query: str) -> None:
    q = store.question("How do I say hi?")
    store.answer(q, "Just say hi")
    assert isinstance(search(store, query), list)


def test_hostile_input_still_finds_the_words(store) -> None:
    q = store.question("How do I say hi?")
    found = search(store, 'say "hi" OR (x:y) NEAR*')
    assert q in {c.question_id for c in found}


def test_unicode_words_are_searchable(store) -> None:
    q = store.question("Wie funktioniert die Überweisung?")
    store.conn.execute("delete from vec_question")  # leave full-text as the only way to find it
    assert [(c.question_id, c.origin) for c in search(store, "Überweisung")] == [(q, "fts")]


def test_answer_found_only_via_fts_answer(store) -> None:
    q = store.question("Which colour is the sky?")
    a = store.answer(q, "zyxwv unique marker")
    hits = [c for c in search(store, "zyxwv") if c.item_id == a]
    assert len(hits) == 1
    assert (hits[0].kind, hits[0].origin, hits[0].question_id) == ("answer", "fts", q)
    assert hits[0].title == "Which colour is the sky?" and hits[0].text == "zyxwv unique marker"
    assert 0.0 < hits[0].base_score < 1.0


def test_filtered_answer_is_not_returned_via_fts_answer(store) -> None:
    q = store.question("Which colour is the sky?")
    store.answer(q, "zyxwv unique marker", valid_to=NOW - timedelta(days=1))
    assert all(c.item_id is None for c in search(store, "zyxwv"))


def test_question_candidate_when_no_answers_exist(store) -> None:
    q = store.question("How do I bake bread?", categories=("cooking",), volatile=True)
    found = search(store, "bake bread")
    assert len(found) == 1
    c = found[0]
    assert (c.kind, c.item_id, c.question_id, c.title, c.text) == ("question", None, q, "How do I bake bread?", "")
    assert (c.verification, c.trust, c.categories, c.volatile) == (None, None, ("cooking",), True)
    assert c.created_at == datetime(2026, 12, 20, tzinfo=UTC)


def test_question_candidate_when_all_answers_are_filtered(store) -> None:
    q = store.question("What is the VAT rate in {country}?")
    store.answer(q, "16 %", valid_to=NOW - timedelta(days=1))
    assert [(c.kind, c.question_id) for c in search(store, "vat rate")] == [("question", q)]


def test_answer_candidate_fields(store) -> None:
    q = store.question("What is the VAT rate in {country}?", volatile=True)
    a = store.answer(q, "19 %", verification="self", trust="medium")
    [c] = [c for c in search(store, "vat rate") if c.kind == "answer"]
    assert (c.item_id, c.question_id, c.text, c.verification, c.trust, c.volatile) == (
        a,
        q,
        "19 %",
        "self",
        "medium",
        True,
    )
    assert c.categories == () and c.created_at == datetime(2026, 12, 20, tzinfo=UTC)


def test_answer_categories_come_from_item_category(store) -> None:
    q = store.question("What is the VAT rate?")
    a = store.answer(q, "19 %")
    store.conn.execute("insert into category(id, name, created_at) values ('c1','tax',?)", (STAMP,))
    store.conn.execute("insert into category(id, name, created_at) values ('c0','finance',?)", (STAMP,))
    store.conn.execute("insert into item_category(item_id, category_id) values (?, 'c1'), (?, 'c0')", (a, a))
    [c] = [c for c in search(store, "vat rate") if c.kind == "answer"]
    assert c.categories == ("finance", "tax")


def test_answer_inherits_question_categories(store) -> None:
    q = store.question("What is the VAT rate?", categories=("tax", "law"))
    a = store.answer(q, "19 %")
    store.conn.execute("insert into category(id, name, created_at) values ('c9','finance',?)", (STAMP,))
    store.conn.execute("insert into item_category(item_id, category_id) values (?, 'c9')", (a,))
    store.conn.execute(
        "insert into item_category(item_id, category_id) select ?, id from category where name='tax'", (a,)
    )
    [c] = [c for c in search(store, "vat rate") if c.kind == "answer"]
    assert c.categories == ("finance", "law", "tax")


def test_not_yet_valid_answers_are_filtered(store) -> None:
    q = store.question("What is the VAT rate in {country}?")
    future = store.answer(q, "21 %", valid_from=NOW + timedelta(days=1))
    now_valid = store.answer(q, "19 %", valid_from=NOW)
    ids = {c.item_id for c in search(store, "vat rate")}
    assert now_valid in ids and future not in ids


def test_context_equal_and_extra_keys_pass(store) -> None:
    q = store.question("Which authentication does {api} require?")
    store.alias("billing api auth", q)
    same = store.answer(q, "basic auth", context={"version": "1", "env": "prod"})
    plain = store.answer(q, "token auth")
    found = {c.item_id for c in search(store, "billing api auth", {"version": "1", "other": "x"})}
    assert {same, plain} <= found


def test_merged_question_is_followed(store) -> None:
    target = store.question("How do I reset my password?")
    store.answer(target, "Use the reset link.")
    store.conn.execute(
        "insert into question(id, template, status, merged_into, created_at) "
        "values ('old','How can I reset a password?','merged',?,?)",
        (target, STAMP),
    )
    store.conn.execute(
        "insert into alias(id, phrasing, question_id, mapped_by, confidence, created_at) "
        "values ('al','forgot my password','old','human',1.0,?)",
        (STAMP,),
    )
    found = search(store, "forgot my password")
    assert found[0].origin == "alias" and found[0].question_id == target
    assert {c.question_id for c in found} == {target}
    assert [c.text for c in found if c.kind == "answer"] == ["Use the reset link."]
    assert "old" not in {c.question_id for c in search(store, "reset a password")}


def test_merge_chain_is_followed_transitively(store) -> None:
    target = store.question("Final question about widgets?")
    c = store.conn
    c.execute(
        "insert into question(id, template, status, merged_into, created_at) values ('m2','x','merged',?,?)",
        (target, STAMP),
    )
    c.execute(
        "insert into question(id, template, status, merged_into, created_at) values ('m1','y','merged','m2',?)",
        (STAMP,),
    )
    c.execute(
        "insert into alias(id, phrasing, question_id, mapped_by, confidence, created_at) "
        "values ('al','gizmo','m1','human',1.0,?)",
        (STAMP,),
    )
    assert [(x.question_id, x.origin) for x in search(store, "gizmo")] == [(target, "alias")]


def test_dangling_and_cyclic_merges_yield_nothing(store) -> None:
    c = store.conn
    c.execute("insert into question(id, template, status, created_at) values ('a','alpha thing','active',?)", (STAMP,))
    c.execute("insert into question(id, template, status, created_at) values ('b','beta thing','active',?)", (STAMP,))
    c.execute("update question set status='merged', merged_into='b' where id='a'")
    c.execute("update question set status='merged', merged_into='a' where id='b'")
    c.execute("insert into question(id, template, status, created_at) values ('d','delta thing','merged',?)", (STAMP,))
    assert search(store, "alpha thing") == []
    assert search(store, "delta thing") == []


def test_vector_hit_for_unknown_key_is_ignored(store) -> None:
    from silly_questions.store.db import vec_upsert

    [vec] = store.emb.embed(["ghost words"])
    for table in ("vec_question", "vec_alias", "vec_case", "vec_lesson"):
        vec_upsert(store.conn, table, "ghost", vec)  # type: ignore[arg-type]
    assert search(store, "ghost words") == []


def test_fts_answer_hit_of_merged_question_reports_survivor(store) -> None:
    target = store.question("Survivor question?")
    store.conn.execute(
        "insert into question(id, template, status, merged_into, created_at) values ('old','Old?','merged',?,?)",
        (target, STAMP),
    )
    store.conn.execute("insert into memory_item(id, kind, created_at) values ('a9','answer',?)", (STAMP,))
    store.conn.execute(
        "insert into answer(id, question_id, content, verification, recorded_at) "
        "values ('a9','old','qwerty marker','self',?)",
        (STAMP,),
    )
    [c] = [c for c in search(store, "qwerty") if c.item_id == "a9"]
    assert c.question_id == target


def test_answer_without_source_has_no_trust(store) -> None:
    q = store.question("Which colour is the sky?")
    store.conn.execute("insert into memory_item(id, kind, created_at) values ('a9','answer',?)", (STAMP,))
    store.conn.execute(
        "insert into answer(id, question_id, content, verification, recorded_at) values ('a9',?,'blue','self',?)",
        (q, STAMP),
    )
    [c] = [c for c in search(store, "sky") if c.item_id == "a9"]
    assert c.trust is None


def test_case_candidates(store) -> None:
    case = store.case("Convert the CSV export to JSON lines", success_criterion="valid JSONL", categories=("etl",))
    [c] = [c for c in search(store, "convert csv export") if c.kind == "case"]
    assert (c.item_id, c.question_id, c.title, c.trust, c.volatile) == (
        case,
        None,
        "Convert the CSV export to JSON lines",
        None,
        False,
    )
    assert c.text == "outcome: open; verification: none; success criterion: valid JSONL"
    assert c.verification == "none" and c.categories == ("etl",)


def test_case_without_criterion_has_short_summary(store) -> None:
    store.case("Plan a weekend bike trip")
    [c] = [c for c in search(store, "weekend bike trip") if c.kind == "case"]
    assert c.text == "outcome: open; verification: none"


def test_vector_only_case_hit_has_vector_origin(store) -> None:
    store.case("Plan a weekend bike trip")
    store.conn.execute("delete from fts_case")
    [c] = [c for c in search(store, "plan a weekend bike trip") if c.kind == "case"]
    assert c.origin == "vector" and c.base_score == pytest.approx(1.0)


def lesson(store, question_id: str, lesson_id: str = "l1", **kw) -> str:
    """A lesson "it rains" -> "take an umbrella", derived from a case of its own."""
    origin = f"origin_{lesson_id}"
    seed_case(store.conn, origin, family_id="f", task="zzz")
    seed_lesson(store.conn, lesson_id, case_id=origin, question_id=question_id, **kw)
    store.indexer.index_lesson(lesson_id)
    return lesson_id


@pytest.mark.parametrize("query", ["does it rains today", "umbrella", "What to wear outside?", "clothes for the walk"])
def test_a_lesson_is_found_once_by_condition_content_question_and_alias(store, query: str) -> None:
    q = store.question("What to wear outside?", categories=("weather",))
    store.alias("clothes for the walk", q)
    lesson(store, q)
    [c] = [c for c in search(store, query) if c.item_id == "l1"]
    assert (c.kind, c.question_id, c.title, c.verification, c.trust, c.categories) == (
        "lesson",
        q,
        "it rains",
        "self",
        None,
        ("weather",),
    )
    assert c.text == "take an umbrella; standing: untested, base rate 0.5"
    assert c.record is not None and c.record.standing == "untested"
    assert not [c for c in search(store, query) if c.kind == "question"]  # the lesson answers it


def test_the_text_of_a_lesson_shows_its_evidence(store) -> None:
    lesson(store, store.question("What to wear outside?"), base_rate=0.3)
    for i, stance in enumerate(("supports", "supports", "contradicts")):
        seed_case(store.conn, f"c{i}", family_id="f", task="zzz")
        seed_evidence(store.conn, "l1", f"c{i}", stance=stance)
    [c] = [c for c in search(store, "umbrella") if c.kind == "lesson"]
    assert c.text == "take an umbrella; standing: open, 2 of 3 support, base rate 0.3"


def test_many_lessons_of_a_question_leave_room_for_other_candidates(store) -> None:
    q = store.question("What to wear outside?")
    store.alias("clothes for the walk", q)
    for i in range(60):
        lesson(store, q, f"l{i:02}")
    for i in range(20):  # only l37 is confirmed
        seed_case(store.conn, f"c{i}", family_id="f", task="zzz")
        seed_evidence(store.conn, "l37", f"c{i}")
    store.conn.execute("update fts_lesson set text = 'clothes for the walk' where id = 'l41'")  # the best match
    other = store.answer(store.question("Which clothes for the walk in the city?"), "a coat")
    found = search(store, "clothes for the walk", limit=50)
    lessons = [c.item_id for c in found if c.kind == "lesson"]
    assert len(lessons) == 10 and {"l37", "l41"} <= set(lessons)
    assert other in [c.item_id for c in found]


def test_lessons_without_a_match_of_their_own_are_chosen_by_standing(store) -> None:
    q = store.question("What to wear outside?")
    store.alias("clothes for the walk", q)
    for i in range(20):
        seed_case(store.conn, f"c{i}", family_id="f", task="zzz")
    for i in range(12):
        lesson_id = lesson(store, q, f"l{i:02}")
        for n in range(20):
            seed_evidence(store.conn, lesson_id, f"c{n}", stance="supports" if i >= 5 else "contradicts")
    store.conn.execute("delete from vec_lesson")
    found = [c.item_id for c in search(store, "clothes for the walk", limit=50) if c.kind == "lesson"]
    assert set(found) == {f"l{i:02}" for i in range(5, 12)} | {"l00", "l01", "l02"}


def test_replaced_lessons_and_lessons_of_another_context_are_left_out(store) -> None:
    q = store.question("What to wear outside?")
    lesson(store, q)
    lesson(store, q, "l2", supersedes="l1")
    store.conn.execute("insert into memory_item(id, kind, created_at) values ('l3','lesson',?)", (STAMP,))
    store.conn.execute(
        "insert into lesson(id, kind, question_id, condition, content, applies_to_json, verification, recorded_at) "
        "values ('l3','rule',?,'it rains','stay in','{\"city\": \"Rome\"}','self',?)",
        (q, STAMP),
    )
    found = search(store, "it rains umbrella", {"city": "Oslo"})
    assert [c.item_id for c in found if c.kind == "lesson"] == ["l2"]
    assert {c.item_id for c in search(store, "it rains umbrella") if c.kind == "lesson"} == {"l2", "l3"}


def test_empty_store_returns_nothing(store) -> None:
    assert search(store, "anything at all") == []


def test_dedup_keeps_best_origin(store) -> None:
    q = store.question("Which authentication does {api} require?")
    store.alias("which authentication does {api} require", q)
    answer = store.answer(q, "basic auth")
    found = search(store, "which authentication does api require")
    assert [c.item_id for c in found].count(answer) == 1
    assert len({(c.kind, c.item_id, c.question_id) for c in found}) == len(found)
    exact = search(store, "Which authentication does {api} require?")
    assert exact[0].origin == "alias" and exact[0].base_score == 1.0


def test_dedup_keeps_highest_score_of_several_hits(store) -> None:
    q = store.question("zyxwv marker question")
    a = store.answer(q, "zyxwv marker question")
    found = [c for c in search(store, "zyxwv marker question") if c.item_id == a]
    assert len(found) == 1
    assert found[0].base_score == pytest.approx(1.0)
    assert found[0].origin == "vector"


def test_scores_are_in_unit_interval_and_order_is_descending(store) -> None:
    for i in range(6):
        store.question(f"How do invoices work in step {i}?")
    store.case("Archive old invoices")
    found = search(store, "invoices step")
    assert all(0.0 <= c.base_score <= 1.0 for c in found)
    scores = [c.base_score for c in found if c.origin != "alias"]
    assert scores == sorted(scores, reverse=True)


def test_ties_are_broken_by_stable_key(store) -> None:
    ids = [store.question("duplicate wording") for _ in range(3)]
    found = search(store, "duplicate wording")
    assert [c.question_id for c in found] == sorted(ids)


def test_naive_now_and_bad_limit_are_rejected(store) -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        search(store, "x", now=datetime(2026, 12, 22))
    with pytest.raises(ValueError, match="limit"):
        search(store, "x", limit=0)


def test_non_json_context_values_are_tolerated(store) -> None:
    q = store.question("Which authentication does {api} require?")
    store.alias("billing api auth", q)
    store.answer(q, "basic auth", context={"version": "1"})
    assert search(store, "billing api auth", {"when": NOW, "version": "1"})


def test_expiry_boundary_is_inclusive(store) -> None:
    q = store.question("What is the VAT rate?")
    a = store.answer(q, "19 %", valid_to=NOW)
    assert a in {c.item_id for c in search(store, "vat rate")}


def test_quarantine_schema_is_not_queried(store) -> None:
    q = store.question("What is the capital of {country}?")
    store.answer(q, "Lyon", trust="low")
    assert store.conn.execute("select count(*) from q.answer").fetchone()[0] == 1
    assert [c.kind for c in search(store, "capital")] == ["question"]


# ---- find_family and Indexer ------------------------------------------------------------------


def test_find_family_ignores_other_run_kinds_and_itself(store) -> None:
    from tests.helpers import seed_case

    seed_case(store.conn, "e1", family_id="famE", task="Convert the CSV export", run_kind="evaluation")
    store.indexer.index_case("e1")
    only = store.case("Convert the CSV export")
    assert find_family(store.conn, store.emb, only, threshold=0.5) is None  # evaluation case + itself ignored
    seed_case(store.conn, "r1", family_id="famR", task="Convert the CSV export")
    store.indexer.index_case("r1")
    assert find_family(store.conn, store.emb, only, threshold=0.5) == "famR"
    assert find_family(store.conn, store.emb, "e1", threshold=0.5) is None


def test_find_family_picks_the_most_similar_case(store) -> None:
    from tests.helpers import seed_case

    seed_case(store.conn, "c1", family_id="famFar", task="Convert the CSV export to JSON")
    seed_case(store.conn, "c2", family_id="famNear", task="Convert the CSV export to JSON lines")
    seed_case(store.conn, "c3", family_id="famQ", task="Convert the CSV export to JSON lines now")
    for case_id in ("c1", "c2", "c3"):
        store.indexer.index_case(case_id)
    assert find_family(store.conn, store.emb, "c3", threshold=0.5) == "famNear"


def test_find_family_unknown_case(store) -> None:
    with pytest.raises(LookupError):
        find_family(store.conn, store.emb, "nope", threshold=0.5)


def test_indexer_writes_vectors(store) -> None:
    from silly_questions.retrieval.index import Indexer

    q = store.question("How do I bake bread?")
    al = store.alias("baking bread at home", q)
    case = store.case("Plan a weekend bike trip")
    seed_lesson(store.conn, "l1", case_id=case, question_id=q)
    indexer = Indexer(store.conn, store.emb)
    indexer.index_lesson("l1")
    indexer.index_lesson("l1")  # re-indexing replaces, never duplicates
    for table, key, text in (
        ("vec_question", q, "How do I bake bread?"),
        ("vec_alias", al, "baking bread at home"),
        ("vec_case", case, "Plan a weekend bike trip"),
        ("vec_lesson", "l1", "it rains take an umbrella"),
    ):
        [vec] = store.emb.embed([text])
        [(found, distance)] = vec_knn(store.conn, table, vec, 5)  # type: ignore[arg-type]
        assert found == key and distance == pytest.approx(0.0, abs=1e-6)


def test_indexer_rejects_unknown_rows(store) -> None:
    for method in (
        store.indexer.index_question,
        store.indexer.index_alias,
        store.indexer.index_case,
        store.indexer.index_lesson,
    ):
        with pytest.raises(LookupError):
            method("missing")


def test_fts_answer_hit_with_unresolvable_question_is_dropped(store) -> None:
    store.conn.execute(
        "insert into question(id, template, status, created_at) values ('d','Dangling?','merged',?)", (STAMP,)
    )
    store.conn.execute("insert into memory_item(id, kind, created_at) values ('a9','answer',?)", (STAMP,))
    store.conn.execute(
        "insert into answer(id, question_id, content, verification, recorded_at) values ('a9','d','asdfgh','self',?)",
        (STAMP,),
    )
    lesson(store, "d")
    assert search(store, "asdfgh") == []
    assert not [c for c in search(store, "umbrella") if c.kind == "lesson"]
