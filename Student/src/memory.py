"""Question Memory — Q-Mem.

One JSONL file: `data/qmem.jsonl`. One line per question.
Each entry stores: question, canonical key, hypothesis, answer, approach,
test results, status, counters, provenance.

Status values: confirmed | rejected | untested.
n_confirmed / n_rejected are separate counters: untested (0/0) != rejected (0/n).
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class QEntry:
    id: str
    question: str
    canonical: str
    hypothesis: str
    answer: str = ""
    approach: list[str] = field(default_factory=list)
    tests: list[str] = field(default_factory=list)
    verifier: str = ""
    source: str = "manual"
    status: str = "untested"  # confirmed | rejected | untested
    n_confirmed: int = 0
    n_rejected: int = 0
    world_version: str = ""
    ts: str = field(default_factory=lambda: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    parent_id: str | None = None  # for reframed questions
    reframe_axis: str | "" = ""  # api | version | dtype | assumption
    code: str = ""  # verified artifact payload (durable, per CONCEPT_LONG §4.3)
    store: str = "qa"  # 'qa' (declarative, fast decay) | 'trace' (procedure, slow)
    last_used: str = field(default_factory=lambda: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))

    def touch(self) -> None:
        self.last_used = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "QEntry":
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


class QuestionMemory:
    def __init__(self, data_dir: str | Path = "data"):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.qmem_path = self.data_dir / "qmem.jsonl"
        self.negativ_path = self.data_dir / "negativ.jsonl"
        self._index: dict[str, QEntry] = {}
        self._canonical_index: dict[str, str] = {}  # canonical -> id
        self._load()

    # ---------------------------------------------------------------- load

    def _load(self) -> None:
        if self.qmem_path.exists():
            for line in self.qmem_path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = QEntry.from_dict(json.loads(line))
                    self._index[entry.id] = entry
                    self._canonical_index[entry.canonical] = entry.id
                except (json.JSONDecodeError, TypeError):
                    continue

    # ---------------------------------------------------------------- write

    def _append(self, entry: QEntry) -> None:
        with self.qmem_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry.to_dict(), ensure_ascii=False) + "\n")
        self._index[entry.id] = entry
        self._canonical_index[entry.canonical] = entry.id

    def add(self, entry: QEntry) -> None:
        """Add a new entry (or overwrite if id exists)."""
        if entry.id in self._index:
            # overwrite in place: rewrite whole file
            self._index[entry.id] = entry
            self._canonical_index[entry.canonical] = entry.id
            self._rewrite()
        else:
            self._append(entry)

    def _rewrite(self) -> None:
        with self.qmem_path.open("w", encoding="utf-8") as f:
            for entry in self._index.values():
                f.write(json.dumps(entry.to_dict(), ensure_ascii=False) + "\n")

    # ---------------------------------------------------------------- query

    def get(self, qid: str) -> QEntry | None:
        return self._index.get(qid)

    def by_canonical(self, canonical: str) -> QEntry | None:
        qid = self._canonical_index.get(canonical)
        if qid is None:
            return None
        return self._index.get(qid)

    def all_confirmed(self) -> list[QEntry]:
        return [e for e in self._index.values() if e.status == "confirmed"]

    def all_rejected(self) -> list[QEntry]:
        return [e for e in self._index.values() if e.status == "rejected"]

    def all_untested(self) -> list[QEntry]:
        return [e for e in self._index.values() if e.status == "untested"]

    def count(self) -> int:
        return len(self._index)

    # ---------------------------------------------------------------- update

    def confirm(self, qid: str, n: int = 1) -> None:
        entry = self._index.get(qid)
        if entry is None:
            return
        entry.status = "confirmed"
        entry.n_confirmed += n
        entry.touch()
        self._rewrite()

    def reject(self, qid: str, n: int = 1) -> None:
        entry = self._index.get(qid)
        if entry is None:
            return
        entry.status = "rejected"
        entry.n_rejected += n
        entry.touch()
        self._rewrite()

    def mark_untested(self, qid: str) -> None:
        entry = self._index.get(qid)
        if entry is None:
            return
        entry.status = "untested"
        self._rewrite()

    # ---------------------------------------------------------------- negative archive

    def add_negative(
        self,
        question: str,
        hypothesis: str,
        reason: str,
        test_output: str = "",
        parent_id: str | None = None,
    ) -> None:
        """Store a refuted hypothesis so the same mistake is not repeated."""
        record = {
            "id": f"neg_{int(time.time() * 1000)}",
            "question": question,
            "hypothesis": hypothesis,
            "reason": reason,
            "test_output": test_output,
            "parent_id": parent_id,
            "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        with self.negativ_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")

    def negatives_for(self, question: str) -> list[dict[str, Any]]:
        if not self.negativ_path.exists():
            return []
        out: list[dict[str, Any]] = []
        for line in self.negativ_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
                if rec.get("question") == question:
                    out.append(rec)
            except json.JSONDecodeError:
                continue
        return out

    # ---------------------------------------------------------------- stats

    def stats(self) -> dict[str, int]:
        confirmed = sum(1 for e in self._index.values() if e.status == "confirmed")
        rejected = sum(1 for e in self._index.values() if e.status == "rejected")
        untested = sum(1 for e in self._index.values() if e.status == "untested")
        return {
            "total": len(self._index),
            "confirmed": confirmed,
            "rejected": rejected,
            "untested": untested,
        }


def canonical_hash(question: str) -> str:
    """Deterministic canonical key from a question: lowercase, strip, collapse."""
    norm = " ".join(question.lower().strip().split())
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]


def make_canonical(question: str) -> str:
    """Human-readable canonical key: keep significant words, drop stop words."""
    stop = {
        "the", "a", "an", "and", "or", "but", "if", "then", "else", "when",
        "how", "do", "does", "did", "is", "are", "was", "were", "be", "been",
        "to", "of", "in", "for", "on", "with", "at", "by", "from", "as",
        "i", "me", "my", "you", "your", "it", "its", "they", "them",
    }
    words = [w for w in question.lower().split() if w.strip(".,!?:;") not in stop]
    key = "-".join(words)[:60]
    return key or canonical_hash(question)
