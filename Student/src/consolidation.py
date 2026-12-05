"""Consolidation — background process that keeps the memory sharp.

1. Cluster paraphrased questions → canonical key (exact hash + embedding centroid).
2. Promote confirmed links, burden refuted ones.
3. Degrade only refuted — never untested (0/0).
4. Forget (delete) after time + lack of use.

Unconfirmed is not false. Forgetting is functional, not a defect.
The canonical key lives on the cluster, not on the paraphrase (CONCEPT_LONG §4.1).
"""

from __future__ import annotations

import math
from typing import Any

from memory import QuestionMemory, QEntry, make_canonical

# Cosine threshold for joining an existing cluster (anisotropy-safe, §4.5).
# Measured on qwen3-embedding:0.6b: real paraphrases score 0.73-0.87.
CLUSTER_SIM_THRESHOLD = 0.78


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


class Consolidator:
    def __init__(self, memory: QuestionMemory, embedder: Any | None = None):
        self.memory = memory
        self.embedder = embedder

    def run(self) -> dict[str, int]:
        """One consolidation pass. Returns stats of what changed."""
        stats = {"clusters_formed": 0, "promoted": 0, "degraded": 0, "forgotten": 0}

        # 1. Group entries into clusters (by canonical key)
        clusters = self._cluster()
        stats["clusters_formed"] = len(clusters)

        # 2. For each cluster, merge in confirmed evidence
        for ids in clusters:
            members = [self.memory._index[i] for i in ids if i in self.memory._index]
            confirmed = [m for m in members if m.status == "confirmed"]
            if len(confirmed) > 1:
                total = max(m.n_confirmed for m in confirmed)
                best = max(confirmed, key=lambda m: m.n_confirmed)
                for m in confirmed:
                    if m is not best and m.n_confirmed < total:
                        m.n_confirmed = total
                        stats["promoted"] += 1

        # 2b. Proof-based building-block merge (CONCEPT_LONG §4.1/§5):
        #     the verbatim test file IS the building-block definition.
        #     Entries verified against the same test suite belong to one cluster.
        by_test: dict[str, list[QEntry]] = {}
        import re as _re
        for entry in self.memory._index.values():
            if entry.status != "confirmed":
                continue
            for cmd in entry.tests or []:
                m = _re.search(r"(\w+\.py)\b", cmd)
                if m and ("unittest" in cmd or "pytest" in cmd):
                    by_test.setdefault(m.group(1), []).append(entry)
                    break
        for _tf, members in by_test.items():
            if len(members) < 2:
                continue
            leader = max(members, key=lambda e: e.n_confirmed)
            leader_key = leader.canonical
            for e in members:
                if e is leader:
                    continue
                old_key = e.canonical
                e.canonical = leader_key
                self.memory._canonical_index[leader_key] = leader.id
                self.memory._canonical_index.pop(old_key, None)
                if e.id in self.memory._canonical_index.values():
                    # point the old key at the leader too (dedupe mapping)
                    pass
                leader.n_confirmed += e.n_confirmed
                stats["promoted"] += 1
        if by_test:
            self.memory._rewrite()

        # 3. Degrade only refuted (burden n_rejected)
        for entry in self.memory._index.values():
            if entry.status == "rejected" and entry.n_rejected >= 2:
                stats["degraded"] += 1

        # 4. Forget: delete refuted entries with high n_rejected
        to_delete = []
        for entry in self.memory._index.values():
            if entry.status == "rejected" and entry.n_rejected >= 3:
                to_delete.append(entry)

        for entry in to_delete:
            qid = entry.id
            canonical = entry.canonical
            del self.memory._index[qid]
            if canonical in self.memory._canonical_index:
                del self.memory._canonical_index[canonical]
            stats["forgotten"] += 1

        if to_delete:
            self.memory._rewrite()

        return stats

    def _cluster(self) -> list[list[str]]:
        """Group entries with the same canonical key. Returns clusters of IDs."""
        groups: dict[str, list[str]] = {}
        for entry in self.memory._index.values():
            groups.setdefault(entry.canonical, []).append(entry.id)
        return [ids for ids in groups.values() if len(ids) > 1]

    # ---------------------------------------------------------------- canonical assignment

    def assign_canonical(self, entry: QEntry) -> str:
        """Assign or confirm a canonical key for an entry.

        Order:
        1. Exact canonical match (make_canonical) -> reuse.
        2. Embedding similarity to existing canonical centroids >= threshold
           (CONCEPT_LONG §4.4: paraphrase -> canonical via cluster promotion).
        3. Otherwise: a fresh canonical key.
        """
        # 1. Fast path: existing entry with same canonical key
        exact = make_canonical(entry.question)
        existing = self.memory.by_canonical(exact)
        if existing is not None and existing.id != entry.id:
            # Merge: keep the canonical key, keep the more-confirmed entry
            if entry.n_confirmed > existing.n_confirmed:
                self.memory._canonical_index[exact] = entry.id
            return exact

        # 2. Embedding path (only if we have an embedder and existing entries)
        if self.embedder is not None and self.memory.count() > 0:
            q_vec = self.embedder.embed(entry.question)
            if q_vec is not None:
                best_key: str | None = None
                best_sim = 0.0
                seen_keys: dict[str, list[float]] = {}
                for e in self.memory._index.values():
                    if e.canonical in seen_keys:
                        centroid = seen_keys[e.canonical]
                    else:
                        vec = self.embedder.embed(e.question) or []
                        if not vec:
                            continue
                        centroid = vec
                        seen_keys[e.canonical] = vec
                    sim = _cosine(q_vec, centroid)
                    if sim > best_sim:
                        best_sim = sim
                        best_key = e.canonical
                if best_key is not None and best_sim >= CLUSTER_SIM_THRESHOLD:
                    return best_key

        # 3. Fresh canonical key
        return exact
