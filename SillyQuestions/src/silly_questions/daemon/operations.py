"""Operations served by the daemon. Every call runs on the daemon's single worker thread (single writer).

Input validation: ``args`` are checked key by key (unknown keys, missing keys and wrong types are ``InvalidRequest``);
values only ever reach SQL as bound parameters. ``run_kind`` always comes from the daemon settings, never from a client.

Write authorization (raises the bar, is not isolation): the socket does not authenticate its clients, so a write's
``ctx.actor`` alone proves nothing. A write as any actor but ``hook`` and ``service`` (which the write service limits to
raw captures and family assignment) is accepted only with a ``ctx.tool_use_id`` for which the PreToolUse hook sent a
``pre`` report of the matching tool (``mcp__silly_questions__<op>``) from an agent of the same name as the actor
(``agent_type`` ``memory`` for ``memory``, ``curator`` for ``curator``). The reasoner therefore cannot write as
``memory`` by simply connecting to the socket from Bash. It can still forge a ``report_tool_call`` before its write, or
open the database files directly: every local process that can reach the data directory can. Real isolation needs
Claude Code's Bash sandbox with the data directory not writable (planned for later). The check relies on Claude Code's
undocumented ``_meta["claudecode/toolUseId"]``, which equals the hook's ``tool_use_id`` (findings S9). The hook reports
a few ms before the call arrives; the server retries a write whose report is missing for up to ``REPORT_WAIT_S``
(``AwaitingReport``) so that the worker stays free to accept the report.
"""

import json
import logging
import sqlite3
import uuid
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Any, cast, get_args

from silly_questions.capture.evidence import Hit, find_evidence, page_end, render_evidence
from silly_questions.capture.transcript import TranscriptCapturer
from silly_questions.config import Settings
from silly_questions.events.recorder import EventRecorder, format_timestamp
from silly_questions.events.statistics import ItemStats, Statistics
from silly_questions.retrieval.candidates import Candidate, find_candidates, find_family
from silly_questions.retrieval.hint import build_hint, lookup_terms
from silly_questions.retrieval.index import Indexer
from silly_questions.retrieval.lessons import LessonRecord, lesson_record, previous_versions
from silly_questions.retrieval.models import Embedder, Reranker
from silly_questions.retrieval.path import PathStep, solution_path
from silly_questions.retrieval.ranking import DEFAULT_WEIGHTS, Scored, rank
from silly_questions.store.db import transaction
from silly_questions.store.text import excerpt
from silly_questions.store.types import RawKind, RunKind, Verification
from silly_questions.write.report import (
    Report,
    ReportAlias,
    ReportAnswer,
    ReportCase,
    ReportCaseQuestion,
    ReportHypothesis,
    ReportLesson,
    ReportLessonEvidence,
    ReportQuestion,
    ReportResult,
    ReportSource,
    record_report,
)
from silly_questions.write.service import (
    WriteContext,
    WriteIdentity,
    WriteRejected,
    WriteService,
)

MEMORY_TOOL_PREFIX = "mcp__silly_questions__"
MEMORY_AGENT = "memory"
RECENT_PRE_REPORT_S = 10.0
MAX_REPORTS = 1000
MAX_SESSIONS = 1000
MAX_EMBED_TEXTS = 64
MAX_EMBED_CHARS = 2000
SEARCH_EXCERPT_CHARS = 200  # per title and text of a search result; get returns the full entry
MAX_EVIDENCE_CHARS = 20_000  # per call; Claude Code rejects tool results above about 50 KB
MAX_EVIDENCE_TEXTS = 6  # searched in one call; each may show one entry of about 3000 characters
# Stop-hook reminder after substantial work (user decision D19). Starting values, to be checked in the evaluation probe.
REMINDER_TOOL_CALLS = 5
REMINDER_FAILED_RESULTS = 1

log = logging.getLogger("silly_questions.daemon")

_HELPED = frozenset({"yes", "no", "neutral"})
_VERIFICATIONS = frozenset(get_args(Verification))
_PHASES = frozenset({"pre", "post"})
_CTX_KEYS = frozenset(
    {"actor", "occasion", "justification", "evidence", "session_id", "agent_type", "tool_use_id", "run_kind"}
)
_UNSTAMPED_ACTORS = frozenset({"hook", "service"})  # the write service limits them; no hook report needed


class InvalidRequest(Exception):
    """The request (op, args or ctx) is malformed."""


class AwaitingReport(WriteRejected):
    """The hook's ``pre`` report of this write is not there (yet). The server retries for a short time, then rejects."""


# ---- argument validation -----------------------------------------------------------------------

Validator = Callable[[Any], Any]


def _str(value: Any) -> str:
    if not isinstance(value, str):
        raise TypeError("expected a string")
    return value


def _bool(value: Any) -> bool:
    if not isinstance(value, bool):
        raise TypeError("expected a boolean")
    return value


def _int(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError("expected an integer")
    return value


def _positive(value: Any) -> int:
    number = _int(value)
    if number < 1:
        raise ValueError("expected a positive integer")
    return number


def _not_negative(value: Any) -> int:
    number = _int(value)
    if number < 0:
        raise ValueError("expected a non-negative integer")
    return number


def _number(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise TypeError("expected a number")
    return float(value)


def _obj(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise TypeError("expected an object")
    return value


def _datetime(value: Any) -> datetime:
    return datetime.fromisoformat(_str(value))


def _optional(validator: Validator) -> Validator:
    return lambda value: None if value is None else validator(value)


def _list_of(validator: Validator) -> Validator:
    def check(value: Any) -> list[Any]:
        if not isinstance(value, list):
            raise TypeError("expected a list")
        return [validator(item) for item in value]

    return check


def _check(
    args: Mapping[str, Any], required: Mapping[str, Validator], optional: Mapping[str, Validator] | None = None
) -> dict[str, Any]:
    """Validate ``args``; optional arguments default to ``None``."""
    optional = optional or {}
    unknown = set(args) - set(required) - set(optional)
    if unknown:
        raise InvalidRequest(f"unknown arguments: {sorted(unknown)}")
    result: dict[str, Any] = {}
    for name, validator in {**required, **{k: _optional(v) for k, v in optional.items()}}.items():
        if name not in args:
            if name in required:
                raise InvalidRequest(f"missing argument: {name}")
            result[name] = None
            continue
        try:
            result[name] = validator(args[name])
        except (TypeError, ValueError) as exc:
            raise InvalidRequest(f"invalid argument: {name}") from exc
    return result


def _check_ctx(
    ctx: Mapping[str, Any] | None, required: Mapping[str, Validator], optional: Mapping[str, Validator]
) -> dict[str, Any]:
    """Validate a write's ``ctx``: the identity fields plus the given ones."""
    if ctx is None:
        raise InvalidRequest("ctx is required")
    unknown = set(ctx) - _CTX_KEYS
    if unknown:
        raise InvalidRequest(f"unknown ctx keys: {sorted(unknown)}")
    return _check(
        {k: v for k, v in ctx.items() if k != "run_kind"},  # a client cannot choose the run kind
        {"actor": _str, **required},
        {"session_id": _str, "agent_type": _str, "tool_use_id": _str, **optional},
    )


_STR_LIST = _list_of(_str)


def _search_texts(value: Any) -> list[str]:
    texts: list[str] = _STR_LIST(value)
    if not 1 <= len(texts) <= MAX_EVIDENCE_TEXTS or not all(text.strip() for text in texts):
        raise ValueError("expected a few texts that are not blank")
    return texts


# Single writes: op -> arguments, all required; the names are the WriteService keywords. Everything a finished task
# leaves behind is written with record_report instead.
_WRITE_SPECS: dict[str, dict[str, Validator]] = {
    "create_question": {
        "template": _str,
        "params_schema": _obj,
        "categories": _STR_LIST,
        "volatile": _bool,
        "why_no_existing": _str,
    },
    "map_alias": {"phrasing": _str, "question_id": _str, "mapped_by": _str, "confidence": _number},
    "propose_term": {"source_term": _str, "target_term": _str, "definition": _str, "context": _str},
}


def _one_of(allowed: frozenset[str]) -> Validator:
    def check(value: Any) -> str:
        if _str(value) not in allowed:
            raise ValueError("expected one of the allowed values")
        return str(value)

    return check


# section of record_report -> (entry class, required fields, optional fields); field names are those of the class.
_REPORT_SECTIONS: dict[str, tuple[Callable[..., Any], dict[str, Validator], dict[str, Validator]]] = {
    "questions": (
        ReportQuestion,
        {"ref": _str, **_WRITE_SPECS["create_question"], "justification": _str},
        {},
    ),
    "aliases": (
        ReportAlias,
        {"phrasing": _str, "question": _str, "confidence": _number, "justification": _str},
        {},
    ),
    "sources": (
        ReportSource,
        {"ref": _str, "kind": _str, "location": _str, "trust": _str, "justification": _str},
        {},
    ),
    "answers": (
        ReportAnswer,
        {
            "step": _positive,
            "source": _str,
            "context_values": _obj,
            "content": _str,
            "verification": _str,
            "raw_capture_ids": _STR_LIST,
            "justification": _str,
        },
        {"valid_from": _datetime, "valid_to": _datetime, "supersedes": _str},
    ),
    "hypotheses": (
        ReportHypothesis,
        {
            "step": _positive,
            "statement": _str,
            "context_values": _obj,
            "outcome": _str,
            "raw_capture_ids": _STR_LIST,
            "justification": _str,
        },
        {"suspected_cause": _str},
    ),
    "lessons": (
        ReportLesson,
        {
            "step": _positive,
            "condition": _str,
            "content": _str,
            "context_values": _obj,
            "base_rate": _number,
            "verification": _str,
            "raw_capture_ids": _STR_LIST,
            "justification": _str,
        },
        {"derived_from": _STR_LIST, "supersedes": _str},
    ),
    "lesson_evidence": (
        ReportLessonEvidence,
        {
            "lesson": _str,
            "stance": _str,
            "began_at": _datetime,
            "verification": _str,
            "raw_capture_ids": _STR_LIST,
            "justification": _str,
        },
        {},
    ),
    "feedback": (
        dict,
        {"item_id": _str, "helped": _one_of(_HELPED), "verification": _one_of(_VERIFICATIONS)},
        {},
    ),
}


def _entry(
    place: str, value: Any, spec: tuple[Callable[..., Any], Mapping[str, Validator], Mapping[str, Validator]]
) -> Any:
    """One checked entry of a report; the error names its place."""
    build, required, optional = spec
    if not isinstance(value, dict):
        raise InvalidRequest(f"{place}: expected an object")
    try:
        return build(**_check(value, required, optional))
    except InvalidRequest as exc:
        raise InvalidRequest(f"{place}: {exc}") from exc


def _entries(place: str, value: Any, spec: Any) -> list[Any]:
    if not isinstance(value, list):
        raise InvalidRequest(f"{place}: expected a list")
    return [_entry(f"{place}[{i}]", item, spec) for i, item in enumerate(value)]


def _positives(value: Any) -> list[int]:
    if not isinstance(value, list):
        raise ValueError("expected a list")
    return [_positive(item) for item in value]


def _case_questions(value: Any) -> list[Any]:
    required = {"step": _positive, "question": _str, "asked": _str}
    optional = {"user_input": _str, "parent_steps": _positives, "parent_questions": _STR_LIST, "known_items": _STR_LIST}
    return _entries("questions", value, (ReportCaseQuestion, required, optional))


_REPORT_CASE = (
    ReportCase,
    {
        "task": _str,
        "language": _str,
        "questions": _case_questions,
        "success_criterion": _optional(_str),
        "criterion_set_at": _optional(_datetime),
        "verifiability": _str,
        "outcome": _str,
        "verification": _str,
        "raw_capture_ids": _STR_LIST,
        "categories": _STR_LIST,
        "justification": _str,
    },
    {"follows": _str},
)


def _parse_report(args: Mapping[str, Any]) -> tuple[Report, list[dict[str, Any]]]:
    """The entries to write and the usage feedback, which is recorded after them."""
    unknown = set(args) - {"case", *_REPORT_SECTIONS}
    if unknown:
        raise InvalidRequest(f"unknown arguments: {sorted(unknown)}")
    if "case" not in args:
        raise InvalidRequest("missing argument: case")
    sections = {name: _entries(name, args.get(name, []), spec) for name, spec in _REPORT_SECTIONS.items()}
    feedback = sections.pop("feedback")
    return Report(case=_entry("case", args["case"], _REPORT_CASE), **sections), feedback


def _is_transcript_path(path: Path) -> bool:
    return path.is_absolute() and path.suffix == ".jsonl"


def new_id(prefix: str) -> str:
    return f"{prefix.rstrip('_')}_{uuid.uuid4().hex}"


@dataclass(frozen=True)
class _Report:
    seq: int
    at: float
    session_id: str
    agent_type: str | None
    tool: str
    tool_use_id: str | None
    phase: str


class _Events(EventRecorder):
    """Event recorder that stamps every event with the daemon's run kind."""

    def __init__(self, *args: Any, run_kind: RunKind, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._run_kind = run_kind

    def record(self, type: Any, **kwargs: Any) -> None:  # signature of the base class
        kwargs["run_kind"] = self._run_kind
        super().record(type, **kwargs)


class _Writes(WriteService):
    """Write service whose raw captures (written by the transcript capturer) carry the daemon's run kind."""

    def __init__(self, *args: Any, run_kind: RunKind, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._run_kind = run_kind

    def append_raw_capture(self, ctx: WriteContext, **kwargs: Any) -> str:
        return super().append_raw_capture(replace(ctx, run_kind=self._run_kind), **kwargs)


class _RunStats:
    def __init__(self, statistics: Statistics, run_kind: RunKind) -> None:
        self._statistics = statistics
        self._run_kind = run_kind

    def item_stats(self, item_id: str) -> ItemStats:
        return self._statistics.item_stats(item_id, run_kind=self._run_kind)


@dataclass(frozen=True)
class _Capture:
    id: str
    language: str
    kind: RawKind
    content: str


def _evidence_page(captures: Sequence[_Capture], start: int, max_chars: int) -> dict[str, Any]:
    """One page of the rendered captures in a row.

    ``start`` and ``total_chars`` count over all of them; ``next_offset`` continues the reading and is ``None`` at the
    end. A page ends after a whole entry, unless one entry is longer than the page.
    """
    rendered = [render_evidence(capture.kind, capture.content) for capture in captures]
    text = "".join(rendered)
    end = page_end(text, start, max_chars)
    excerpts: list[dict[str, Any]] = []
    position = 0  # of the capture within ``text``
    for capture, content in zip(captures, rendered, strict=True):
        shown = content[max(start - position, 0) : max(end - position, 0)]
        position += len(content)
        if shown:
            excerpts.append({"id": capture.id, "language": capture.language, "content": shown})
    return {"excerpts": excerpts, "total_chars": len(text), "next_offset": end if end < len(text) else None}


def _evidence_matches(captures: Sequence[_Capture], texts: Sequence[str], max_chars: int) -> dict[str, Any]:
    """For each text the number of entries with it and the best of them; every text gets the same share of the page."""
    hits: list[list[tuple[_Capture, Hit]]] = [[] for _ in texts]
    for capture in captures:
        for found, new in zip(hits, find_evidence(capture.kind, capture.content, texts), strict=True):
            found += [(capture, hit) for hit in new]
    share = max(max_chars // len(texts), 1)
    return {
        "matches": [
            {"contains": text, "hits": len(found), "excerpts": _best_hits(found, share)}
            for text, found in zip(texts, hits, strict=True)
        ]
    }


def _best_hits(hits: Sequence[tuple[_Capture, Hit]], max_chars: int) -> list[dict[str, Any]]:
    """The strongest and then newest hits that fit in their original order.

    The best one is always shown in full: cutting it could hide that a check failed.
    """
    chosen: list[int] = []
    free = max_chars
    for index in sorted(range(len(hits)), key=lambda i: (hits[i][1].strength, i), reverse=True):
        size = len(hits[index][1].content)
        if chosen and size > free:
            break
        chosen.append(index)
        free -= size
    return [
        {
            "id": capture.id,
            "language": capture.language,
            "offset": hit.offset,
            "content": hit.content,
        }
        for capture, hit in (hits[index] for index in sorted(chosen))
    ]


def _remember(store: dict[str, Any], key: str, value: Any) -> None:
    store.pop(key, None)
    store[key] = value
    while len(store) > MAX_SESSIONS:
        del store[next(iter(store))]


def _record_dict(record: LessonRecord) -> dict[str, Any]:
    return {
        "standing": record.standing,
        "supports": record.supports,
        "contradicts": record.contradicts,
        "base_rate": record.base_rate,
    }


def _stats_dict(stats: ItemStats) -> dict[str, Any]:
    return {
        "retrieved": stats.retrieved,
        "exposures": stats.exposures,
        "returned": stats.returned,
        "used": stats.used,
        "helped": dict(stats.helped),
        "harmed": dict(stats.harmed),
        "confirmed": dict(stats.confirmed),
        "refuted": dict(stats.refuted),
        "last_used_at": stats.last_used_at.isoformat() if stats.last_used_at else None,
        "last_confirmed_at": stats.last_confirmed_at.isoformat() if stats.last_confirmed_at else None,
    }


def _path_step(step: PathStep) -> dict[str, Any]:
    """A step without its attempts, which ``get`` lists in full as the hypotheses of the case."""
    fields = asdict(step)
    del fields["attempts"]
    for solution in fields["solutions"]:
        solution["text"] = excerpt(solution["text"], SEARCH_EXCERPT_CHARS)
    return fields


def _item_id(candidate: Candidate) -> str | None:
    return candidate.item_id if candidate.item_id is not None else candidate.question_id


class MemoryOperations:
    def __init__(
        self,
        conn: sqlite3.Connection,
        settings: Settings,
        *,
        embedder: Embedder,
        reranker: Reranker,
        clock: Callable[[], datetime],
        monotonic: Callable[[], float],
    ) -> None:
        self._conn = conn
        self._settings = settings
        self._run_kind = settings.run_kind
        self._embedder = embedder
        self._reranker = reranker
        self._clock = clock
        self._monotonic = monotonic
        self._events = _Events(conn, clock=clock, new_id=new_id, run_kind=settings.run_kind)
        self._write = _Writes(conn, clock=clock, new_id=new_id, run_kind=settings.run_kind)
        self._statistics = Statistics(conn, clock=clock)
        self._stats = _RunStats(self._statistics, settings.run_kind)
        self._indexer = Indexer(conn, embedder)
        self._capturer = TranscriptCapturer(conn, write=self._write, events=self._events)
        self._reports: deque[_Report] = deque(maxlen=MAX_REPORTS)
        self._seq = 0
        self._last_case: dict[str, int] = {}
        self._last_reminder: dict[str, int] = {}
        self._work: dict[str, tuple[int, int]] = {}  # per session since the last case or reminder: calls, failed
        self._last_hint: dict[str, list[str]] = {}

    def handle(self, op: str, args: Mapping[str, Any], ctx: Mapping[str, Any] | None) -> Any:
        """Run one operation."""
        if op in _WRITE_SPECS:
            return self._write_op(op, args, ctx)
        if op == "record_report":
            return self.op_record_report(args, ctx)
        if op == "session_evidence":
            return self.op_session_evidence(args, ctx)
        method = getattr(self, f"op_{op}", None)
        if method is None:
            raise InvalidRequest("unknown op")
        return method(args)

    # ---- simple operations ---------------------------------------------------------------------

    def op_health(self, args: Mapping[str, Any]) -> dict[str, Any]:
        _check(args, {})
        version = self._conn.execute("pragma user_version").fetchone()[0]
        return {"status": "ok", "schema_version": version, "run_kind": self._run_kind}

    def op_embed(self, args: Mapping[str, Any]) -> dict[str, Any]:
        """The vectors of short texts, for a sibling project that compares its own texts. Nothing is read or stored.

        The number of texts is limited, because every other operation waits meanwhile."""
        texts = _check(args, {"texts": _STR_LIST})["texts"]
        if len(texts) > MAX_EMBED_TEXTS or any(len(text) > MAX_EMBED_CHARS for text in texts):
            raise InvalidRequest(f"at most {MAX_EMBED_TEXTS} texts with {MAX_EMBED_CHARS} characters each")
        return {"model": self._settings.embedding_model, "vectors": self._embedder.embed(texts) if texts else []}

    def op_register_session(self, args: Mapping[str, Any]) -> dict[str, Any]:
        p = _check(args, {"session_id": _str}, {"cc_version": _str, "agent_type": _str, "transcript_path": _str})
        with transaction(self._conn):
            self._conn.execute(
                "insert or ignore into session(id, cc_version, agent_type, started_at) values (?,?,?,?)",
                (p["session_id"], p["cc_version"], p["agent_type"], format_timestamp(self._clock())),
            )
            self._store_transcript_path(p["session_id"], p["transcript_path"])
        return {}

    def _store_transcript_path(self, session_id: str, transcript_path: str | None) -> None:
        """Remember where the session's transcript lives; anything but an absolute ``.jsonl`` path is ignored."""
        if transcript_path is None or not _is_transcript_path(Path(transcript_path)):
            return
        self._conn.execute("update session set transcript_path = ? where id = ?", (transcript_path, session_id))

    def op_lookup_terms(self, args: Mapping[str, Any]) -> dict[str, Any]:
        p = _check(args, {"text": _str})
        return {
            "terms": [
                {"source_term": t.source_term, "target_term": t.target_term, "status": t.status}
                for t in lookup_terms(self._conn, p["text"])
            ]
        }

    def op_capture(self, args: Mapping[str, Any]) -> dict[str, Any]:
        p = _check(args, {"session_id": _str, "transcript_path": _str}, {"last_assistant_message": _str})
        path = Path(p["transcript_path"])
        if not _is_transcript_path(path):
            raise InvalidRequest("invalid argument: transcript_path")
        with transaction(self._conn):
            self._conn.execute(
                "insert or ignore into session(id, cc_version, agent_type, started_at) values (?,NULL,NULL,?)",
                (p["session_id"], format_timestamp(self._clock())),
            )
            self._store_transcript_path(p["session_id"], p["transcript_path"])
        result = self._capturer.capture(p["session_id"], path, p["last_assistant_message"])
        self._add_work(p["session_id"], result.work)
        return {"new_bytes": result.new_bytes, "skipped": result.skipped}

    def op_session_evidence(self, args: Mapping[str, Any], ctx: Mapping[str, Any] | None) -> dict[str, Any]:
        """Capture the session's transcript up to now and list its transcript captures (ids and total length only).

        ``chars`` is the length as ``get_raw_evidence`` renders it, not the stored length.

        The session is the one of the ``pre`` report of this tool call (``ctx.tool_use_id``), else ``args.session_id``.
        """
        p = _check(args, {}, {"session_id": _str})
        c = _check(ctx or {}, {}, {"tool_use_id": _str})
        session_id: str | None = p["session_id"]
        report = self._find_report("session_evidence", c["tool_use_id"]) if c["tool_use_id"] is not None else None
        if report is not None:
            session_id = report.session_id
        row = (
            self._conn.execute("select transcript_path from session where id = ?", (session_id,)).fetchone()
            if session_id is not None
            else None
        )
        if session_id is None or row is None or row[0] is None:
            raise InvalidRequest("unknown session or no transcript path")
        self._add_work(session_id, self._capturer.capture(session_id, Path(row[0]), None).work)
        captures = self._conn.execute(
            "select id, content from raw_capture where session_id = ? and kind = 'transcript' "
            "order by byte_start, captured_at, id",
            (session_id,),
        ).fetchall()
        chars = sum(len(render_evidence("transcript", content)) for _, content in captures)
        return {"session_id": session_id, "capture_ids": [r[0] for r in captures], "chars": chars}

    # ---- hint and search -----------------------------------------------------------------------

    def op_hint(self, args: Mapping[str, Any]) -> dict[str, Any]:
        """The hint for a prompt, or ``None``. Silent (``hint_silent`` with reason ``timeout``) when computing took
        longer than ``hint_timeout_s`` or ended after the client's ``deadline`` (epoch seconds, optional): the client
        has stopped waiting, so nothing may be recorded as shown."""
        p = _check(args, {"session_id": _str, "prompt": _str}, {"deadline": _number})
        s = self._settings
        started = self._monotonic()
        now = self._clock()
        candidates = find_candidates(self._conn, self._embedder, p["prompt"], {}, limit=s.stage1_limit, now=now)
        scored = self._rank(p["prompt"], candidates, (), s.stage2_limit, now)
        terms = lookup_terms(self._conn, p["prompt"])
        text = build_hint(
            scored, terms, threshold=s.hint_threshold, max_items=s.hint_max_items, max_chars=s.hint_max_chars
        )
        session_id: str = p["session_id"]
        timed_out = self._monotonic() - started > s.hint_timeout_s or (
            p["deadline"] is not None and self._clock().timestamp() > p["deadline"]
        )
        with transaction(self._conn):
            if timed_out or text is None:
                self._events.record("hint_silent", session_id=session_id, reason="timeout" if timed_out else "no_match")
                _remember(self._last_hint, session_id, [])
                return {"text": None}
            lines = text.split("\n")
            shown: list[str] = []
            for position, item in enumerate(scored, start=1):
                c = item.candidate
                if c.item_id is not None and any(line.startswith(f"- {c.kind} {c.item_id}:") for line in lines):
                    shown.append(c.item_id)
                    self._events.record(
                        "shown_in_hint", session_id=session_id, item_id=c.item_id, rank=position, score=item.score
                    )
            _remember(self._last_hint, session_id, shown)
        return {"text": text}

    def op_search(self, args: Mapping[str, Any]) -> dict[str, Any]:
        p = _check(
            args,
            {"question": _str, "context": _obj, "limit": _positive},
            {"categories": _STR_LIST, "session_id": _str},
        )
        s = self._settings
        now = self._clock()
        candidates = find_candidates(
            self._conn, self._embedder, p["question"], p["context"], limit=s.stage1_limit, now=now
        )
        scored = self._rank(p["question"], candidates, p["categories"] or (), min(p["limit"], s.stage2_limit), now)
        session_id: str | None = p["session_id"]
        shown_before = set(self._last_hint.get(session_id, [])) if session_id is not None else set()
        best_question = next((i.candidate.question_id for i in scored if i.candidate.question_id is not None), None)
        with transaction(self._conn):
            self._events.record("question_asked", session_id=session_id, question_id=best_question)
            for position, c in enumerate(candidates, start=1):
                self._events.record(
                    "candidate",
                    session_id=session_id,
                    item_id=c.item_id,
                    question_id=c.question_id,
                    rank=position,
                    score=c.base_score,
                    payload={"kind": c.kind, "origin": c.origin},
                )
            for position, item in enumerate(scored, start=1):
                c = item.candidate
                self._events.record(
                    "scored",
                    session_id=session_id,
                    item_id=c.item_id,
                    question_id=c.question_id,
                    rank=position,
                    score=item.score,
                    payload={"signals": dict(item.signals)},
                )
                self._events.record(
                    "returned",
                    session_id=session_id,
                    item_id=c.item_id,
                    question_id=c.question_id,
                    rank=position,
                    score=item.score,
                )
                if c.item_id is not None and c.item_id in shown_before:
                    self._events.record("hint_followed", session_id=session_id, item_id=c.item_id)
        return {"items": [self._search_item(item) for item in scored]}

    def _rank(
        self, query: str, candidates: list[Candidate], categories: Any, limit: int, now: datetime
    ) -> list[Scored]:
        return rank(
            query,
            candidates,
            reranker=self._reranker,
            stats=self._stats,
            weights=DEFAULT_WEIGHTS,
            query_categories=categories,
            now=now,
            limit=limit,
            exploration_slots=self._settings.exploration_slots,
        )

    def _quarantined_answers(self, question_id: str) -> int:
        """How many answers wait in quarantine: such a question is not open, but its answers are not confirmed."""
        [count] = self._conn.execute(
            "select count(*) from q.answer where question_id = ? and status = 'active'", (question_id,)
        ).fetchone()
        return int(count)

    def _search_item(self, item: Scored) -> dict[str, Any]:
        """Enough to choose what to ``get``; the ranking itself saw the full texts, the events keep its signals."""
        c = item.candidate
        found: dict[str, Any] = {
            "id": _item_id(c),
            "kind": c.kind,
            "question_id": c.question_id,
            "title": excerpt(c.title, SEARCH_EXCERPT_CHARS),
            "text": excerpt(c.text, SEARCH_EXCERPT_CHARS),
            "verification": c.verification,
            "trust": c.trust,
        }
        if c.record is not None and c.item_id is not None:
            found |= _record_dict(c.record)
            previous = previous_versions(self._conn, c.item_id)
            found["refuted_versions"] = sum(version.record.standing == "refuted" for version in previous)
        if c.kind == "question" and c.question_id is not None:
            found["quarantined_answers"] = self._quarantined_answers(c.question_id)
        return found

    # ---- reading entries -----------------------------------------------------------------------

    def op_get(self, args: Mapping[str, Any]) -> dict[str, Any]:
        entry_id: str = _check(args, {"id": _str})["id"]
        if self._conn.execute("select 1 from question where id = ?", (entry_id,)).fetchone() is not None:
            return self._get_question(entry_id)
        row = self._conn.execute("select kind from memory_item where id = ?", (entry_id,)).fetchone()
        if row is not None and row[0] == "answer":
            return self._get_answer(entry_id)
        if row is not None and row[0] == "case":
            return self._get_case(entry_id)
        if row is not None:
            return self._get_lesson(entry_id)
        raise InvalidRequest("unknown id")

    def _get_question(self, question_id: str) -> dict[str, Any]:
        template, status, volatile, merged_into = self._conn.execute(
            "select template, status, volatile, merged_into from question where id = ?", (question_id,)
        ).fetchone()
        aliases = self._conn.execute(
            "select phrasing from alias where question_id = ? order by created_at, id", (question_id,)
        ).fetchall()
        answers = self._conn.execute(
            "select id from answer where question_id = ? and status = 'active' order by recorded_at, id",
            (question_id,),
        ).fetchall()
        lessons = self._conn.execute(
            "select id from lesson where question_id = ? and status = 'active' order by recorded_at, id",
            (question_id,),
        ).fetchall()
        return {
            "id": question_id,
            "kind": "question",
            "template": template,
            "status": status,
            "volatile": bool(volatile),
            "merged_into": merged_into,
            "aliases": [r[0] for r in aliases],
            "active_answer_ids": [r[0] for r in answers],
            "active_lesson_ids": [r[0] for r in lessons],
            "quarantined_answers": self._quarantined_answers(question_id),
        }

    def _get_answer(self, answer_id: str) -> dict[str, Any]:
        row = self._conn.execute(
            "select a.question_id, a.content, a.context_json, a.verification, a.status, a.valid_from, a.valid_to, "
            "a.recorded_at, a.invalidated_at, a.supersedes, s.kind, s.location, s.trust "
            "from answer a left join source s on s.id = a.source_id where a.id = ?",
            (answer_id,),
        ).fetchone()
        return {
            "id": answer_id,
            "kind": "answer",
            "question_id": row[0],
            "content": row[1],
            "context": json.loads(row[2]),
            "verification": row[3],
            "status": row[4],
            "validity": {"valid_from": row[5], "valid_to": row[6]},
            "recorded_at": row[7],
            "invalidated_at": row[8],
            "supersedes": row[9],
            "source": {"kind": row[10], "location": row[11], "trust": row[12]},
            "evidence": self._evidence_of(answer_id),
            "stats": _stats_dict(self._statistics.item_stats(answer_id, run_kind=self._run_kind)),
        }

    def _evidence_of(self, item_id: str) -> list[str]:
        """The evidence ids that the write of the item named."""
        row = self._conn.execute(
            "select evidence_json from protocol where target_id = ? and operation = 'create' order by at, id limit 1",
            (item_id,),
        ).fetchone()
        return json.loads(row[0]) if row else []

    def _get_lesson(self, lesson_id: str) -> dict[str, Any]:
        row = self._conn.execute(
            "select question_id, condition, content, applies_to_json, verification, status, version, supersedes, "
            "recorded_at, invalidated_at from lesson where id = ?",
            (lesson_id,),
        ).fetchone()
        record = lesson_record(self._conn, lesson_id)
        origins = self._conn.execute(
            "select case_id from lesson_origin where lesson_id = ? order by rowid", (lesson_id,)
        ).fetchall()
        cases = self._conn.execute(
            "select case_id, stance, began_at, verification, (select json_group_array(named.value) "
            "from protocol p, json_each(p.evidence_json) named where p.target_id = e.lesson_id "
            "and p.operation = 'change' and p.occasion = 'case:' || e.case_id and named.value <> e.case_id) "
            "from lesson_evidence e where lesson_id = ? order by began_at, rowid",
            (lesson_id,),
        ).fetchall()
        return {
            "id": lesson_id,
            "kind": "lesson",
            "question_id": row[0],
            "condition": row[1],
            "content": row[2],
            "context": json.loads(row[3]),
            "verification": row[4],
            **_record_dict(record),
            "uncounted": record.uncounted,
            "status": row[5],
            "version": row[6],
            "supersedes": row[7],
            "recorded_at": row[8],
            "invalidated_at": row[9],
            "origin_case_ids": [case_id for (case_id,) in origins],
            "evidence_cases": [
                {
                    "case_id": case_id,
                    "stance": stance,
                    "began_at": began_at,
                    "verification": verification,
                    "raw_capture_ids": json.loads(captures),
                }
                for case_id, stance, began_at, verification, captures in cases
            ],
            "previous_versions": [
                {
                    "id": version.id,
                    "condition": version.condition,
                    "content": version.content,
                    **_record_dict(version.record),
                }
                for version in previous_versions(self._conn, lesson_id)
            ],
            "evidence": self._evidence_of(lesson_id),
            "stats": _stats_dict(self._statistics.item_stats(lesson_id, run_kind=self._run_kind)),
        }

    def _get_case(self, case_id: str) -> dict[str, Any]:
        row = self._conn.execute(
            "select task, language, success_criterion, criterion_set_at, verifiability, outcome, verification, "
            "family_id, recorded_at, follows from task_case where id = ?",
            (case_id,),
        ).fetchone()
        hypotheses = self._conn.execute(
            "select id, question_id, statement, context_json, outcome, suspected_cause, position from hypothesis "
            "where case_id = ? order by recorded_at, id",
            (case_id,),
        ).fetchall()
        raw = self._conn.execute(
            "select cr.capture_id from case_raw cr join raw_capture r on r.id = cr.capture_id "
            "where cr.case_id = ? order by r.captured_at, r.id",
            (case_id,),
        ).fetchall()
        return {
            "id": case_id,
            "kind": "case",
            "task": row[0],
            "language": row[1],
            "criterion": {"text": row[2], "set_at": row[3]},
            "verifiability": row[4],
            "outcome": row[5],
            "verification": row[6],
            "family_id": row[7],
            "recorded_at": row[8],
            "follows": row[9],
            "decomposition": [_path_step(step) for step in solution_path(self._conn, case_id).steps],
            "hypotheses": [
                {
                    "id": h[0],
                    "question_id": h[1],
                    "statement": h[2],
                    "context": json.loads(h[3]),
                    "outcome": h[4],
                    "suspected_cause": h[5],
                    "step": None if h[6] is None else h[6] + 1,
                }
                for h in hypotheses
            ],
            "raw_capture_ids": [r[0] for r in raw],
            "stats": _stats_dict(self._statistics.item_stats(case_id, run_kind=self._run_kind)),
        }

    def op_get_raw_evidence(self, args: Mapping[str, Any]) -> dict[str, Any]:
        """Compact excerpts of raw captures (see ``capture.evidence``), at most ``MAX_EVIDENCE_CHARS`` per call: a page
        of the captures, or with ``contains`` the entries that hold the given texts."""
        p = _check(
            args,
            {"max_chars": _positive},
            {"capture_ids": _STR_LIST, "case_id": _str, "offset": _not_negative, "contains": _search_texts},
        )
        if p["capture_ids"] is None and p["case_id"] is None:
            raise InvalidRequest("capture_ids or case_id is required")
        if p["contains"] is not None and p["offset"] is not None:
            raise InvalidRequest("offset cannot be combined with contains")
        captures = self._raw_captures(p["capture_ids"] or [], p["case_id"])
        max_chars = min(p["max_chars"], MAX_EVIDENCE_CHARS)
        if p["contains"] is not None:
            return _evidence_matches(captures, p["contains"], max_chars)
        return _evidence_page(captures, p["offset"] or 0, max_chars)

    def _raw_captures(self, capture_ids: Sequence[str], case_id: str | None) -> list[_Capture]:
        """The named captures, then those of the case from old to new, each once; unknown ids are left out."""
        rows = self._conn.execute(
            "select c.id from case_raw r join raw_capture c on c.id = r.capture_id "
            "where r.case_id = ? order by c.rowid",
            (case_id,),
        ).fetchall()
        captures = []
        for capture_id in dict.fromkeys([*capture_ids, *(row[0] for row in rows)]):
            row = self._conn.execute(
                "select id, language, kind, content from raw_capture where id = ?", (capture_id,)
            ).fetchone()
            if row is not None:
                captures.append(_Capture(*row))
        return captures

    # ---- tool-call reports and the report reminder ---------------------------------------------

    def op_report_tool_call(self, args: Mapping[str, Any]) -> dict[str, Any]:
        p = _check(
            args,
            {"session_id": _str, "tool": _str, "phase": _str},
            {"agent_type": _str, "agent_id": _str, "tool_use_id": _str, "ok": _bool, "subagent_type": _str},
        )
        if p["phase"] not in _PHASES:
            raise InvalidRequest("invalid argument: phase")
        self._seq += 1
        agent_type = p["agent_type"]
        if p["tool"] == "Agent" and p["subagent_type"] == MEMORY_AGENT:
            agent_type = MEMORY_AGENT
        self._reports.append(
            _Report(self._seq, self._monotonic(), p["session_id"], agent_type, p["tool"], p["tool_use_id"], p["phase"])
        )
        return {}

    def op_report_due(self, args: Mapping[str, Any]) -> dict[str, Any]:
        """Whether the Stop hook should remind the reasoner to report the task; due by one of two rules.

        - **Memory rule:** the reasoner consulted the memory subagent and no case was recorded after that. A
          consultation is the ``pre`` report of an ``Agent(subagent_type=memory)`` call; it is covered by any case
          recorded after it started (during the call, by a backgrounded subagent, or in a later report consultation).
          The memory subagent's own tool calls never count, so its follow-up writes after ``record_report`` and the
          ``post`` report of the covered call cannot ask for a second report.
        - **Work rule (D19):** at least ``REMINDER_TOOL_CALLS`` tool calls or ``REMINDER_FAILED_RESULTS`` failed tool
          results were captured since the last case or reminder.

        Each reminder records a ``report_reminded`` event and resets both rules until the next consultation or work.
        """
        session_id: str = _check(args, {"session_id": _str})["session_id"]
        last_use = max(
            (r.seq for r in self._reports if r.session_id == session_id and self._is_consultation(r)), default=0
        )
        reason = self._memory_reason(session_id, last_use)
        calls, failed = self._work.get(session_id, (0, 0))
        if reason is None and (calls >= REMINDER_TOOL_CALLS or failed >= REMINDER_FAILED_RESULTS):
            reason = f"substantial work ({calls} tool calls, {failed} failed) but no case was recorded"
        if reason is None:
            return {"due": False, "reason": "no memory use and no substantial work since the last case or reminder"}
        now = format_timestamp(self._clock())
        with transaction(self._conn):
            self._conn.execute(
                "insert or ignore into session(id, cc_version, agent_type, started_at) values (?,NULL,NULL,?)",
                (session_id, now),
            )
            self._conn.execute("update session set reminder_issued_at = ? where id = ?", (now, session_id))
            self._events.record("report_reminded", session_id=session_id, reason=reason)
        self._seq += 1
        _remember(self._last_reminder, session_id, self._seq)
        self._work.pop(session_id, None)
        return {"due": True, "reason": reason}

    def _memory_reason(self, session_id: str, last_use: int) -> str | None:
        if last_use == 0 or last_use <= self._last_case.get(session_id, 0):
            return None
        if last_use <= self._last_reminder.get(session_id, 0):
            return None
        return "memory was used but no case was recorded"

    def _add_work(self, session_id: str, work: tuple[int, int]) -> None:
        calls, failed = self._work.get(session_id, (0, 0))
        _remember(self._work, session_id, (calls + work[0], failed + work[1]))

    @staticmethod
    def _is_consultation(report: _Report) -> bool:
        """The start of a consultation: the ``pre`` report of an ``Agent`` call to the memory subagent."""
        return report.phase == "pre" and report.tool == "Agent" and report.agent_type == MEMORY_AGENT

    # ---- writes --------------------------------------------------------------------------------

    def _write_op(self, op: str, args: Mapping[str, Any], ctx: Mapping[str, Any] | None) -> Any:
        params = _check(args, _WRITE_SPECS[op])
        context = self._context(op, ctx)
        self._authorize(op, context.actor, (ctx or {}).get("tool_use_id"))
        target_id: str = getattr(self._write, op)(context, **params)
        failed = self._run_post_write_steps(op, context, params, target_id)
        return {"id": target_id, "warning": f"post_write_failed: {', '.join(failed)}"} if failed else target_id

    def op_record_report(self, args: Mapping[str, Any], ctx: Mapping[str, Any] | None) -> dict[str, Any]:
        """Write a whole report in one transaction, then index it and record its usage feedback.

        The feedback consists of events only, so a mistyped item id gives a warning instead of discarding the report.
        """
        report, feedback = _parse_report(args)
        identity = self._identity("record_report", _check_ctx(ctx, {}, {}))
        self._authorize("record_report", identity.actor, (ctx or {}).get("tool_use_id"))
        result = record_report(self._write, identity, report)
        context = identity.context(f"case:{result.case}", report.case.justification)
        failed = self._after_report(context, report, result)
        self._case_recorded(context.session_id)
        failed += self._report_feedback(context, feedback)
        warning = {"warning": f"post_write_failed: {', '.join(failed)}"} if failed else {}
        return {**asdict(result), **warning}

    def _after_report(self, context: WriteContext, report: Report, result: ReportResult) -> list[str]:
        """Run the post-write steps of every entry; the failed ones as ``<place> <step>``."""
        entries: list[tuple[str, str, Mapping[str, Any], str]] = [
            *((f"questions[{i}]", "create_question", {}, id_) for i, id_ in enumerate(result.questions.values())),
            *((f"aliases[{i}]", "map_alias", {}, id_) for i, id_ in enumerate(result.aliases)),
            ("case", "record_case", {}, result.case),
            *(
                (f"answers[{i}]", "record_answer", {"verification": answer.verification}, written.id)
                for i, (answer, written) in enumerate(zip(report.answers, result.answers, strict=True))
            ),
            *((f"lessons[{i}]", "record_lesson", {}, id_) for i, id_ in enumerate(result.lessons)),
        ]
        return [
            f"{place} {step}"
            for place, op, params, target_id in entries
            for step in self._run_post_write_steps(op, context, params, target_id)
        ]

    def _report_feedback(self, context: WriteContext, feedback: Sequence[Mapping[str, Any]]) -> list[str]:
        """Record the feedback of a report; the entries that failed."""
        failed = []
        for i, entry in enumerate(feedback):
            step = partial(self._record_feedback, context.session_id, entry)
            if not self._post_write("record_usage_feedback", context, entry["item_id"], "feedback", step):
                failed.append(f"feedback[{i}] {entry['item_id']}")
        return failed

    def _record_feedback(self, session_id: str | None, feedback: Mapping[str, Any]) -> None:
        item_id, helped = feedback["item_id"], feedback["helped"]
        if self._conn.execute("select 1 from memory_item where id = ?", (item_id,)).fetchone() is None:
            raise LookupError("unknown item")
        with transaction(self._conn):
            self._events.record(
                "feedback",
                session_id=session_id,
                item_id=item_id,
                payload={"helped": helped, "verification": feedback["verification"]},
            )
            if helped == "yes":
                self._events.record("used", session_id=session_id, item_id=item_id)

    def _case_recorded(self, session_id: str | None) -> None:
        """The Stop hook needs no reminder for anything before this case."""
        session = cast(str, session_id)  # an authorized write always has the session of its hook report
        self._seq += 1
        _remember(self._last_case, session, self._seq)
        self._work.pop(session, None)

    def _run_post_write_steps(
        self, op: str, context: WriteContext, params: Mapping[str, Any], target_id: str
    ) -> list[str]:
        """Run the steps of one committed write and return the names of the failed ones."""
        steps = self._post_write_steps(op, context, params, target_id)
        return [name for name, step in steps if not self._post_write(op, context, target_id, name, step)]

    def _post_write_steps(
        self, op: str, context: WriteContext, params: Mapping[str, Any], target_id: str
    ) -> list[tuple[str, Callable[[], None]]]:
        """The named steps that follow a committed write (indexing, family assignment, capture, events)."""
        if op == "create_question":
            return [("indexing", lambda: self._indexer.index_question(target_id))]
        if op == "map_alias":
            return [("indexing", lambda: self._indexer.index_alias(target_id))]
        if op == "record_case":
            return [
                ("indexing", lambda: self._indexer.index_case(target_id)),
                ("family", lambda: self._assign_family(context, target_id)),
                ("capture", lambda: self._capture_up_to_now(context.session_id)),  # earlier work must not count later
            ]
        if op == "record_lesson":
            return [("indexing", lambda: self._indexer.index_lesson(target_id))]
        if op == "record_answer" and params["verification"] in ("logic", "human"):
            return [("event", lambda: self._record_confirmed(context, target_id, params["verification"]))]
        return []

    def _record_confirmed(self, context: WriteContext, answer_id: str, verification: str) -> None:
        payload = {"verification": verification}
        self._events.record("confirmed", session_id=context.session_id, item_id=answer_id, payload=payload)

    def _post_write(self, op: str, context: WriteContext, target_id: str, name: str, step: Callable[[], None]) -> bool:
        """Run one step after a committed write; False if it failed.

        The write stands, so a failure (e.g. the GPU running out of memory while embedding) must not become an
        ``internal`` error: the caller would retry and duplicate the write. It is logged (op, step, exception class)
        and recorded as a ``post_write_failed`` event (ids and exception class, never content), unless the database
        refuses that event too.
        """
        try:
            step()
        except Exception as exc:
            log.warning("op=%s status=post_write_failed step=%s error=%s", op, name, type(exc).__name__)
            try:
                self._events.record(
                    "post_write_failed",
                    session_id=context.session_id,
                    reason=name,
                    payload={"op": op, "target_id": target_id, "error": type(exc).__name__},
                )
            except sqlite3.Error as event_exc:
                log.warning("op=%s status=event_failed step=%s error=%s", op, name, type(event_exc).__name__)
            return False
        return True

    def _assign_family(self, context: WriteContext, case_id: str) -> None:
        family = find_family(self._conn, self._embedder, case_id, threshold=self._settings.family_threshold)
        if family is not None:
            service = replace(
                context,
                actor="service",
                occasion=f"case:{case_id}",
                justification="automatic task family assignment",
                evidence=(),
            )
            self._write.assign_family(service, case_id=case_id, family_id=family)

    def _capture_up_to_now(self, session_id: str | None) -> None:
        row = self._conn.execute("select id, transcript_path from session where id = ?", (session_id,)).fetchone()
        if row is not None and row[1] is not None:
            self._capturer.capture(row[0], Path(row[1]), None)

    def _context(self, op: str, ctx: Mapping[str, Any] | None) -> WriteContext:
        c = _check_ctx(ctx, {"occasion": _str, "justification": _str}, {"evidence": _STR_LIST})
        return self._identity(op, c).context(c["occasion"], c["justification"], tuple(c["evidence"] or ()))

    def _identity(self, op: str, ctx: Mapping[str, Any]) -> WriteIdentity:
        """Who writes; session and agent come from the hook's report of this tool call if there is one."""
        session_id, agent_type = ctx["session_id"], ctx["agent_type"]
        report = self._find_report(op, ctx["tool_use_id"]) if ctx["tool_use_id"] or session_id is None else None
        if report is not None:
            session_id, agent_type = report.session_id, report.agent_type
        return WriteIdentity(actor=ctx["actor"], session_id=session_id, agent_type=agent_type, run_kind=self._run_kind)

    def _authorize(self, op: str, actor: str, tool_use_id: str | None) -> None:
        """Accept a write only with the hook's ``pre`` report of this tool call from the actor's agent (module doc).

        Reasons never echo request values. A missing report raises ``AwaitingReport`` (retried by the server); a
        mismatching one cannot change and is rejected at once.
        """
        if actor in _UNSTAMPED_ACTORS:
            return
        if tool_use_id is None:
            raise WriteRejected("not authorized: no tool_use_id")
        report = self._find_report(op, tool_use_id)
        if report is None:
            raise AwaitingReport("not authorized: no hook report for this tool call")
        if report.tool != f"{MEMORY_TOOL_PREFIX}{op}":
            raise WriteRejected("not authorized: the hook report is for another tool")
        if report.agent_type != actor:
            raise WriteRejected("not authorized: the hook report is from another agent")

    def _find_report(self, op: str, tool_use_id: str | None) -> _Report | None:
        """The ``pre`` report of this tool call: by tool-use id, else the latest one for this tool within 10 s."""
        now = self._monotonic()
        for report in reversed(self._reports):
            if report.phase != "pre":
                continue
            if tool_use_id is not None:
                if report.tool_use_id == tool_use_id:
                    return report
            elif now - report.at > RECENT_PRE_REPORT_S:
                return None
            elif report.tool == f"{MEMORY_TOOL_PREFIX}{op}":
                return report
        return None
