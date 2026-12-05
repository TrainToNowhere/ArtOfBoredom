"""Mandatory ablations (CONCEPT_LONG §10).

Runs the 5-task corpus under each config with a FRESH memory per config
(cold), so the effects are attributable:

  cfg            | verify_memory_hits | decay | negatives | canonicalizer | Thesis
  ---------------|--------------------|-------|-----------|---------------|-------
  full           | True               | True  | True      | True          | base
  no_proof       | False              | True  | True      | True          | 2 (proof)
  no_decay       | True               | False | True      | True          | 3 (decay)
  no_negatives   | True               | True  | False     | True          | 4 (negatives)
  no_speckeys    | True               | True  | True      | False         | 1/4.1 (canonicalization)

All runs use the 7B reasoner only (no escalation) for speed and comparability.
Memory is reset per config so each ablation starts from the same empty state.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "src"))

from llm_reasoner import make_llm_canonicalizer, make_llm_reasoner
from orchestrator import Orchestrator

from eval_corpus import TASKS

CONFIGS = [
    {"name": "full", "verify": True, "decay": True, "neg": True, "spec": True},
    {"name": "no_proof", "verify": False, "decay": True, "neg": True, "spec": True},
    {"name": "no_decay", "verify": True, "decay": False, "neg": True, "spec": True},
    {"name": "no_negatives", "verify": True, "decay": True, "neg": False, "spec": True},
    {"name": "no_speckeys", "verify": True, "decay": True, "neg": True, "spec": False},
]


def run_one(cfg: dict, tag: str) -> dict:
    root = Path(__file__).parent
    data_dir = root / "data"
    # fresh memory per ablation
    for p in (data_dir / "qmem.jsonl", data_dir / "negativ.jsonl"):
        if p.exists():
            p.unlink()

    results = []
    t0 = time.time()
    for item in TASKS:
        tdir = root / item["dir"]
        target = tdir / item["target"]
        target.write_text(item["stub"], encoding="utf-8")
        reasoner = make_llm_reasoner(str(target), item["test"])
        test_content = (tdir / item["test"]).read_text(encoding="utf-8")
        canon = make_llm_canonicalizer() if cfg["spec"] else None
        orch = Orchestrator(
            data_dir=data_dir,
            workspace=tdir,
            max_corrections=3,
            max_reframes=1,
            verify_memory_hits=cfg["verify"],
            use_embeddings=True,
            reasoner=reasoner,
            target_file=target,
            canonicalizer=canon,
            test_content=test_content,
            decay=cfg["decay"],
            use_negatives=cfg["neg"],
        )
        res = orch.solve(item["task"])
        results.append({
            "name": item["name"],
            "status": res.status,
            "n_attempts": res.n_attempts,
            "reframed": res.reframed,
            "from_memory": res.from_memory,
            "latency_s": res.latency_s,
        })

    n = len(results)
    confirmed = sum(1 for r in results if r["status"] == "confirmed")
    summary = {
        "cfg": cfg["name"],
        "tag": tag,
        "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "pass_rate": round(confirmed / n, 3),
        "pass_at_1": round(sum(1 for r in results if r["status"] == "confirmed" and r["n_attempts"] <= 1) / n, 3),
        "reframe_rate": round(sum(1 for r in results if r["reframed"]) / n, 3),
        "avg_latency_s": round(sum(r["latency_s"] for r in results) / n, 3),
        "total_time_s": round(time.time() - t0, 2),
        "tasks": results,
    }
    out = data_dir / "eval" / f"abl_{cfg['name']}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    line = (f"[abl] {cfg['name']:<12s} pass={summary['pass_rate']} "
            f"pass@1={summary['pass_at_1']} reframe={summary['reframe_rate']} "
            f"avg={summary['avg_latency_s']}s total={summary['total_time_s']}s")
    print(line, flush=True)
    return summary


def main():
    tag = sys.argv[1] if len(sys.argv) > 1 else "abl"
    only = sys.argv[2] if len(sys.argv) > 2 else ""
    out = {}
    for cfg in CONFIGS:
        if only and cfg["name"] != only:
            continue
        out[cfg["name"]] = run_one(cfg, tag)

    print("\n=== ABLATION SUMMARY ===")
    for name, d in out.items():
        print(f"  {name:<12s} pass={d['pass_rate']}  pass@1={d['pass_at_1']}  "
              f"reframe={d['reframe_rate']}  avg={d['avg_latency_s']}s  total={d['total_time_s']}s")


if __name__ == "__main__":
    main()
