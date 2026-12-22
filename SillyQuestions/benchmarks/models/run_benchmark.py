"""Benchmark embedding/reranker candidates and write selection.json + RESULTS.md.

Usage: ``uv run python benchmarks/models/run_benchmark.py``  (see RESULTS.md for metric definitions)
"""

import gc
import itertools
import json
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import numpy as np
import torch

from silly_questions.retrieval.models import Embedder, Reranker
from silly_questions.retrieval.models_st import load_embedder, load_reranker, resolve_device

HERE = Path(__file__).parent
TOP_N = 50
TOP_K = 5
REPS = 40
WARMUP = 5
GATE_EMBED_MS = 100.0
GATE_RERANK_MS = 300.0
GATE_RECALL = 0.8

# (name, symmetric text prefix). e5 models expect a prefix; "query: " is the symmetric-task variant.
EMBEDDERS = [
    ("BAAI/bge-m3", ""),
    ("sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2", ""),
    ("intfloat/multilingual-e5-small", "query: "),
]
RERANKERS = [
    "BAAI/bge-reranker-v2-m3",
    "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1",
]


@dataclass
class Row:
    id: str
    domain: str
    doc: str
    query_en: str | None
    query_de: str | None


def load_dataset() -> list[Row]:
    return [Row(**json.loads(line)) for line in (HERE / "dataset.jsonl").read_text().splitlines() if line.strip()]


def p95(values: list[float]) -> float:
    return float(np.percentile(values, 95))


def timed(fn: Callable[[], object], reps: int = REPS) -> list[float]:
    for _ in range(WARMUP):
        fn()
    out = []
    for _ in range(reps):
        if torch.cuda.is_available():
            torch.cuda.synchronize()
        t = time.perf_counter()
        fn()
        if torch.cuda.is_available():
            torch.cuda.synchronize()
        out.append((time.perf_counter() - t) * 1000)
    return out


def embed_call(emb: Embedder, queries: list[str]) -> Callable[[], object]:
    """Return a callable embedding the next query (cycling) on each call."""
    it = itertools.count()
    return lambda: emb.embed([queries[next(it) % len(queries)]])


def rerank_call(rer: Reranker, queries: list[str], docs: list[str]) -> Callable[[], object]:
    """Return a callable reranking ``docs`` for the next query (cycling) on each call."""
    it = itertools.count()
    return lambda: rer.score(queries[next(it) % len(queries)], docs)


def free() -> None:
    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()


def evaluate(emb: Embedder, rer: Reranker | None, rows: list[Row], lang: str) -> tuple[float, float, float]:
    """Return (embedding-only recall@5, pipeline recall@5, pipeline MRR) for ``lang`` queries."""
    ids = [r.id for r in rows]
    doc_vecs = np.array(emb.embed([r.doc for r in rows]))
    queries = [(r.id, getattr(r, f"query_{lang}")) for r in rows if getattr(r, f"query_{lang}")]
    q_vecs = np.array(emb.embed([q for _, q in queries]))
    sims = q_vecs @ doc_vecs.T
    emb_hits = 0
    pipe_hits = 0
    rr_sum = 0.0
    for (gold, query), s in zip(queries, sims, strict=True):
        order = list(np.argsort(-s))
        emb_hits += gold in [ids[i] for i in order[:TOP_K]]
        if rer is None:
            continue
        cand = order[:TOP_N]
        scores = rer.score(query, [rows[i].doc for i in cand])
        reranked = [ids[cand[i]] for i in np.argsort(-np.array(scores), kind="stable")]
        pipe_hits += gold in reranked[:TOP_K]
        if gold in reranked:
            rr_sum += 1.0 / (reranked.index(gold) + 1)
    n = len(queries)
    return emb_hits / n, pipe_hits / n, rr_sum / n


def main() -> int:
    rows = load_dataset()
    n_pairs = sum(1 for r in rows if r.query_en)
    if "--reselect" in sys.argv:  # re-apply the selection rule to the stored results.json without re-measuring
        return finish(json.loads((HERE / "results.json").read_text()), n_pairs, rows)
    print(f"dataset: {n_pairs} pairs, corpus {len(rows)} docs", flush=True)
    gpu = resolve_device("auto")
    devices = [gpu] + (["cpu"] if gpu != "cpu" else [])
    probe_queries = [r.query_de for r in rows if r.query_de]
    probe_docs = [r.doc for r in rows][:TOP_N]

    emb_quality: dict[str, dict[str, float]] = {}
    emb_latency: dict[tuple[str, str], float] = {}
    for name, prefix in EMBEDDERS:
        for dev in devices:
            print(f"embedder {name} on {dev}", flush=True)
            emb = load_embedder(name, dev, prefix)  # type: ignore[call-arg]
            if dev == gpu:
                e_de, _, _ = evaluate(emb, None, rows, "de")
                e_en, _, _ = evaluate(emb, None, rows, "en")
                emb_quality[name] = {"dim": emb.dim, "emb_recall5_de_en": e_de, "emb_recall5_en_en": e_en}
            emb_latency[(name, dev)] = p95(timed(embed_call(emb, probe_queries)))
            del emb
            free()

    rer_latency: dict[tuple[str, str], float] = {}
    for name in RERANKERS:
        for dev in devices:
            print(f"reranker {name} on {dev}", flush=True)
            rer = load_reranker(name, dev)
            rer_latency[(name, dev)] = p95(timed(rerank_call(rer, probe_queries, probe_docs)))
            del rer
            free()

    results = []
    for ename, prefix in EMBEDDERS:
        emb = load_embedder(ename, gpu, prefix)  # type: ignore[call-arg]
        for rname in RERANKERS:
            rer = load_reranker(rname, gpu)
            _, r_de, mrr_de = evaluate(emb, rer, rows, "de")
            _, r_en, mrr_en = evaluate(emb, rer, rows, "en")
            res = {
                "embedding_model": ename,
                "reranker_model": rname,
                "vector_dim": int(emb_quality[ename]["dim"]),
                "device": gpu,
                "recall_at_5_de_en": round(r_de, 4),
                "recall_at_5_en_en": round(r_en, 4),
                "mrr_de_en": round(mrr_de, 4),
                "mrr_en_en": round(mrr_en, 4),
                "emb_only_recall_at_5_de_en": round(emb_quality[ename]["emb_recall5_de_en"], 4),
                "emb_only_recall_at_5_en_en": round(emb_quality[ename]["emb_recall5_en_en"], 4),
                "p95_embed_ms": round(emb_latency[(ename, gpu)], 1),
                "p95_rerank_50_ms": round(rer_latency[(rname, gpu)], 1),
            }
            if gpu != "cpu":
                res["cpu_p95_embed_ms"] = round(emb_latency[(ename, "cpu")], 1)
                res["cpu_p95_rerank_50_ms"] = round(rer_latency[(rname, "cpu")], 1)
            res["passes_gate"] = bool(
                res["p95_embed_ms"] <= GATE_EMBED_MS
                and res["p95_rerank_50_ms"] <= GATE_RERANK_MS
                and res["recall_at_5_de_en"] >= GATE_RECALL
            )
            results.append(res)
            print(json.dumps(res), flush=True)
            del rer
            free()
        del emb
        free()

    (HERE / "results.json").write_text(json.dumps(results, indent=2) + "\n")
    return finish(results, n_pairs, rows)


def finish(results: list[dict], n_pairs: int, rows: list[Row]) -> int:  # type: ignore[type-arg]
    """Apply the selection rule to ``results`` and write selection.json and RESULTS.md."""
    passing = [r for r in results if r["passes_gate"]]
    selected = None
    if passing:
        order = {name: i for i, (name, _) in enumerate(EMBEDDERS)}
        selected = max(
            passing,
            key=lambda r: (
                r["recall_at_5_de_en"],
                r["mrr_de_en"],
                r["emb_only_recall_at_5_de_en"],
                r["emb_only_recall_at_5_en_en"],
                -order[r["embedding_model"]],
                -RERANKERS.index(r["reranker_model"]),
            ),
        )
        keys = [
            "embedding_model", "reranker_model", "device", "vector_dim", "recall_at_5_de_en",
            "recall_at_5_en_en", "mrr_de_en", "p95_embed_ms", "p95_rerank_50_ms",
        ]  # fmt: skip
        (HERE / "selection.json").write_text(json.dumps({k: selected[k] for k in keys}, indent=2) + "\n")
    write_results_md(results, selected, n_pairs, len(rows), sorted({r.domain for r in rows if r.query_en}))
    if selected is None:
        print("NO PAIR PASSES THE GATE; selection.json not written", file=sys.stderr)
        return 1
    print(f"selected: {selected['embedding_model']} + {selected['reranker_model']}")
    return 0


def write_results_md(results: list[dict], selected: dict | None, n_pairs: int, n_docs: int, domains: list[str]) -> None:  # type: ignore[type-arg]
    gpu_name = torch.cuda.get_device_name(0) if torch.cuda.is_available() else "none"
    lines = [
        "# Model benchmark results",
        "",
        f"Generated by `run_benchmark.py` on {date.today().isoformat()}. GPU: {gpu_name}; "
        f"torch {torch.__version__}; fp16 on GPU. Rerun with `make benchmark`.",
        "",
        "## Dataset and metric definitions",
        "",
        f"- `dataset.jsonl`: {n_pairs} query/document pairs, each with an English and a German query "
        f"(natural paraphrases, not word-by-word translations) for one English document; "
        f"domains: {', '.join(domains)}; "
        f"plus {n_docs - n_pairs} English distractor documents without queries.",
        f"- Corpus = all {n_docs} English documents (gold documents + distractors).",
        f"- Pipeline = embedding top-{TOP_N} → rerank → top {TOP_K}.",
        f"- `recall_at_5_de_en` / `recall_at_5_en_en` = share of German / English queries whose gold document is in "
        f"the "
        f"pipeline's top {TOP_K}. `emb-only` columns = the same without reranking (embedding top {TOP_K}).",
        "- `mrr_de_en` = mean reciprocal rank of the gold document over German queries after reranking.",
        f"- `p95_embed_ms` = p95 latency of embedding one query; `p95_rerank_50_ms` = p95 latency of reranking "
        f"{TOP_N} documents for one query; {WARMUP} warm-up calls, then {REPS} repetitions, varying the query.",
        f"- Gate: recall_at_5_de_en ≥ {GATE_RECALL}, p95_embed_ms ≤ {GATE_EMBED_MS:.0f}, "
        f"p95_rerank_50_ms ≤ {GATE_RERANK_MS:.0f} (on the selected device = GPU). "
        "Selection = highest recall_at_5_de_en among passing pairs. Ties are broken by mrr_de_en, then "
        "embedding-only recall@5 de→en, then embedding-only recall@5 en→en, then candidate order "
        "(BGE-M3 first = the project default).",
        "- e5 models get the symmetric `query: ` prefix on all texts. No model uses `trust_remote_code`.",
        "",
        "## Results (GPU)",
        "",
        "| embedding | reranker | dim | recall@5 de→en | recall@5 en→en | MRR de→en | emb-only r@5 de→en "
        "| emb-only r@5 en→en "
        "| p95 embed ms | p95 rerank-50 ms | gate |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in results:
        lines.append(
            f"| {r['embedding_model']} | {r['reranker_model']} | {r['vector_dim']} | {r['recall_at_5_de_en']} | "
            f"{r['recall_at_5_en_en']} | {r['mrr_de_en']} | {r['emb_only_recall_at_5_de_en']} | "
            f"{r['emb_only_recall_at_5_en_en']} | {r['p95_embed_ms']} | {r['p95_rerank_50_ms']} | "
            f"{'pass' if r['passes_gate'] else 'fail'} |"
        )
    if results and "cpu_p95_embed_ms" in results[0]:
        lines += [
            "",
            "## Latency on CPU (for reference; quality is device independent up to fp16 noise)",
            "",
            "| embedding | reranker | p95 embed ms | p95 rerank-50 ms |",
            "|---|---|---|---|",
        ]
        for r in results:
            lines.append(
                f"| {r['embedding_model']} | {r['reranker_model']} | {r['cpu_p95_embed_ms']} | "
                f"{r['cpu_p95_rerank_50_ms']} |"
            )
    lines += ["", "## Selection", ""]
    if selected:
        lines.append(
            f"**{selected['embedding_model']} + {selected['reranker_model']}** on `{selected['device']}` "
            f"(recall@5 de→en {selected['recall_at_5_de_en']}, p95 embed {selected['p95_embed_ms']} ms, "
            f"p95 rerank-50 {selected['p95_rerank_50_ms']} ms). Written to `selection.json`."
        )
    else:
        lines.append("**No pair passes the gate.** `selection.json` was not written.")
    lines += [
        "",
        "## Caveats",
        "",
        f"- Small dataset ({n_pairs} queries per language): one query is {100 / n_pairs:.1f} percentage points; "
        "differences of a few points are within noise.",
        "- The dataset was written by the project, not drawn from real usage; re-run when real memories exist.",
        "- The dataset is close to saturated: several pairs reach the same recall@5 and MRR, so the pipeline numbers "
        "do not separate the embedding models; the choice among tied pairs follows the tie-break rule above.",
        "- Latency gates are met on the GPU only. On CPU the selected reranker needs several seconds per 50 documents "
        "(see CPU table), so CPU-only operation would require the smaller reranker or fewer candidates.",
        "",
    ]
    (HERE / "RESULTS.md").write_text("\n".join(lines))


if __name__ == "__main__":
    sys.exit(main())
