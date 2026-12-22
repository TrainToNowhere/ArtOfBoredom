"""MRU boundary attack (SELF.md open thread #2, CONCEPT_LONG §4 boundary).

`mru` (Most-Recently-Used eviction, the inverse of LRU) was rejected in every
configuration of the project so far (7B/30B, warm/cold, specialists). This
experiment tests the standing hypothesis that the block is a *formulation*
problem, not a capability boundary: a worked step trace of the required
inverted policy is injected into the task text (few-shot demonstration).

Design:
  - Each sample starts from an EMPTY memory (cold), so every sample is an
    independent capability probe (no memory-hit shortcut).
  - Modes: baseline (the original one-line task) vs fewshot (task + trace).
  - `--samples N` repeated samples per mode; pass@1 / pass_rate over samples.
  - Optional `--escalate` teacher model (same augmentation for the teacher).

Run (on the GPU server):
  TURNS_PROVIDER=custom TURNS_BASE_URL=http://127.0.0.1:11434/v1 \
  python3 experiments/mru/attack.py --samples 3
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from llm_reasoner import make_llm_canonicalizer, make_llm_reasoner  # noqa: E402
from orchestrator import Orchestrator  # noqa: E402

STUB = (
    "class MRUCache:\n"
    "    def __init__(self, capacity: int): raise NotImplementedError\n"
    "    def get(self, key: int) -> int: raise NotImplementedError\n"
    "    def put(self, key: int, value: int) -> None: raise NotImplementedError\n"
)

BASE_TASK = (
    "Implement MRUCache(capacity): get and put both count as accesses; on "
    "overflow evict the MOST-RECENTLY-USED key (inverse of an LRU cache)."
)

FEWSHOT_TASK = (
    BASE_TASK
    + "\n\nCRITICAL - worked trace of the REQUIRED policy (capacity 3):\n"
    "  put(1), put(2), put(3)  -> keys present: 1, 2, 3\n"
    "  get(2)                  -> recency (oldest..newest): 1, 3, 2\n"
    "  put(4)                  -> overflow: evict the MOST-RECENTLY-USED key = 2 (NOT 1)\n"
    "  result: get(2) == -1, get(1) == 1, get(3) == 3, get(4) == 4\n"
    "The eviction victim is always the key with the NEWEST last-access time; the\n"
    "least-recently-used key stays. Do NOT default to LRU semantics."
)

MODES = {"baseline": BASE_TASK, "fewshot": FEWSHOT_TASK}


def run(mode: str, samples: int, model: str | None, escalate: str | None) -> dict:
    tdir = ROOT / "tasks" / "mru"
    target = tdir / "mru.py"
    test_name = "test_mru.py"
    test_content = (tdir / test_name).read_text(encoding="utf-8")
    data_dir = ROOT / "experiments" / "mru" / "data"
    data_dir.mkdir(parents=True, exist_ok=True)

    task_text = MODES[mode]
    rows = []
    for i in range(samples):
        # cold memory per sample: independent capability probe
        for name in ("qmem.jsonl", "negativ.jsonl"):
            p = data_dir / name
            if p.exists():
                p.unlink()
        target.write_text(STUB, encoding="utf-8")
        reasoner = make_llm_reasoner(str(target), test_name, model_override=model)
        esc = (
            make_llm_reasoner(str(target), test_name, model_override=escalate,
                              temperature_override=0.3)
            if escalate else None
        )
        orch = Orchestrator(
            data_dir=data_dir,
            workspace=tdir,
            max_corrections=3,
            max_reframes=1,
            verify_memory_hits=True,
            use_embeddings=True,
            reasoner=reasoner,
            escalate_reasoner=esc,
            target_file=target,
            canonicalizer=make_llm_canonicalizer(),
            test_content=test_content,
            use_router=False,
        )
        res = orch.solve(task_text)
        rows.append({
            "sample": i + 1,
            "status": res.status,
            "n_attempts": res.n_attempts,
            "reframed": res.reframed,
            "from_memory": res.from_memory,
            "latency_s": res.latency_s,
            "passed": res.verify_result.passed if res.verify_result else 0,
            "total": res.verify_result.total if res.verify_result else 0,
            "question": res.question,
            "hypothesis": res.hypothesis[:200],
        })
        print(f"[mru/{mode}] sample {i+1}: {res.status} att={res.n_attempts} "
              f"({rows[-1]['passed']}/{rows[-1]['total']}) {res.latency_s}s", flush=True)

    n = len(rows)
    confirmed = sum(1 for r in rows if r["status"] == "confirmed")
    summary = {
        "experiment": "mru-attack",
        "mode": mode,
        "model": model or "(env)",
        "escalate": escalate,
        "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "samples": n,
        "pass_rate": round(confirmed / n, 3),
        "pass_at_1": round(sum(1 for r in rows if r["status"] == "confirmed"
                               and r["n_attempts"] <= 1) / n, 3),
        "avg_latency_s": round(sum(r["latency_s"] for r in rows) / max(n, 1), 3),
        "rows": rows,
    }
    out = ROOT / "experiments" / "mru" / f"result_{mode}.json"
    out.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"=== mru/{mode}: pass_rate={summary['pass_rate']} "
          f"pass@1={summary['pass_at_1']} avg={summary['avg_latency_s']}s "
          f"-> {out.name}", flush=True)
    return summary


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["baseline", "fewshot", "both"], default="both")
    ap.add_argument("--samples", type=int, default=3)
    ap.add_argument("--model", default=None)
    ap.add_argument("--escalate", default=None)
    args = ap.parse_args()

    modes = ["baseline", "fewshot"] if args.mode == "both" else [args.mode]
    for m in modes:
        run(m, args.samples, args.model, args.escalate)


if __name__ == "__main__":
    main()
