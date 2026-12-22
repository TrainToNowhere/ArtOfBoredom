"""Retrieval stage 2: ranking of stage-1 candidates by relevance, verification, trust, proven usefulness and recency.

``score = sum(w_i * s_i) / sum(w_i)`` over the *applicable* signals, so every score lies in [0, 1]. Verified knowledge
(logic > human > self > none) and proven usefulness (Wilson lower bound, so small samples do not win) outrank merely
similar entries; recency only matters for volatile questions. The last ``exploration_slots`` positions go to
candidates with fewer than ``_EXPLORATION_EXPOSURES`` exposures so that new entries can surface and collect statistics.

``DEFAULT_WEIGHTS`` are initial estimates. They are NOT calibrated; calibration needs evaluation data (stage 3).
"""

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from silly_questions.events.statistics import ItemStats, wilson_lower_bound
from silly_questions.retrieval.candidates import Candidate
from silly_questions.retrieval.models import Reranker

_EXPLORATION_EXPOSURES = 3
_HALF_LIFE_DAYS = 180.0
_VERIFICATION = {"logic": 1.0, "human": 0.9, "self": 0.3, "none": 0.1}
_TRUST = {"high": 1.0, "medium": 0.6, "low": 0.2, "unknown": 0.2}
_VERIFIED_SHARE = 0.7
_SELF_SHARE = 0.3
_SIGNALS = ("rerank", "category", "verification", "trust", "proven", "recency")


@dataclass(frozen=True)
class SignalWeights:
    rerank: float
    category: float
    verification: float
    trust: float
    proven: float
    recency: float


# Uncalibrated initial estimates (see module docstring).
DEFAULT_WEIGHTS = SignalWeights(rerank=0.5, category=0.05, verification=0.15, trust=0.1, proven=0.15, recency=0.05)


class StatsProvider(Protocol):
    def item_stats(self, item_id: str) -> ItemStats: ...


@dataclass(frozen=True)
class Scored:
    candidate: Candidate
    score: float
    signals: Mapping[str, float]


def _clamp(value: float) -> float:
    return min(1.0, max(0.0, value))


def _jaccard(left: Sequence[str], right: Sequence[str]) -> float:
    a, b = set(left), set(right)
    return len(a & b) / len(a | b) if a | b else 0.0


def _recency(candidate: Candidate, now: datetime) -> float:
    if not candidate.volatile:
        return 1.0
    age_days = max(0.0, (now - candidate.created_at).total_seconds() / 86400.0)
    return math.pow(0.5, age_days / _HALF_LIFE_DAYS)


def _proven(stats: ItemStats) -> float:
    exposures = stats.exposures
    verified = min(exposures, stats.helped.get("logic", 0) + stats.helped.get("human", 0))
    self_assessed = min(exposures, stats.helped.get("self", 0))
    return _clamp(
        _VERIFIED_SHARE * wilson_lower_bound(verified, exposures)
        + _SELF_SHARE * wilson_lower_bound(self_assessed, exposures)
    )


def _score(
    candidate: Candidate,
    rerank: float,
    stats: ItemStats | None,
    weights: SignalWeights,
    query_categories: Sequence[str],
    now: datetime,
) -> tuple[float, dict[str, float]]:
    is_question = candidate.kind == "question"
    values = dict.fromkeys(_SIGNALS, 0.0)
    applicable = {"rerank", "recency"}
    values["rerank"] = _clamp(rerank)
    values["recency"] = _recency(candidate, now)
    if query_categories:
        applicable.add("category")
        values["category"] = _jaccard(candidate.categories, query_categories)
    if not is_question:
        applicable.update(("verification", "proven"))
        values["verification"] = _VERIFICATION[candidate.verification or "none"]
        if stats is not None:
            values["proven"] = _proven(stats)
        if candidate.trust is not None:
            applicable.add("trust")
            values["trust"] = _TRUST[candidate.trust]
    total = sum(getattr(weights, name) for name in applicable)
    if total <= 0.0:
        return 0.0, values
    weighted = sum(getattr(weights, name) * values[name] for name in applicable)
    return _clamp(weighted / total), values


def rank(
    query: str,
    candidates: Sequence[Candidate],
    *,
    reranker: Reranker,
    stats: StatsProvider,
    weights: SignalWeights,
    query_categories: Sequence[str],
    now: datetime,
    limit: int,
    exploration_slots: int,
) -> list[Scored]:
    """Rank ``candidates`` (at most ``limit``); the last ``exploration_slots`` positions are reserved for new items.

    Ties are broken by input order. Statistics are requested only for candidates with an ``item_id``; question
    candidates carry no knowledge and are never exploration-eligible.
    """
    if not candidates or limit < 1:
        return []
    rerank_scores = reranker.score(query, [f"{c.title}\n{c.text}" for c in candidates])
    scored: list[Scored] = []
    exposures: list[int] = []
    for candidate, rerank_score in zip(candidates, rerank_scores, strict=True):
        item_stats = stats.item_stats(candidate.item_id) if candidate.item_id is not None else None
        exposures.append(item_stats.exposures if item_stats is not None else 0)
        score, values = _score(candidate, rerank_score, item_stats, weights, query_categories, now)
        scored.append(Scored(candidate, score, {**values, "exploration": 0.0}))
    order = sorted(range(len(scored)), key=lambda i: (-scored[i].score, i))
    slots = min(max(exploration_slots, 0), limit)
    normal = order[: limit - slots]
    rest = order[limit - slots :]
    explorers = [i for i in rest if scored[i].candidate.kind != "question" and exposures[i] < _EXPLORATION_EXPOSURES][
        :slots
    ]
    fillers = [i for i in rest if i not in explorers][: slots - len(explorers)]
    result = [scored[i] for i in normal + fillers]
    result.extend(
        Scored(scored[i].candidate, scored[i].score, {**scored[i].signals, "exploration": 1.0}) for i in explorers
    )
    return result
