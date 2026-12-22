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
    reframe_axis: str = ""  # api | version | dtype | assumption
    code: str = ""  # verified artifact payload (durable, per CONCEPT_LONG §4.3)
    store: str = "qa"  # 'qa' (declarative, fast decay) | 'trace' (procedure, slow)
    last_used: str = field(default_factory=lambda: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    # Exact test-body hash: a second, FINER key beside `canonical`. The coarse
    # canonical unifies paraphrases (hello/echo) but collides on semantic
    # inversions (lru/mru are both `cache-eviction`); spec_hash keeps the exact
    # spec retrievable so a block can reuse its OWN verified solution.
    spec_hash: str = ""
    # Evidence merged from other entries of the same spec group (consolidation):
    # member id -> how many of that member's confirmations were already added.
    # Makes consolidation idempotent (no double counting across passes).
    merged: dict[str, int] = field(default_factory=dict)
    # Set by consolidation for stale untested entries; retrieval ranks them lower.
    deprioritized: bool = False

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
        self._canonical_index: dict[str, str] = {}  # canonical -> id (coarse)
        self._spec_index: dict[str, str] = {}       # spec_hash -> id (exact)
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
                except (json.JSONDecodeError, TypeError):
                    continue
        self.reindex()

    # ---------------------------------------------------------------- index

    @staticmethod
    def _rank(entry: QEntry) -> tuple[int, int, str]:
        """Index priority: confirmed beats anything else, then more proof, then newer."""
        return (1 if entry.status == "confirmed" else 0, entry.n_confirmed, entry.ts)

    def _claim(self, index: dict[str, str], key: str, entry: QEntry) -> None:
        """Point `key` at `entry` unless a better-proven entry already holds it.

        A rejected or untested entry never displaces a confirmed one: a failure
        must not make a verified building block unretrievable.
        """
        if not key:
            return
        holder = self._index.get(index.get(key, ""))
        if holder is None or holder.id == entry.id or self._rank(entry) >= self._rank(holder):
            index[key] = entry.id

    def reindex(self) -> None:
        """Rebuild both key indexes from the entries (call after bulk mutations)."""
        self._canonical_index = {}
        self._spec_index = {}
        for entry in self._index.values():
            self._claim(self._canonical_index, entry.canonical, entry)
            self._claim(self._spec_index, entry.spec_hash, entry)

    def remove(self, qid: str) -> None:
        """Delete an entry and re-point its keys to the best remaining holder."""
        if self._index.pop(qid, None) is not None:
            self.reindex()

    # ---------------------------------------------------------------- write

    def _append(self, entry: QEntry) -> None:
        with self.qmem_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry.to_dict(), ensure_ascii=False) + "\n")
        self._index[entry.id] = entry
        self._claim(self._canonical_index, entry.canonical, entry)
        self._claim(self._spec_index, entry.spec_hash, entry)

    def add(self, entry: QEntry) -> None:
        """Add a new entry (or overwrite if id exists)."""
        if entry.id in self._index:
            self._index[entry.id] = entry
            self.reindex()
            self._rewrite()
        else:
            self._append(entry)

    def pin(self, qid: str, canonical: str = "", spec_hash: str = "") -> None:
        """Re-key an entry (e.g. after a verified replay) and persist."""
        entry = self._index.get(qid)
        if entry is None:
            return
        if canonical:
            entry.canonical = canonical
        if spec_hash and not entry.spec_hash:
            entry.spec_hash = spec_hash
        self.reindex()
        self._rewrite()

    def _rewrite(self) -> None:
        """Atomic rewrite: a crash mid-write must not truncate the memory."""
        tmp = self.qmem_path.with_name(self.qmem_path.name + ".tmp")
        with tmp.open("w", encoding="utf-8") as f:
            for entry in self._index.values():
                f.write(json.dumps(entry.to_dict(), ensure_ascii=False) + "\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.qmem_path)

    # ---------------------------------------------------------------- query

    def get(self, qid: str) -> QEntry | None:
        return self._index.get(qid)

    def by_canonical(self, canonical: str) -> QEntry | None:
        qid = self._canonical_index.get(canonical)
        if qid is None:
            return None
        return self._index.get(qid)

    def by_spec_hash(self, spec_hash: str) -> QEntry | None:
        """Exact spec-body lookup (finer than the coarse canonical; fixes lru/mru)."""
        qid = self._spec_index.get(spec_hash)
        return self._index.get(qid) if qid else None

    def rejected_by_spec(self, spec_hash: str) -> QEntry | None:
        """The rejected entry for exactly this spec, if any (accumulates n_rejected)."""
        if not spec_hash:
            return None
        for e in self._index.values():
            if e.spec_hash == spec_hash and e.status == "rejected":
                return e
        return None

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
        self.reindex()
        self._rewrite()

    def reject(self, qid: str, n: int = 1) -> None:
        entry = self._index.get(qid)
        if entry is None:
            return
        entry.status = "rejected"
        entry.n_rejected += n
        entry.touch()
        self.reindex()
        self._rewrite()

    def mark_untested(self, qid: str) -> None:
        entry = self._index.get(qid)
        if entry is None:
            return
        entry.status = "untested"
        self.reindex()
        self._rewrite()

    # ---------------------------------------------------------------- negative archive

    def add_negative(
        self,
        question: str,
        hypothesis: str,
        reason: str,
        test_output: str = "",
        parent_id: str | None = None,
        spec_hash: str = "",
    ) -> None:
        """Store a refuted hypothesis so the same mistake is not repeated.

        `spec_hash` keys the record by the building-block spec: LLM questions are
        paraphrased on every run, so a question-string key alone almost never
        matches again.
        """
        record = {
            "id": f"neg_{time.time_ns()}",
            "question": question,
            "spec_hash": spec_hash,
            "hypothesis": hypothesis,
            "reason": reason,
            "test_output": test_output,
            "parent_id": parent_id,
            "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        with self.negativ_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")

    def negatives_for(self, question: str, spec_hash: str = "") -> list[dict[str, Any]]:
        """Refuted hypotheses for this question OR this exact spec, newest first."""
        if not self.negativ_path.exists():
            return []
        out: list[dict[str, Any]] = []
        for line in self.negativ_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
                if rec.get("question") == question or (
                        spec_hash and rec.get("spec_hash") == spec_hash):
                    out.append(rec)
            except json.JSONDecodeError:
                continue
        out.reverse()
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


def new_id(prefix: str = "q") -> str:
    """Collision-safe entry id (ns clock; ms ids collided within one solve)."""
    return f"{prefix}_{time.time_ns()}"


def count_tests(test_content: str) -> int:
    """Number of test cases a unittest/pytest file defines (static, via AST).

    Counts `test*` methods in classes and module-level `test*` functions. The
    verifier uses it as the expected count: fewer executed tests than defined
    means the run was cut short (e.g. the code under test exited the process).
    Returns 0 when the file does not parse.
    """
    import ast
    try:
        tree = ast.parse(test_content)
    except SyntaxError:
        return 0
    n = 0
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test"):
            n += 1
        elif isinstance(node, ast.ClassDef):
            n += sum(1 for b in node.body
                     if isinstance(b, (ast.FunctionDef, ast.AsyncFunctionDef))
                     and b.name.startswith("test"))
    return n


def canonical_hash(question: str) -> str:
    """Deterministic canonical key from a question: lowercase, strip, collapse."""
    norm = " ".join(question.lower().strip().split())
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]


def spec_hash(test_content: str) -> str:
    """Exact building-block spec hash: the test body IS the spec (CONCEPT_LONG §4.1).

    Finer than the coarse `canonical`, so semantic inversions that share a block
    (lru/mru both `cache-eviction`) stay separately retrievable.
    """
    norm = "\n".join(line.rstrip() for line in test_content.strip().splitlines())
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
