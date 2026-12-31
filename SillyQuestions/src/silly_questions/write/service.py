"""Validated write service: every write is checked, protocolled and committed in one transaction."""

import json
import sqlite3
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal, get_args

from silly_questions.capture.redaction import redact
from silly_questions.store.db import transaction
from silly_questions.store.text import normalize_phrasing
from silly_questions.store.types import (
    Actor,
    HypothesisOutcome,
    Language,
    MappedBy,
    Operation,
    Outcome,
    RawKind,
    Redaction,
    RunKind,
    Stance,
    Trust,
    Verifiability,
    Verification,
)

HOOK_JUSTIFICATION = "automatic raw capture"
_LOW_TRUST: frozenset[str] = frozenset({"low", "unknown"})
# Source kinds whose content the reasoner produced or a human vouched for; every other kind (web page, file, mail, ...)
# is external content and may only be low or unknown trust, so it always goes through the quarantine (spec §5.2).
_HIGH_TRUST_KINDS: frozenset[str] = frozenset({"own_execution", "test", "human"})
_RAW_REQUIRED: frozenset[str] = frozenset({"logic", "human"})
_Schema = Literal["main", "q"]
_Table = Literal["source", "question", "raw_capture", "memory_item", "task_case", "task_family", "answer", "lesson"]


class WriteRejected(Exception):
    """A write was refused; nothing has been written."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class WriteContext:
    actor: Actor
    session_id: str | None
    agent_type: str | None
    occasion: str
    justification: str
    evidence: tuple[str, ...] = ()
    run_kind: RunKind = "real"


@dataclass(frozen=True)
class WriteIdentity:
    """Who writes; a bundled report derives the context of each entry from it."""

    actor: Actor
    session_id: str | None
    agent_type: str | None
    run_kind: RunKind = "real"

    def context(self, occasion: str, justification: str, evidence: tuple[str, ...] = ()) -> WriteContext:
        return WriteContext(
            actor=self.actor,
            session_id=self.session_id,
            agent_type=self.agent_type,
            occasion=occasion,
            justification=justification,
            evidence=evidence,
            run_kind=self.run_kind,
        )


@dataclass(frozen=True)
class RecordResult:
    id: str
    store: Literal["main", "quarantine"]


@dataclass(frozen=True)
class DecompositionNode:
    question_id: str
    parent_question_id: str | None  # only in cases from before schema version 3
    position: int
    asked: str | None = None  # the question with its values, as it was asked in this case
    user_input: str | None = None  # the user's words that raised the question
    parent_positions: Sequence[int] = ()  # the steps whose solutions led to it
    followed_question_ids: Sequence[str] = ()  # the questions of the followed case whose solutions led to it
    known_item_ids: Sequence[str] = ()  # existing answers, cases or lessons that solved it


def _iso(moment: datetime) -> str:
    if moment.tzinfo is None:
        raise WriteRejected("timestamps must be timezone-aware")
    try:
        return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    except OverflowError as exc:  # at the ends of the calendar the offset leads out of it
        raise WriteRejected("timestamp out of range") from exc


def _iso_or_none(moment: datetime | None) -> str | None:
    return None if moment is None else _iso(moment)


def _enum(value: object, literal: Any, name: str) -> None:
    if value not in get_args(literal):
        raise WriteRejected(f"invalid {name}: {value!r}")


def _nonblank(value: str | None, name: str) -> None:
    if value is None or not value.strip():
        raise WriteRejected(f"{name} must not be blank")


def _no_secret(value: str | None, name: str) -> None:
    """Fail closed when free text contains a credential; the message names the field and kind, never the value."""
    if value is None:
        return
    _, found = redact(value)
    if found:
        kinds = ", ".join(dict.fromkeys(red.kind for red in found))
        raise WriteRejected(f"secret in field {name!r} ({kinds}); rephrase without it")


def _normalize_rule(text: str) -> str:
    """Unlike for a phrasing, signs count: "<2 %" and ">2 %" are opposite expectations."""
    return " ".join(text.casefold().split()).rstrip(" .;!")


def _dump(value: object, name: str) -> str:
    try:
        return json.dumps(value, sort_keys=True)
    except (TypeError, ValueError) as exc:
        raise WriteRejected(f"{name} is not JSON-serialisable") from exc


class WriteService:
    def __init__(
        self,
        conn: sqlite3.Connection,
        *,
        clock: Callable[[], datetime],
        new_id: Callable[[str], str],
    ) -> None:
        self.conn = conn
        self._clock = clock
        self._new_id = new_id

    # ---- public writes -------------------------------------------------------------------------

    def create_source(self, ctx: WriteContext, *, kind: str, location: str, trust: Trust) -> str:
        self._authorize(ctx, "create_source")
        _nonblank(kind, "kind")
        _nonblank(location, "location")
        _no_secret(location, "location")
        _enum(trust, Trust, "trust")
        if trust not in _LOW_TRUST and kind not in _HIGH_TRUST_KINDS:
            raise WriteRejected(f"source kind {kind!r} may only have trust low or unknown, not {trust!r}")
        source_id = self._new_id("src")
        with self._write():
            self.conn.execute(
                "insert into source(id, kind, location, trust, retrieved_at) values (?,?,?,?,?)",
                (source_id, kind, location, trust, self._now()),
            )
            self._append_protocol(ctx, "create", source_id)
        return source_id

    def create_question(
        self,
        ctx: WriteContext,
        *,
        template: str,
        params_schema: Mapping[str, Any],
        categories: Sequence[str],
        volatile: bool,
        why_no_existing: str,
    ) -> str:
        self._authorize(ctx, "create_question")
        _nonblank(template, "template")
        _nonblank(why_no_existing, "why_no_existing")
        _no_secret(template, "template")
        _no_secret(why_no_existing, "why_no_existing")
        schema_json = _dump(params_schema, "params_schema")
        question_id = self._new_id("q")
        with self._write():
            self.conn.execute(
                "insert into question(id, template, params_schema_json, volatile, why_no_existing, created_at) "
                "values (?,?,?,?,?,?)",
                (question_id, template, schema_json, int(volatile), why_no_existing, self._now()),
            )
            for category_id in self._category_ids(categories):
                self.conn.execute(
                    "insert into question_category(question_id, category_id) values (?,?)",
                    (question_id, category_id),
                )
            self._append_protocol(ctx, "create", question_id)
        return question_id

    def map_alias(
        self, ctx: WriteContext, *, phrasing: str, question_id: str, mapped_by: MappedBy, confidence: float
    ) -> str:
        self._authorize(ctx, "map_alias")
        normalized = normalize_phrasing(phrasing)
        _nonblank(normalized, "phrasing")
        _no_secret(phrasing, "phrasing")
        _enum(mapped_by, MappedBy, "mapped_by")
        if not 0.0 <= confidence <= 1.0:
            raise WriteRejected(f"confidence must be within [0, 1]: {confidence!r}")
        with self._write():
            row = self.conn.execute("select status from question where id = ?", (question_id,)).fetchone()
            if row is None:
                raise WriteRejected(f"unknown question: {question_id!r}")
            if row[0] != "active":
                raise WriteRejected(f"question {question_id!r} is not active")
            existing = self.conn.execute(
                "select id from alias where phrasing = ? and question_id = ?", (normalized, question_id)
            ).fetchone()
            if existing is not None:
                return str(existing[0])
            alias_id = self._new_id("alias")
            self.conn.execute(
                "insert into alias(id, phrasing, question_id, mapped_by, confidence, created_at) values (?,?,?,?,?,?)",
                (alias_id, normalized, question_id, mapped_by, confidence, self._now()),
            )
            self._append_protocol(ctx, "create", alias_id)
        return alias_id

    def record_answer(
        self,
        ctx: WriteContext,
        *,
        question_id: str,
        context_values: Mapping[str, Any],
        content: str,
        verification: Verification,
        source_id: str,
        valid_from: datetime | None = None,
        valid_to: datetime | None = None,
        supersedes: str | None = None,
        solves: tuple[str, int] | None = None,
    ) -> RecordResult:
        """Record an answer; ``solves`` names the case and the position of its question that the answer solved."""
        self._authorize(ctx, "record_answer")
        _nonblank(content, "content")
        _no_secret(content, "content")
        _enum(verification, Verification, "verification")
        context_json = _dump(context_values, "context_values")
        valid_from_s, valid_to_s = _iso_or_none(valid_from), _iso_or_none(valid_to)
        if valid_from is not None and valid_to is not None and valid_to < valid_from:
            raise WriteRejected("valid_to must not be before valid_from")
        answer_id = self._new_id("ans")
        with self._write():
            self._require_evidence(ctx.evidence, minimum=1, what="answer")
            self._require_raw_for(verification, ctx)
            self._require("question", question_id)
            trust_row = self.conn.execute("select trust from source where id = ?", (source_id,)).fetchone()
            if trust_row is None:
                raise WriteRejected(f"unknown source: {source_id!r}")
            quarantined = trust_row[0] in _LOW_TRUST
            schema: _Schema = "q" if quarantined else "main"
            now = self._now()
            if supersedes is not None:
                old = self.conn.execute(
                    f"select 1 from {schema}.answer where id = ? and question_id = ? and status = 'active'",  # noqa: S608
                    (supersedes, question_id),
                ).fetchone()
                if old is None:
                    raise WriteRejected(f"supersedes {supersedes!r} is not an active answer of this question")
            self.conn.execute(
                f"insert into {schema}.memory_item(id, kind, created_at) values (?, 'answer', ?)",  # noqa: S608
                (answer_id, now),
            )
            self.conn.execute(
                f"insert into {schema}.answer(id, question_id, context_json, content, verification, source_id, "  # noqa: S608
                "valid_from, valid_to, recorded_at, supersedes) values (?,?,?,?,?,?,?,?,?,?)",
                (
                    answer_id,
                    question_id,
                    context_json,
                    content,
                    verification,
                    source_id,
                    valid_from_s,
                    valid_to_s,
                    now,
                    supersedes,
                ),
            )
            if solves is not None:
                self._link_solution(*solves, answer_id, new=True)
            self._append_protocol(ctx, "create", answer_id)
            if supersedes is not None:
                self.conn.execute(
                    f"update {schema}.answer set status = 'invalidated', invalidated_at = ? where id = ?",  # noqa: S608
                    (now, supersedes),
                )
                self._append_protocol(ctx, "invalidate", supersedes, "active", "invalidated")
        return RecordResult(answer_id, "quarantine" if quarantined else "main")

    def record_lesson(
        self,
        ctx: WriteContext,
        *,
        question_id: str,
        condition: str,
        content: str,
        context_values: Mapping[str, Any],
        base_rate: float,
        derived_from: Sequence[str],
        verification: Verification,
        supersedes: str | None = None,
        solves: tuple[str, int] | None = None,
    ) -> str:
        """Record the rule "when ``condition``, then ``content``"; the cases it is ``derived_from`` never test it.

        ``base_rate`` is how often ``content`` comes true without the rule. ``verification`` says who vouches for the
        wording; whether the rule holds is calculated from later cases only. A rule that is already stored is refused,
        because a second copy would start without the evidence against the first."""
        self._authorize(ctx, "record_lesson")
        context_json = _dump(context_values, "context_values")
        for name, text in (("condition", condition), ("content", content)):
            _nonblank(text, name)
            _no_secret(text, name)
        _no_secret(context_json, "context_values")
        if not 0 < base_rate < 1:
            raise WriteRejected(f"base_rate must lie between 0 and 1, not {base_rate}")
        if verification not in ("self", "human"):
            raise WriteRejected("the verification of a lesson must be self or human: only later cases can test it")
        if not derived_from:
            raise WriteRejected("a lesson needs at least one case it was derived from")
        lesson_id = self._new_id("lesson")
        with self._write():
            self._require_evidence(ctx.evidence, minimum=0, what="lesson")
            self._require_raw_for(verification, ctx)
            self._require("question", question_id)
            for case_id in derived_from:
                self._require_case_of_run(case_id, ctx.run_kind)
            version = 1
            if supersedes is not None:
                old = self.conn.execute(
                    "select version from lesson where id = ? and question_id = ? and status = 'active'",
                    (supersedes, question_id),
                ).fetchone()
                if old is None:
                    raise WriteRejected(f"supersedes {supersedes!r} is not an active lesson of this question")
                version = old[0] + 1
            self._refuse_repeated_lesson(question_id, condition, content, context_json, base_rate, supersedes)
            now = self._now()
            self.conn.execute("insert into memory_item(id, kind, created_at) values (?, 'lesson', ?)", (lesson_id, now))
            self.conn.execute(
                "insert into lesson(id, kind, question_id, condition, content, applies_to_json, base_rate, "
                "verification, version, recorded_at, supersedes) values (?,'rule',?,?,?,?,?,?,?,?,?)",
                (
                    lesson_id,
                    question_id,
                    condition,
                    content,
                    context_json,
                    base_rate,
                    verification,
                    version,
                    now,
                    supersedes,
                ),
            )
            self.conn.executemany(
                "insert into lesson_origin(lesson_id, case_id) values (?,?)",
                [(lesson_id, case_id) for case_id in dict.fromkeys(derived_from)],
            )
            if solves is not None:
                self._link_solution(*solves, lesson_id, new=True)
            self._append_protocol(ctx, "create", lesson_id)
            if supersedes is not None:
                self.conn.execute(
                    "update lesson set status = 'invalidated', invalidated_at = ? where id = ?", (now, supersedes)
                )
                self._append_protocol(ctx, "invalidate", supersedes, "active", "invalidated")
        return lesson_id

    def _refuse_repeated_lesson(
        self,
        question_id: str,
        condition: str,
        content: str,
        context_json: str,
        base_rate: float,
        supersedes: str | None,
    ) -> None:
        """A known rule may come back only as a successor with another base rate: then its history stays visible."""
        history = {
            id_
            for (id_,) in self.conn.execute(
                "with recursive history(id) as (select ? union all select l.supersedes from history h "
                "join lesson l on l.id = h.id) select id from history",
                (supersedes,),
            )
        }
        rule = (_normalize_rule(condition), _normalize_rule(content))
        for lesson_id, old_condition, old_content, old_rate, status in self.conn.execute(
            "select id, condition, content, base_rate, status from lesson "
            "where question_id = ? and applies_to_json = ? order by recorded_at, rowid",
            (question_id, context_json),
        ).fetchall():
            same_text = (_normalize_rule(old_condition), _normalize_rule(old_content)) == rule
            if same_text and (old_rate == base_rate or lesson_id not in history):
                raise WriteRejected(f"repeats lesson {lesson_id!r} ({status}): its evidence stays with it")

    def record_lesson_evidence(
        self,
        ctx: WriteContext,
        *,
        lesson_id: str,
        case_id: str,
        stance: Stance,
        began_at: datetime,
        verification: Verification,
    ) -> None:
        """Record what a case showed about a lesson that was already stored when the situation began (``began_at``)."""
        self._authorize(ctx, "record_lesson_evidence")
        _enum(stance, Stance, "stance")
        _enum(verification, Verification, "verification")
        began_at_s = _iso(began_at)
        with self._write():
            self._require_evidence(ctx.evidence, minimum=0, what="piece of lesson evidence")
            self._require_raw_for(verification, ctx)
            lesson = self.conn.execute(
                "select recorded_at from lesson where id = ? and status = 'active'", (lesson_id,)
            ).fetchone()
            if lesson is None:
                raise WriteRejected(f"{lesson_id!r} is not an active lesson")
            now = self._now()
            if began_at_s <= lesson[0]:
                raise WriteRejected(f"began_at must be later than the lesson ({lesson[0]})")
            if began_at_s > now:
                raise WriteRejected(f"began_at must not be in the future (now: {now})")
            self._require_case_of_run(case_id, ctx.run_kind)
            origins = self.conn.execute(
                "select case_id from lesson_origin where lesson_id = ?", (lesson_id,)
            ).fetchall()
            for (origin,) in origins:
                self._require_case_of_run(origin, ctx.run_kind)
            if (case_id,) in origins:
                raise WriteRejected(f"case {case_id!r} shaped the lesson and cannot be evidence for it")
            key = (lesson_id, case_id)
            if self.conn.execute("select 1 from lesson_evidence where lesson_id = ? and case_id = ?", key).fetchone():
                raise WriteRejected(f"lesson {lesson_id!r} already has evidence of case {case_id!r}")
            if verification in _RAW_REQUIRED:
                self._require_new_checked_situation(lesson_id, began_at_s, ctx.evidence)
            self.conn.execute(
                "insert into lesson_evidence(lesson_id, case_id, stance, began_at, verification, recorded_at) "
                "values (?,?,?,?,?,?)",
                (lesson_id, case_id, stance, began_at_s, verification, now),
            )
            self._append_protocol(ctx, "change", lesson_id)

    def _require_new_checked_situation(self, lesson_id: str, began_at: str, evidence: Sequence[str]) -> None:
        """Counted evidence needs a capture that can show the outcome, and one situation has one vote."""
        captured = [
            self.conn.execute(
                "select 1 from raw_capture where id = ? and captured_at >= ?", (item, began_at)
            ).fetchone()
            for item in evidence
        ]
        if not any(captured):
            raise WriteRejected(f"checked evidence needs a raw_capture from after the situation began ({began_at})")
        if self.conn.execute(
            "select 1 from lesson_evidence where lesson_id = ? and began_at = ? and verification in ('logic', 'human')",
            (lesson_id, began_at),
        ).fetchone():
            raise WriteRejected(
                f"lesson {lesson_id!r} already has checked evidence of the situation that began at {began_at}"
            )

    def _require_raw_for(self, verification: Verification, ctx: WriteContext) -> None:
        if verification in _RAW_REQUIRED and not self._any_raw(ctx.evidence):
            raise WriteRejected(f"verification {verification!r} requires a raw_capture id in evidence")

    def _link_solution(self, case_id: str, position: int, item_id: str, *, new: bool) -> None:
        self.conn.execute(
            "insert into case_solution(case_id, position, item_id, new) values (?,?,?,?)",
            (case_id, position, item_id, int(new)),
        )

    def require_case_question(self, case_id: str, question_id: str) -> None:
        """Reject a question that is not one of the case."""
        if (
            self.conn.execute(
                "select 1 from case_question where case_id = ? and question_id = ?", (case_id, question_id)
            ).fetchone()
            is None
        ):
            raise WriteRejected(f"question {question_id!r} is not part of case {case_id!r}")

    def record_case(
        self,
        ctx: WriteContext,
        *,
        task: str,
        language: Language,
        decomposition: Sequence[DecompositionNode],
        success_criterion: str | None,
        criterion_set_at: datetime | None,
        verifiability: Verifiability,
        outcome: Outcome,
        verification: Verification,
        raw_capture_ids: Sequence[str],
        categories: Sequence[str],
        follows: str | None = None,
    ) -> str:
        """Record a case; ``follows`` names the case of the same run kind that this one continues (a follow-up)."""
        self._authorize(ctx, "record_case")
        _nonblank(task, "task")
        _no_secret(task, "task")
        _no_secret(success_criterion, "success_criterion")
        _enum(language, Language, "language")
        _enum(verifiability, Verifiability, "verifiability")
        _enum(outcome, Outcome, "outcome")
        _enum(verification, Verification, "verification")
        criterion_set_s = _iso_or_none(criterion_set_at)
        if verification in _RAW_REQUIRED and not raw_capture_ids:
            raise WriteRejected(f"verification {verification!r} requires at least one raw_capture id")
        if any(node.position < 0 for node in decomposition):
            raise WriteRejected("decomposition positions must not be negative")
        for node in decomposition:
            for name, text in (("asked", node.asked), ("user_input", node.user_input)):
                if text is not None:
                    _nonblank(text, name)
                    _no_secret(text, name)
        case_id = self._new_id("case")
        # task_case.family_id is NOT NULL: a new case starts in its own family until assign_family moves it.
        family_id = self._new_id("fam")
        with self._write():
            self._require_evidence(ctx.evidence, minimum=0, what="case")
            for node in decomposition:
                self._require("question", node.question_id)
                if node.parent_question_id is not None:
                    self._require("question", node.parent_question_id)
                for item_id in node.known_item_ids:
                    self._require_knowledge(item_id)
            self.require_raw_captures(raw_capture_ids)
            if follows is not None:
                self._require_followed_case(follows, ctx.run_kind)
            now = self._now()
            self.conn.execute("insert into task_family(id, created_at) values (?,?)", (family_id, now))
            self.conn.execute("insert into memory_item(id, kind, created_at) values (?, 'case', ?)", (case_id, now))
            self.conn.execute(
                "insert into task_case(id, task, language, success_criterion, criterion_set_at, verifiability, "
                "outcome, verification, family_id, run_kind, recorded_at, follows) values (?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    case_id,
                    task,
                    language,
                    success_criterion,
                    criterion_set_s,
                    verifiability,
                    outcome,
                    verification,
                    family_id,
                    ctx.run_kind,
                    now,
                    follows,
                ),
            )
            for node in decomposition:
                self.conn.execute(
                    "insert into case_question(case_id, question_id, parent_question_id, position, asked, "
                    "user_input) values (?,?,?,?,?,?)",
                    (
                        case_id,
                        node.question_id,
                        node.parent_question_id,
                        node.position,
                        node.asked,
                        node.user_input,
                    ),
                )
                self.conn.executemany(
                    "insert into case_origin(case_id, position, parent_position, parent_question_id) values (?,?,?,?)",
                    [
                        *((case_id, node.position, parent, None) for parent in dict.fromkeys(node.parent_positions)),
                        *((case_id, node.position, None, q) for q in dict.fromkeys(node.followed_question_ids)),
                    ],
                )
                for item_id in dict.fromkeys(node.known_item_ids):
                    self._link_solution(case_id, node.position, item_id, new=False)
            for capture_id in dict.fromkeys(raw_capture_ids):
                self.conn.execute("insert into case_raw(case_id, capture_id) values (?,?)", (case_id, capture_id))
            for category_id in self._category_ids(categories):
                self.conn.execute(
                    "insert into item_category(item_id, category_id) values (?,?)", (case_id, category_id)
                )
            self._append_protocol(ctx, "create", case_id)
        return case_id

    def record_hypothesis(
        self,
        ctx: WriteContext,
        *,
        case_id: str,
        statement: str,
        context_values: Mapping[str, Any],
        outcome: HypothesisOutcome,
        suspected_cause: str | None,
        question_id: str | None = None,
        position: int | None = None,
    ) -> str:
        """Record a hypothesis; ``position`` is the question of the case it was meant to solve."""
        self._authorize(ctx, "record_hypothesis")
        _nonblank(statement, "statement")
        _no_secret(statement, "statement")
        _no_secret(suspected_cause, "suspected_cause")
        _enum(outcome, HypothesisOutcome, "outcome")
        if outcome == "refuted":
            _nonblank(suspected_cause, "suspected_cause of a refuted hypothesis")
        context_json = _dump(context_values, "context_values")
        hypothesis_id = self._new_id("hyp")
        with self._write():
            self._require_evidence(ctx.evidence, minimum=1, what="hypothesis")
            self._require("task_case", case_id)
            if question_id is not None:
                self._require("question", question_id)
            self.conn.execute(
                "insert into hypothesis(id, case_id, question_id, statement, context_json, outcome, "
                "suspected_cause, recorded_at, position) values (?,?,?,?,?,?,?,?,?)",
                (
                    hypothesis_id,
                    case_id,
                    question_id,
                    statement,
                    context_json,
                    outcome,
                    suspected_cause,
                    self._now(),
                    position,
                ),
            )
            self._append_protocol(ctx, "create", hypothesis_id)
        return hypothesis_id

    def propose_term(
        self, ctx: WriteContext, *, source_term: str, target_term: str, definition: str, context: str
    ) -> str:
        self._authorize(ctx, "propose_term")
        _nonblank(source_term, "source_term")
        _nonblank(target_term, "target_term")
        for name, text in (
            ("source_term", source_term),
            ("target_term", target_term),
            ("definition", definition),
            ("context", context),
        ):
            _no_secret(text, name)
        term_id = self._new_id("term")
        with self._write():
            self.conn.execute(
                "insert into term(id, source_term, target_term, definition, context, status, created_at) "
                "values (?,?,?,?,?,'proposed',?)",
                (term_id, source_term, target_term, definition, context, self._now()),
            )
            self._append_protocol(ctx, "create", term_id)
        return term_id

    def assign_family(self, ctx: WriteContext, *, case_id: str, family_id: str | None) -> str:
        self._authorize(ctx, "assign_family")
        new_family = self._new_id("fam") if family_id is None else family_id
        with self._write():
            row = self.conn.execute("select family_id from task_case where id = ?", (case_id,)).fetchone()
            if row is None:
                raise WriteRejected(f"unknown case: {case_id!r}")
            if family_id is None:
                self.conn.execute("insert into task_family(id, created_at) values (?,?)", (new_family, self._now()))
            else:
                self._require("task_family", family_id)
            self.conn.execute("update task_case set family_id = ? where id = ?", (new_family, case_id))
            self._append_protocol(ctx, "change", case_id, str(row[0]), new_family)
        return new_family

    def append_raw_capture(
        self,
        ctx: WriteContext,
        *,
        session_id: str,
        kind: RawKind,
        byte_start: int,
        byte_end: int,
        content: str,
        language: Language,
        redactions: Sequence[Redaction],
        advance_offset: bool = False,
    ) -> str:
        self._authorize(ctx, "append_raw_capture")
        _nonblank(session_id, "session_id")
        _enum(kind, RawKind, "kind")
        _enum(language, Language, "language")
        if byte_start < 0 or byte_end < byte_start:
            raise WriteRejected(f"invalid byte range: {byte_start}..{byte_end}")
        if any(r.start < 0 or r.end < r.start for r in redactions):
            raise WriteRejected("invalid redaction range")
        redactions_json = _dump([{"kind": r.kind, "start": r.start, "end": r.end} for r in redactions], "redactions")
        capture_id = self._new_id("raw")
        with self._write():
            self.conn.execute(
                "insert into raw_capture(id, session_id, kind, byte_start, byte_end, content, language, "
                "redactions_json, captured_at) values (?,?,?,?,?,?,?,?,?)",
                (capture_id, session_id, kind, byte_start, byte_end, content, language, redactions_json, self._now()),
            )
            if advance_offset:
                self.conn.execute(
                    "insert into capture_offset(session_id, byte_offset) values (?,?) "
                    "on conflict(session_id) do update set byte_offset = excluded.byte_offset",
                    (session_id, byte_end),
                )
            self._append_protocol(ctx, "raw_capture", capture_id)
        return capture_id

    # ---- checks for bundled writes -------------------------------------------------------------

    def require_raw_captures(self, ids: Sequence[str]) -> None:
        for capture_id in ids:
            self._require("raw_capture", capture_id)

    # ---- internals -----------------------------------------------------------------------------

    def _append_protocol(
        self,
        ctx: WriteContext,
        operation: Operation,
        target_id: str,
        version_before: str | None = None,
        version_after: str | None = None,
    ) -> None:
        self.conn.execute(
            "insert into protocol(id, at, actor, session_id, agent_type, operation, target_id, version_before, "
            "version_after, occasion, justification, evidence_json, run_kind) values (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                self._new_id("proto"),
                self._now(),
                ctx.actor,
                ctx.session_id,
                ctx.agent_type,
                operation,
                target_id,
                version_before,
                version_after,
                ctx.occasion,
                ctx.justification,
                json.dumps(list(ctx.evidence)),
                ctx.run_kind,
            ),
        )

    def _now(self) -> str:
        return _iso(self._clock())

    @contextmanager
    def _write(self) -> Iterator[None]:
        """One transaction; database constraint violations surface as WriteRejected."""
        try:
            with transaction(self.conn):
                yield
        except sqlite3.IntegrityError as exc:
            raise WriteRejected(f"database constraint violated: {exc}") from exc

    @staticmethod
    def _authorize(ctx: WriteContext, operation: str) -> None:
        _enum(ctx.actor, Actor, "actor")
        _enum(ctx.run_kind, RunKind, "run_kind")
        _nonblank(ctx.occasion, "occasion")
        _nonblank(ctx.justification, "justification")
        if operation != "append_raw_capture":
            _no_secret(ctx.justification, "justification")
        if operation == "append_raw_capture":
            if ctx.actor != "hook":
                raise WriteRejected("only the hook actor may append raw captures")
            if ctx.justification != HOOK_JUSTIFICATION:
                raise WriteRejected(f"hook justification must be {HOOK_JUSTIFICATION!r}")
        elif ctx.actor == "hook":
            raise WriteRejected(f"actor 'hook' may not call {operation}")
        elif ctx.actor == "service" and operation != "assign_family":
            raise WriteRejected(f"actor 'service' may not call {operation}")

    def _exists(self, table: _Table, row_id: str, schema: _Schema = "main") -> bool:
        sql = f"select 1 from {schema}.{table} where id = ?"  # noqa: S608 - schema and table are internal literals
        return self.conn.execute(sql, (row_id,)).fetchone() is not None

    def _require(self, table: _Table, row_id: str) -> None:
        if not self._exists(table, row_id):
            raise WriteRejected(f"unknown {table}: {row_id!r}")

    def _require_knowledge(self, item_id: str) -> None:
        if not self._exists("memory_item", item_id):
            raise WriteRejected(f"known item {item_id!r} is not an answer, a case or a lesson")

    def _require_case_of_run(self, case_id: str, run_kind: str) -> None:
        self._require("task_case", case_id)
        [found] = self.conn.execute("select run_kind from task_case where id = ?", (case_id,)).fetchone()
        if found != run_kind:
            raise WriteRejected(f"case {case_id!r} has run kind {found!r}, not {run_kind!r}")

    def _require_followed_case(self, case_id: str, run_kind: str) -> None:
        row = self.conn.execute("select run_kind from task_case where id = ?", (case_id,)).fetchone()
        if row is None:
            raise WriteRejected(f"follows: unknown task_case {case_id!r}")
        if row[0] != run_kind:
            raise WriteRejected(f"follows: case {case_id!r} has run kind {row[0]!r}, not {run_kind!r}")

    def _require_evidence(self, evidence: Sequence[str], *, minimum: int, what: str) -> None:
        if len(evidence) < minimum:
            raise WriteRejected(f"a {what} needs at least {minimum} evidence id")
        for evidence_id in evidence:
            if not any(self._exists(t, evidence_id) for t in ("source", "raw_capture", "memory_item")):
                raise WriteRejected(f"unknown evidence id: {evidence_id!r}")

    def _any_raw(self, ids: Sequence[str]) -> bool:
        return any(self._exists("raw_capture", i) for i in ids)

    def _category_ids(self, names: Sequence[str]) -> list[str]:
        """Resolve category names to ids, creating missing categories (call inside a transaction)."""
        ids: list[str] = []
        for name in dict.fromkeys(names):
            _nonblank(name, "category name")
            row = self.conn.execute("select id from category where name = ?", (name,)).fetchone()
            if row is None:
                category_id = self._new_id("cat")
                self.conn.execute(
                    "insert into category(id, name, created_at) values (?,?,?)", (category_id, name, self._now())
                )
            else:
                category_id = str(row[0])
            ids.append(category_id)
        return ids
