"""Hint for the UserPromptSubmit hook: glossary lookup and a short, content-free hint text.

The hint names ids, titles and verification only (a lesson by its condition and standing), never entry content, so the
reasoner is not flooded with knowledge; details come from the ``memory`` subagent.

Term matching: ``source_term`` is matched case-insensitively (Unicode simple case folding via ``re.IGNORECASE``)
as a whole word: the match must not be preceded or followed by a word character (letter, digit or underscore,
Unicode-aware). "Anmeldung" matches in "Die Anmeldung schlägt fehl" but not in "Anmeldungen". Whitespace inside a
multi-word term matches any run of whitespace.
"""

import re
import sqlite3
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from silly_questions.retrieval.candidates import Candidate
from silly_questions.retrieval.ranking import Scored

_TITLE_MAX = 120
_HEADER = "Memory has possibly relevant entries; get details from the `memory` subagent."


@dataclass(frozen=True)
class TermMatch:
    source_term: str
    target_term: str
    status: Literal["proposed", "accepted"] = "accepted"


def _pattern(term: str) -> re.Pattern[str]:
    body = r"\s+".join(re.escape(part) for part in term.split())
    return re.compile(rf"(?<!\w){body}(?!\w)", re.IGNORECASE)


def lookup_terms(conn: sqlite3.Connection, text: str) -> list[TermMatch]:
    """Accepted and proposed glossary terms occurring in ``text``; accepted first, then by source term."""
    rows = conn.execute(
        "select source_term, target_term, status from term order by status = 'accepted' desc, source_term, "
        "target_term, id"
    ).fetchall()
    matches = [
        TermMatch(source, target, status)
        for source, target, status in rows
        if source.strip() and _pattern(source).search(text)
    ]
    return list(dict.fromkeys(matches))


def _clean(value: str) -> str:
    """Replace control and line-separator characters by spaces, collapse whitespace, cap at 120 characters."""
    chars = (
        " " if unicodedata.category(ch).startswith("C") or unicodedata.category(ch) in ("Zl", "Zp") else ch
        for ch in value
    )
    cleaned = " ".join("".join(chars).split())
    return cleaned if len(cleaned) <= _TITLE_MAX else cleaned[: _TITLE_MAX - 1] + "…"


def _is_shown(candidate: Candidate) -> bool:
    refuted = candidate.record is not None and candidate.record.standing == "refuted"
    return candidate.kind != "question" and not refuted


def _status(candidate: Candidate) -> str:
    if candidate.record is not None:
        return f"standing: {candidate.record.summary}"
    return f"verification: {candidate.verification or 'none'}"


def build_hint(
    scored: Sequence[Scored],
    terms: Sequence[TermMatch],
    *,
    threshold: float,
    max_items: int,
    max_chars: int,
) -> str | None:
    """Hint text, or ``None`` if neither a shown item reaches ``threshold`` nor a term matches.

    Only answers, cases and lessons that are not refuted are shown. Whole lines are dropped from the end until the
    text fits ``max_chars``; ``None`` if nothing but the header would remain.
    """
    shown = [s for s in scored if _is_shown(s.candidate) and s.score >= threshold][: max(max_items, 0)]
    lines = [
        f"- {s.candidate.kind} {_clean(s.candidate.item_id or '?')}: {_clean(s.candidate.title)} "
        f"({_status(s.candidate)})"
        for s in shown
    ]
    lines.extend(
        f"Glossary: {_clean(t.source_term)} → {_clean(t.target_term)}"
        + (" (proposed)" if t.status == "proposed" else "")
        for t in terms
    )
    if not lines:
        return None
    lines.insert(0, _HEADER)
    while len(lines) > 1 and len("\n".join(lines)) > max_chars:
        lines.pop()
    if len(lines) == 1:
        return None
    return "\n".join(lines)
