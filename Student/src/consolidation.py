"""Consolidation — background process that keeps the memory sharp (CONCEPT_LONG §4.4).

1. Cluster paraphrased questions → canonical key (exact hash + spec/embedding centroid).
2. Pool evidence per spec (idempotent), burden refuted ones.
3. Degrade only refuted — never untested (0/0).
4. Forget (delete) after time + lack of use (confirmed low-proof entries; QA
   fast, traces slow); untested entries are DEPRIORITIZED, never deleted.

Unconfirmed is not false. Forgetting is functional, not a defect.
The canonical key lives on the cluster, not on the paraphrase (§4.1).
"""

from __future__ import annotations

import datetime as dt
import json
import math
import re
from typing import Any, Callable

from memory import QuestionMemory, QEntry, make_canonical

# Measured on qwen3-embedding:0.6b: real paraphrases score 0.73-0.87.
CLUSTER_SIM_THRESHOLD = 0.78


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def _iso(ts: str, default: dt.datetime | None = None) -> dt.datetime:
    if not ts:
        return default or dt.datetime.now(dt.timezone.utc)
    try:
        return dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return default or dt.datetime.now(dt.timezone.utc)


def _age_days(ts: str, now: dt.datetime) -> float:
    return max(0.0, (now - _iso(ts, now)).total_seconds() / 86400.0)


class Consolidator:
    def __init__(
        self,
        memory: QuestionMemory,
        embedder: Any | None = None,
        now_fn: Callable[[], dt.datetime] | None = None,
        forget_days: float = 2.0,
        deprioritize_days: float = 1.0,
        trace_forget_days: float = 30.0,
    ):
        self.memory = memory
        self.embedder = embedder
        self.now_fn = now_fn or (lambda: dt.datetime.now(dt.timezone.utc))
        self.forget_days = forget_days
        self.deprioritize_days = deprioritize_days
        self.trace_forget_days = trace_forget_days

    def run(self) -> dict[str, int]:
        """One consolidation pass. Returns stats of what changed.

        Idempotent: running it twice without new evidence changes nothing
        (earlier versions doubled n_confirmed on every pass).
        """
        now = self.now_fn()
        stats = {"clusters_formed": 0, "promoted": 0, "degraded": 0,
                 "forgotten": 0, "deprioritized": 0}
        changed = False

        # 1. Spec groups: entries verified against the same spec (test body hash;
        #    legacy entries: same test file) are one building block. Unify their
        #    canonical key on a stable leader and pool evidence into the leader,
        #    counting each member's confirmations exactly once (delta tracking).
        #    Evidence is pooled per SPEC only: a coarse canonical cluster (lru/mru
        #    both `cache-eviction`) is a theme, not shared proof.
        for members in self._spec_groups().values():
            if len(members) < 2:
                continue
            leader = max(members, key=lambda e: (bool(e.merged), e.n_confirmed,
                                                 -_iso(e.ts, now).timestamp()))
            for e in members:
                if e is leader:
                    continue
                if e.canonical != leader.canonical:
                    e.canonical = leader.canonical
                    changed = True
                delta = e.n_confirmed - leader.merged.get(e.id, 0)
                if delta > 0:
                    leader.n_confirmed += delta
                    leader.merged[e.id] = e.n_confirmed
                    leader.last_used = max(leader.last_used, e.last_used)
                    stats["promoted"] += 1
                    changed = True

        stats["clusters_formed"] = len(self._cluster())

        # 2. Deprioritize stale UNTESTED entries (never delete them here);
        #    retrieval ranks deprioritized entries lower.
        for entry in self.memory._index.values():
            if entry.status != "untested":
                if entry.deprioritized:
                    entry.deprioritized = False
                    changed = True
                continue
            stale = _age_days(entry.last_used or entry.ts, now) >= self.deprioritize_days
            if stale:
                stats["deprioritized"] += 1
            if entry.deprioritized != stale:
                entry.deprioritized = stale
                changed = True

        # 3. Forget:
        #    - refuted entries with repeated failure (n_rejected accumulates per spec)
        #    - confirmed low-proof entries unused for long: QA after forget_days,
        #      TRACES (procedure + code) only after trace_forget_days (§4.3: slow
        #      decay, not immunity).
        to_delete: list[str] = []
        for entry in self.memory._index.values():
            age = _age_days(entry.last_used or entry.ts, now)
            if entry.status == "rejected" and entry.n_rejected >= 3:
                to_delete.append(entry.id)
            elif entry.status == "confirmed" and entry.n_confirmed <= 1:
                limit = self.trace_forget_days if entry.store == "trace" else self.forget_days
                if age >= limit:
                    to_delete.append(entry.id)
                    stats["degraded"] += 1

        for qid in to_delete:
            del self.memory._index[qid]
            stats["forgotten"] += 1
        if to_delete:
            changed = True

        if changed:
            self.memory.reindex()
            self.memory._rewrite()
        self._persist_clusters()
        return stats

    def _spec_groups(self) -> dict[str, list[QEntry]]:
        groups: dict[str, list[QEntry]] = {}
        for entry in self.memory._index.values():
            if entry.status != "confirmed":
                continue
            key = ""
            if entry.spec_hash:
                key = "spec:" + entry.spec_hash
            else:
                for cmd in entry.tests or []:
                    m = re.search(r"(\w+\.py)\b", cmd)
                    if m and ("unittest" in cmd or "pytest" in cmd):
                        key = "file:" + m.group(1)
                        break
            if key:
                groups.setdefault(key, []).append(entry)
        return groups

    def _persist_clusters(self) -> None:
        """Write current cluster assignments to data/clusters.json (§9)."""
        try:
            clusters = {}
            for e in self.memory._index.values():
                clusters.setdefault(e.canonical, []).append(e.id)
            (self.memory.data_dir / "clusters.json").write_text(
                json.dumps({"clusters": clusters}, indent=2), encoding="utf-8")
        except Exception:  # noqa: BLE001  (best effort, non-fatal)
            pass

    def _cluster(self) -> list[list[str]]:
        groups: dict[str, list[str]] = {}
        for entry in self.memory._index.values():
            groups.setdefault(entry.canonical, []).append(entry.id)
        return [ids for ids in groups.values() if len(ids) > 1]

    def assign_canonical(self, entry: QEntry) -> str:
        """Assign or confirm a canonical key for an entry (used when no spec
        key was supplied by the canonicalizer)."""
        exact = make_canonical(entry.question)
        existing = self.memory.by_canonical(exact)
        if existing is not None and existing.id != entry.id:
            # Index ownership is decided by memory (proof-ranked) on add().
            return exact
        if self.embedder is not None and self.memory.count() > 0:
            q_vec = self.embedder.embed(entry.question)
            if q_vec is not None:
                best_key: str | None = None
                best_sim = 0.0
                seen: dict[str, list[float]] = {}
                for e in self.memory._index.values():
                    if e.canonical in seen:
                        centroid = seen[e.canonical]
                    else:
                        vec = self.embedder.embed(e.question) or []
                        if not vec:
                            continue
                        centroid = vec
                        seen[e.canonical] = vec
                    sim = _cosine(q_vec, centroid)
                    if sim > best_sim:
                        best_sim = sim
                        best_key = e.canonical
                if best_key is not None and best_sim >= CLUSTER_SIM_THRESHOLD:
                    return best_key
        return exact
