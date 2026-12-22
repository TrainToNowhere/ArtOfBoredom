"""Reframe operator (CONCEPT_LONG.md §5, step 6).

After N failed correction attempts (default 3), the machine changes the
question along one axis: different API, different version, different data
type, different assumption. The old hypothesis goes to the negative archive.
The loop restarts with the new question.

Includes:
- Cluster guard: never repeat a question already asked in this session/cluster.
- Negative archive check: loads refuted hypotheses so mistakes are not repeated.
- Optional LLM rephrasing: if provided, reformulates one testable element.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable


@dataclass
class ReframePlan:
    new_question: str
    axis: str  # api | version | dtype | assumption
    old_hypothesis: str
    reason: str


class ReframeOperator:
    def __init__(
        self,
        max_attempts: int = 3,
        rephrase_fn: Callable[[str, str, str, list[dict]], str] | None = None,
    ):
        self.max_attempts = max_attempts
        self.rephrase_fn = rephrase_fn
        self.seen_questions: set[str] = set()

    def should_reframe(self, attempts: int) -> bool:
        return attempts >= self.max_attempts

    def reframe(
        self,
        question: str,
        hypothesis: str,
        failure_reason: str,
        memory: Any,  # QuestionMemory, for negative archive
        parent_id: str | None = None,
        spec_hash: str = "",
    ) -> ReframePlan:
        self.seen_questions.add(question.strip().lower())
        axis = self._pick_axis(failure_reason)

        # Archive the old hypothesis first
        memory.add_negative(
            question=question,
            hypothesis=hypothesis,
            reason=failure_reason,
            parent_id=parent_id,
            spec_hash=spec_hash,
        )

        negatives = memory.negatives_for(question, spec_hash=spec_hash)
        new_question = ""
        if self.rephrase_fn is not None:
            try:
                new_question = self.rephrase_fn(question, axis, failure_reason, negatives).strip()
            except Exception:  # noqa: BLE001
                new_question = ""

        if not new_question or new_question.lower() in self.seen_questions:
            new_question = self._rephrase(question, axis)

        # Cluster guard: if still already seen, switch axis
        if new_question.lower() in self.seen_questions:
            for alt_axis in ("assumption", "dtype", "api", "version"):
                candidate = self._rephrase(question, alt_axis)
                if candidate.lower() not in self.seen_questions:
                    axis = alt_axis
                    new_question = candidate
                    break

        self.seen_questions.add(new_question.lower())
        return ReframePlan(
            new_question=new_question,
            axis=axis,
            old_hypothesis=hypothesis,
            reason=failure_reason,
        )

    def _pick_axis(self, reason: str) -> str:
        r = reason.lower()
        if any(
            w in r
            for w in (
                "import",
                "module not found",
                "no module named",
                "modulenotfounderror",
                "no attribute",
                "api",
                "endpoint",
            )
        ):
            return "api"
        if any(w in r for w in ("version", "deprecated", "unsupported", "too old", "too new")):
            return "version"
        if any(w in r for w in ("type", "expected", "got", "cannot convert", "mismatch", "typeerror")):
            return "dtype"
        return "assumption"

    def _rephrase(self, question: str, axis: str) -> str:
        """Change one testable element of the question along the axis."""
        q = question.strip()
        for suffix in (
            " (try a different API / library)",
            " (try a different version)",
            " (try a different data type)",
            " (challenge the underlying assumption)",
        ):
            if q.endswith(suffix):
                q = q[: -len(suffix)]
        if axis == "api":
            return q + " (try a different API / library)"
        if axis == "version":
            return q + " (try a different version)"
        if axis == "dtype":
            return q + " (try a different data type)"
        return q + " (challenge the underlying assumption)"
