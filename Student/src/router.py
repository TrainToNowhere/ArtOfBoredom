"""Theme router (CONCEPT_LONG §4.5 / §6.2).

Not an LLM: embedding similarity to canonical-theme centroids + threshold.
Deterministic, cheap, fails in a hard way (fallback to the global index).

Themes EMERGE as a side effect of consolidation: each canonical key is a theme
labelled by its building-block name; the centroid is the mean of its members'
question embeddings. Routing happens BEFORE the dense search: if the nearest
theme centroid has confidence >= route_threshold, the search is restricted to
that sub-index; otherwise the global index is used (router never becomes a
ceiling).
"""

from __future__ import annotations

import math
from typing import Any

from memory import QEntry


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


class Router:
    def __init__(
        self,
        embedder: Any,
        route_threshold: float = 0.55,
        min_theme_members: int = 1,
    ):
        self.embedder = embedder
        self.route_threshold = route_threshold
        self.min_theme_members = min_theme_members
        self.themes: dict[str, list[str]] = {}   # canonical -> [entry ids]
        self.centroids: dict[str, list[float]] = {}  # canonical -> centroid vec

    # ------------------------------------------------------------- build

    def rebuild(self, entries: list[QEntry]) -> None:
        """Recompute themes (by canonical key) and their centroids."""
        self.themes = {}
        for e in entries:
            self.themes.setdefault(e.canonical, []).append(e.id)

        self.centroids = {}
        by_canon: dict[str, list[list[float]]] = {}
        for e in entries:
            vec = self.embedder.embed(e.question) or []
            if not vec:
                continue
            by_canon.setdefault(e.canonical, []).append(vec)
        for key, vecs in by_canon.items():
            n = len(vecs)
            centroid = [sum(v[i] for v in vecs) / n for i in range(len(vecs[0]))]
            self.centroids[key] = centroid

    # ------------------------------------------------------------- route

    def route(self, question: str) -> tuple[str | None, float]:
        """Return (theme_key, confidence) for the best-matching theme."""
        if not self.centroids:
            return None, 0.0
        q_vec = self.embedder.embed(question)
        if q_vec is None:
            return None, 0.0
        best_key: str | None = None
        best_sim = 0.0
        for key, cent in self.centroids.items():
            if len(self.themes.get(key, [])) < self.min_theme_members:
                continue
            sim = _cosine(q_vec, cent)
            if sim > best_sim:
                best_sim = sim
                best_key = key
        if best_key is not None and best_sim >= self.route_threshold:
            return best_key, best_sim
        return None, best_sim

    def members_for(self, theme: str) -> set[str]:
        return set(self.themes.get(theme, []))

    def stats(self) -> dict[str, Any]:
        return {
            "n_themes": len(self.centroids),
            "theme_sizes": {k: len(v) for k, v in self.themes.items()},
        }
