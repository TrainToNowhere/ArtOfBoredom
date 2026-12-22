"""T4 — retrieval top-1 with vs without the cross-encoder reranker (CONCEPT_LONG §4.5).

The deterministic spec-key path (canonicalizer + best_canonical) already covers
the "same building block" case. This measures the *general* dense retrieval path:
natural-language task descriptions -> the correct base entry, with RRF alone vs
RRF + reranker. Needs the embedding endpoint (Ollama) and, for the reranked run,
RERANK_MODEL (CPU is fine for a handful of queries).

    python3 experiments/retrieval/eval_retrieval.py                 # RRF only
    RERANK_MODEL=BAAI/bge-reranker-v2-m3 python3 ... --rerank       # + reranker
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from memory import QEntry, QuestionMemory  # noqa: E402
from retrieval import Embedder, Reranker, Retriever  # noqa: E402

# Natural-language queries -> gold base building-block canonical.
LABELED = [
    ("Implement greet(name) -> 'Hello, <name>!'", "string-formatting"),
    ("Return 'Hi, <name>!' for a name (a greeting variant)", "string-formatting"),
    ("Run-length encode/decode e.g. 'aaabbc' <-> '3a2b1c'", "run-length-compression"),
    ("Digit-prefix run compression ('aaaaabbb' <-> '5a3b')", "run-length-compression"),
    ("Compare dotted version strings like 1.10.0 vs 1.2.0", "version-compare"),
    ("Compare dotted numeric IP-like strings segment-wise", "version-compare"),
    ("LRU cache with get/put and recency refresh", "cache-eviction"),
    ("MRU cache: evict the most-recently-used key", "cache-eviction"),
    ("get_path on nested dicts with dotted keys and list indices", "json-path-lookup"),
    ("dotted dict path lookup returning a default on miss", "json-path-lookup"),
]

BASE_IDS = {"string-formatting", "run-length-compression", "cache-eviction",
            "version-compare", "json-path-lookup"}


def _cos(a, b):
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return 0.0 if na == 0 or nb == 0 else dot / (na * nb)


def load_memory() -> QuestionMemory:
    mem = QuestionMemory(tempfile.mkdtemp(prefix="frag_retr_"))
    qp = ROOT / "data" / "qmem.jsonl"
    if qp.exists():
        for line in qp.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            if d.get("status") == "confirmed" and d.get("canonical") in BASE_IDS:
                mem.add(QEntry.from_dict(d))
    return mem


def evaluate(use_rerank: bool, use_router: bool) -> dict:
    mem = load_memory()
    emb = Embedder()
    r = Retriever(mem, use_embeddings=True, embedder=emb, use_router=use_router)
    if use_rerank:
        r.reranker = Reranker()
    hits = 0
    rows = []
    for query, gold in LABELED:
        top = r.retrieve(query, top_k=1)
        got = top[0].canonical if top else None
        ok = False
        if got:
            gq, gc = emb.embed(gold), emb.embed(got)
            ok = (got == gold) or (gq and gc and _cos(gq, gc) >= 0.72)
        hits += int(ok)
        rows.append({"query": query[:48], "gold": gold, "got": got, "ok": ok})
    return {"accuracy": round(hits / len(LABELED), 3), "n": len(LABELED),
            "rerank": use_rerank, "router": use_router, "rows": rows}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rerank", action="store_true")
    ap.add_argument("--router", action="store_true")
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    res = evaluate(args.rerank, args.router)
    print(json.dumps(res, indent=2) if not args.out else json.dumps(res))
    if args.out:
        (ROOT / args.out).write_text(json.dumps(res, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
