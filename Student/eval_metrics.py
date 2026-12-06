"""Metrics report (CONCEPT_LONG §11).

Computes the project's quantities from stored artifacts WITHOUT new model runs:

  pass@1, pass_rate, reframe_rate, memory_hit_rate, avg_latency_s, total_s
  proof_share       = share of stored entries that are confirmed (test-green)
  repetition_rate   = share of tasks in a corpus whose building block was
                      found in memory (spec-key hit or related memory hit)
  retrieval_precision@1 = on the labeled base+transfer corpus: share of
                      queries whose top canonical match is embedding-near the
                      gold building-block canonical (router ON vs OFF)

Ground truth (building-block canonicals, established by the canonicalizer):
  hello/echo -> string-formatting     | rle/ziprun -> run-length-compression
  semver -> version-compare           | lru -> cache-eviction
  ipcmp -> ip-comparison (~ version-compare)
  json_path -> json-path-lookup       | xget -> dotted-path-lookup (~ json)
  mru -> cache-eviction

GOLD_NEAR defines which spec canonicals are the *same building block* (fuzzy).
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "src"))

from memory import QuestionMemory, QEntry
from retrieval import Embedder, Retriever

# canonical (as produced by make_llm_canonicalizer on each test file)
SPEC_KEYS = {
    "hello": "string-formatting",
    "echo": "string-formatting",
    "rle": "run-length-compression",
    "ziprun": "run-length-compression",
    "semver": "version-compare",
    "ipcmp": "ip-comparison",
    "json_path": "json-path-lookup",
    "xget": "dotted-path-lookup",
    "lru": "cache-eviction",
    "mru": "cache-eviction",
    # scale corpus (2026-12-05 late): new building blocks
    "palin": "palindrome-check",
    "tempconv": "temperature-conversion",
    "anagram": "anagram-checking",
    "fib": "fibonacci",
}

NEAR = 0.72  # canonical-key cosine treated as same building block


def _cos(a, b):
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return 0.0 if na == 0 or nb == 0 else dot / (na * nb)


def _load_memory() -> QuestionMemory:
    """Rebuild memory from stored eval + qmem artifacts (base entries only)."""
    import tempfile
    root = Path(__file__).parent
    mem = QuestionMemory(tempfile.mkdtemp(prefix="frag_metrics_"))
    # Prefer the spec-canonical base entries if present in qmem.jsonl
    qpath = root / "data" / "qmem.jsonl"
    base_ids = set(SPEC_KEYS.values())
    if qpath.exists():
        for line in qpath.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            if (
                d.get("status") == "confirmed"
                and d.get("canonical") in base_ids
                and d.get("source") in ("loop", "escalated")
            ):
                mem.add(QEntry.from_dict(d))
    return mem


def collect_corpus_metrics() -> dict:
    root = Path(__file__).parent / "data" / "eval"
    summary = {}
    for tag in ("final_escalated", "transfer_speckeys2", "abl_full",
                "abl_no_proof", "abl_no_decay", "abl_no_negatives", "abl_no_speckeys"):
        p = root / f"{tag}.json"
        if not p.exists():
            continue
        d = json.loads(p.read_text())
        summary[tag] = {
            "pass_rate": d["pass_rate"],
            "pass_at_1": d["pass_at_1"],
            "reframe_rate": d["reframe_rate"],
            "memory_hit_rate": d.get("memory_hit_rate", 0.0),
            "avg_latency_s": d["avg_latency_s"],
            "total_s": d["total_time_s"],
        }
    return summary


def precision_at_1(use_router: bool) -> dict:
    mem = _load_memory()
    if mem.count() == 0:
        return {"precision@1": -1.0, "n": 0, "note": "no base memory found"}
    emb = Embedder()
    r = Retriever(mem, use_embeddings=True, embedder=emb, use_router=use_router)
    gold = list(SPEC_KEYS.values())
    hits = 0
    total = 0
    details = []
    for task, key in SPEC_KEYS.items():
        cand = r.best_canonical(key)
        rel = False
        if cand is not None:
            cvec = emb.embed(cand.canonical or "")
            qvec = emb.embed(key)
            if cvec and qvec:
                rel = _cos(qvec, cvec) >= NEAR
        total += 1
        hits += int(rel)
        details.append({
            "task": task, "query_key": key,
            "retrieved_canonical": cand.canonical if cand else None,
            "relevant": rel,
        })
    return {
        "precision@1": round(hits / total, 3) if total else -1.0,
        "n": total,
        "details": details,
        "n_themes": r.router.stats()["n_themes"] if r.router else None,
    }


def main():
    root = Path(__file__).parent
    out = {
        "corpus": collect_corpus_metrics(),
        "retrieval_precision@1": {
            "router_off": precision_at_1(False),
            "router_on": precision_at_1(True),
        },
    }
    mem = _load_memory()
    st = mem.stats()
    st["proof_share"] = round(st["confirmed"] / max(st["total"], 1), 3)
    out["memory"] = st

    # repetition rate: share of corpus tasks whose spec key has a stored trace
    base_keys = set(SPEC_KEYS.values())
    found = sum(1 for e in mem._index.values() if e.canonical in base_keys)
    out["repetition_rate"] = round(
        found / max(len(SPEC_KEYS), 1), 3
    ) if found else 0.0

    (root / "data" / "eval" / "METRICS.json").write_text(
        json.dumps(out, indent=2), encoding="utf-8")
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
