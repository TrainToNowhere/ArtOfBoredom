"""Consolidation — background process that keeps the memory sharp (CONCEPT_LONG §4.4).

1. Cluster paraphrased questions → canonical key (exact hash + spec/embedding centroid).
2. Promote confirmed links, burden refuted ones.
3. Degrade only refuted — never untested (0/0).
4. Forget (delete) after time + lack of use (confirmed low-proof entries);
   untested entries are DEPRIORITIZED, never deleted by decay.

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
    ):
        self.memory = memory
        self.embedder = embedder
        self.now_fn = now_fn or (lambda: dt.datetime.now(dt.timezone.utc))
        self.forget_days = forget_days
        self.deprioritize_days = deprioritize_days

    def run(self) -> dict[str, int]:
        """One consolidation pass. Returns stats of what changed."""
        now = self.now_fn()
        stats = {"clusters_formed": 0, "promoted": 0, "degraded": 0,
                 "forgotten": 0, "deprioritized": 0}

        # 1. Group entries into clusters (by canonical key); merge evidence
        clusters = self._cluster()
        stats["clusters_formed"] = len(clusters)
        for ids in clusters:
            members = [self.memory._index[i] for i in ids if i in self.memory._index]
            confirmed = [m for m in members if m.status == "confirmed"]
            if len(confirmed) > 1:
                total = max(m.n_confirmed for m in confirmed)
                best = max(confirmed, key=lambda m: m.n_confirmed)
                for m in confirmed:
                    if m is not best and m.n_confirmed < total:
                        m.n_confirmed = total
                        m.last_used = max(m.last_used, best.last_used)
                        stats["promoted"] += 1

        # 2. Proof-based building-block merge: entries verified against the
        #    same test file belong to one cluster (test file = the spec).
        by_test: dict[str, list[QEntry]] = {}
        for entry in self.memory._index.values():
            if entry.status != "confirmed":
                continue
            for cmd in entry.tests or []:
                m = re.search(r"(\w+\.py)\b", cmd)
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
                leader.n_confirmed += e.n_confirmed
                stats["promoted"] += 1
        if by_test:
            self.memory._rewrite()

        # 3. Deprioritize stale UNTESTED entries (never delete them here)
        for entry in self.memory._index.values():
            if entry.status == "untested":
                used_since = entry.last_used or entry.ts
                if _age_days(used_since, now) >= self.deprioritize_days:
                    stats["deprioritized"] += 1

        # 4. Forget:
        #    - refuted entries with high n_rejected (repeated failure)
        #    - confirmed-but-unused low-proof QA entries after forget_days
        #    TRACES (procedure + code) are protected from time-decay deletion:
        #    procedural knowledge is stable and transferable (§4.3).
        to_delete: list[QEntry] = []
        for entry in self.memory._index.values():
            used_since = entry.last_used or entry.ts
            if entry.status == "rejected" and entry.n_rejected >= 3:
                to_delete.append(entry)
            elif (
                entry.status == "confirmed"
                and entry.store == "qa"
                and entry.n_confirmed <= 1
                and _age_days(used_since, now) >= self.forget_days
            ):
                to_delete.append(entry)
                stats["degraded"] += 1

        for entry in to_delete:
            qid = entry.id
            canonical = entry.canonical
            del self.memory._index[qid]
            if canonical in self.memory._canonical_index:
                del self.memory._canonical_index[canonical]
            stats["forgotten"] += 1

        if to_delete:
            self.memory._rewrite()

        self._persist_clusters()
        return stats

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
            if entry.n_confirmed > existing.n_confirmed:
                self.memory._canonical_index[exact] = entry.id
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
