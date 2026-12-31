"""Literal types shared by the storage layer."""

from dataclasses import dataclass
from typing import Literal

Verification = Literal["logic", "human", "self", "none"]
Trust = Literal["high", "medium", "low", "unknown"]
# "service" = deterministic automatic daemon operations such as task-family assignment.
Actor = Literal["memory", "curator", "human", "hook", "service"]
Operation = Literal["create", "change", "invalidate", "merge", "split", "promote", "purge", "raw_capture"]
RunKind = Literal["real", "evaluation"]
Verifiability = Literal["logic", "human", "none"]
Outcome = Literal["success", "failure", "partial", "open"]
HypothesisOutcome = Literal["confirmed", "refuted", "open"]
Language = Literal["de", "en", "und"]
MappedBy = Literal["exact", "memory", "human"]
RawKind = Literal["transcript", "stop_snapshot"]
Stance = Literal["supports", "contradicts"]  # what a case showed about a lesson
Standing = Literal["untested", "open", "confirmed", "refuted"]  # of a lesson, calculated from its evidence
ItemKind = Literal["answer", "case", "lesson"]


@dataclass(frozen=True)
class Redaction:
    kind: str
    start: int
    end: int
