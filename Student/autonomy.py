"""Autonomous learning driver (Fragments) — the machine learns without an operator.

The loop organs (Q-Mem, verifier, reframe, consolidation, specialists) exist, but
learning so far was operator-driven. This driver closes the loop over the machine's
OWN experience, unattended:

  ACT      solve the curriculum with current memory (warm)
  REFLECT  look at AGGREGATE failures, not one task: which blocks keep failing
  PRACTICE self-directed rehearsal of the failing blocks (paraphrase + escalation),
           verifying again and storing what works -> memory grows
  MEASURE  its own pass@1 / latency / memory each epoch -> a growth curve
  REPEAT   for N epochs

No human input between epochs. Output: data/autonomy/growth.jsonl + memory.
Run:
  TURNS_PROVIDER=custom TURNS_BASE_URL=... TURNS_MODEL=... TURNS_CANONICALIZER=colibri \
    python3 autonomy.py --epochs 4
"""

from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from llm_reasoner import (  # noqa: E402
    make_llm_canonicalizer, make_llm_reasoner, make_llm_rephraser)
from orchestrator import Orchestrator  # noqa: E402
from eval_scale import SCALE_TASKS  # noqa: E402
from eval_transfer import TRANSFER_TASKS  # noqa: E402


def _orch(item: dict, tdir: Path, data_dir: Path, escalate: str | None,
          max_reframes: int) -> Orchestrator:
    target = tdir / item["target"]
    target.write_text(item["stub"], encoding="utf-8")
    reasoner = make_llm_reasoner(str(target), item["test"])
    esc = (make_llm_reasoner(str(target), item["test"], model_override=escalate,
                             temperature_override=0.3) if escalate else None)
    orch = Orchestrator(
        data_dir=data_dir, workspace=tdir, max_corrections=3,
        max_reframes=max_reframes, verify_memory_hits=True, use_embeddings=True,
        reasoner=reasoner, escalate_reasoner=esc, target_file=target,
        canonicalizer=make_llm_canonicalizer(),
        test_content=(tdir / item["test"]).read_text(encoding="utf-8"),
        use_router=True,
    )
    reps = make_llm_rephraser()
    if reps is not None:
        orch.reframer.rephrase_fn = reps
    return orch


def act_epoch(data_dir: Path, escalate: str | None, order: list[dict],
              max_reframes: int) -> list[dict]:
    rows = []
    for item in order:
        tdir = ROOT / item["dir"]
        orch = _orch(item, tdir, data_dir, escalate, max_reframes)
        t0 = time.time()
        res = orch.solve(item["task"])
        rows.append({"name": item["name"], "status": res.status,
                     "n_attempts": res.n_attempts, "from_memory": res.from_memory,
                     "reframed": res.reframed, "latency_s": round(time.time() - t0, 2),
                     "question": res.question})
        print(f"[act] {item['name']:10s} {res.status:9s} att={res.n_attempts} "
              f"mem={res.from_memory} {rows[-1]['latency_s']}s", flush=True)
    return rows


def reflect_practice(data_dir: Path, escalate: str | None, failed: list[dict],
                     mode: str = "paraphrase") -> list[dict]:
    """Self-directed rehearsal of the failing blocks.

    mode "paraphrase": restate the task and retry (may fail on hard blocks).
    mode "original": solve the ORIGINAL task with the teacher in a CLEAN practice
        memory, then merge the verified entry into the machine's memory so a later
        epoch can reuse it. This is the machine curing itself.
    mode "off": no rehearsal (control).
    """
    if mode == "off" or not failed:
        return []
    reps = make_llm_rephraser() if mode == "paraphrase" else None
    practiced = []
    for item in failed:
        tdir = ROOT / item["dir"]
        prac_dir = data_dir.parent / f"practice_{item['name']}"
        shutil.rmtree(prac_dir, ignore_errors=True)
        prac_dir.mkdir(parents=True, exist_ok=True)
        variant = item["task"]
        if reps is not None:
            variant = reps(item["task"], "restate the task in other words", "", []) or item["task"]
        target = tdir / item["target"]
        target.write_text(item["stub"], encoding="utf-8")
        if mode == "original" and escalate:
            # Use the teacher as the PRIMARY reasoner (this is how it solved the
            # mru boundary cold); only escalating to it with 2 corrections was not
            # enough. This is the machine learning the block it keeps failing.
            reasoner = make_llm_reasoner(str(target), item["test"],
                                         model_override=escalate,
                                         temperature_override=0.3)
            esc = None
        else:
            reasoner = make_llm_reasoner(str(target), item["test"])
            esc = (make_llm_reasoner(str(target), item["test"], model_override=escalate,
                                     temperature_override=0.3) if escalate else None)
        orch = Orchestrator(
            data_dir=prac_dir, workspace=tdir, max_corrections=3, max_reframes=3,
            verify_memory_hits=True, use_embeddings=True, reasoner=reasoner,
            escalate_reasoner=esc, target_file=target,
            canonicalizer=make_llm_canonicalizer(),
            test_content=(tdir / item["test"]).read_text(encoding="utf-8"),
            use_router=False,
        )
        res = orch.solve(variant)
        practiced.append({"name": item["name"], "status": res.status})
        print(f"[practice:{mode}] {item['name']:10s} -> {res.status}", flush=True)
        if res.status == "confirmed" and mode == "original":
            main_q = data_dir / "qmem.jsonl"
            existing = set()
            if main_q.exists():
                for line in main_q.read_text(encoding="utf-8").splitlines():
                    if line.strip():
                        existing.add(json.loads(line)["id"])
            pq = prac_dir / "qmem.jsonl"
            new = []
            if pq.exists():
                for line in pq.read_text(encoding="utf-8").splitlines():
                    if line.strip() and json.loads(line)["id"] not in existing:
                        new.append(line)
            if new:
                with main_q.open("a", encoding="utf-8") as f:
                    f.write("\n".join(new) + "\n")
                print(f"[practice:original] merged {len(new)} verified entries into memory", flush=True)
    return practiced


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--epochs", type=int, default=4)
    ap.add_argument("--data-dir", default=str(ROOT / "data_autonomy"))
    ap.add_argument("--escalate", default="")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--include-transfer", action="store_true",
                    help="add the transfer corpus (incl. the mru boundary block) so the"
                         " machine actually fails and must reflect/practice")
    ap.add_argument("--practice-mode", choices=["paraphrase", "original", "off"],
                    default="paraphrase")
    ap.add_argument("--fresh-each-epoch", action="store_true",
                    help="wipe memory each epoch (no-learning control)")
    args = ap.parse_args()
    curriculum = SCALE_TASKS + (TRANSFER_TASKS if args.include_transfer else [])

    data_dir = Path(args.data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    growth = data_dir / "growth.jsonl"
    open(growth, "w").close()  # fresh run (memory of a prior run lives separately)
    rng = random.Random(args.seed)

    for epoch in range(1, args.epochs + 1):
        if args.fresh_each_epoch:
            for name in ("qmem.jsonl", "negativ.jsonl", "clusters.json"):
                p = data_dir / name
                if p.exists():
                    p.unlink()
        order = curriculum[:]
        if epoch > 1:
            rng.shuffle(order)
        print(f"\n=== EPOCH {epoch} ===", flush=True)
        rows = act_epoch(data_dir, args.escalate or None, order, max_reframes=1)
        n = len(rows)
        confirmed = sum(r["status"] == "confirmed" for r in rows)
        pass1 = sum(r["status"] == "confirmed" and r["n_attempts"] <= 1 for r in rows)
        mem = sum(r["from_memory"] for r in rows)
        failed = [t for t, r in zip(order, rows) if r["status"] != "confirmed"]
        practiced = (reflect_practice(data_dir, args.escalate or None, failed,
                                      args.practice_mode) if failed else [])
        rec = {"epoch": epoch, "pass_rate": round(confirmed / n, 3),
               "pass_at_1": round(pass1 / n, 3),
               "memory_hit_rate": round(mem / n, 3),
               "avg_latency_s": round(sum(r["latency_s"] for r in rows) / n, 2),
               "failed_blocks": [t["name"] for t in failed],
               "practiced": practiced,
               "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        with growth.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        print(f"--- epoch {epoch}: pass {rec['pass_rate']} pass@1 {rec['pass_at_1']} "
              f"mem_hit {rec['memory_hit_rate']} avg {rec['avg_latency_s']}s", flush=True)

    print("\n=== GROWTH CURVE ===")
    for line in growth.read_text(encoding="utf-8").splitlines():
        d = json.loads(line)
        print(f"  epoch {d['epoch']}: pass {d['pass_rate']} pass@1 {d['pass_at_1']} "
              f"mem_hit {d['memory_hit_rate']} avg {d['avg_latency_s']}s "
              f"failed={d['failed_blocks']}")


if __name__ == "__main__":
    main()
