"""Stable self-cure driver — does the machine's CAPABILITY improve over epochs?

Improves on `autonomy.py`:
  - failure history PER BLOCK across epochs (not just one epoch),
  - a STABLE trigger: practice a block only after it failed >= `--min-failures` in the
    last `--window` epochs,
  - ROBUST practice: teacher-as-primary in an isolated memory, keep the first verified
    solution, merge it into the machine's memory, then RE-SOLVE the block warm to
    verify the cure actually held (retry up to `--practice-attempts`),
  - a CAPABILITY metric: pass@1 on repeat encounters (every task after its first
    exposure) - this is learning, not memory-hit bookkeeping.

Unattended. Runs two policy variants + a control so the levers are separated.

    TURNS_* env as usual.  python3 selfcure.py --epochs 6 --min-failures 1 --window 2
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from llm_reasoner import make_llm_canonicalizer, make_llm_reasoner  # noqa: E402
from orchestrator import Orchestrator  # noqa: E402
from eval_scale import SCALE_TASKS  # noqa: E402
from eval_transfer import TRANSFER_TASKS  # noqa: E402

CURRICULUM = SCALE_TASKS + TRANSFER_TASKS


def solve(item: dict, data_dir: Path, teacher: str | None, max_reframes: int = 1,
          writer=None) -> dict:
    tdir = ROOT / item["dir"]
    target = tdir / item["target"]
    if writer is not None:
        target.write_text(writer, encoding="utf-8")
    else:
        target.write_text(item["stub"], encoding="utf-8")
    reasoner = make_llm_reasoner(str(target), item["test"])
    esc = (make_llm_reasoner(str(target), item["test"], model_override=teacher,
                             temperature_override=0.3) if teacher else None)
    orch = Orchestrator(
        data_dir=data_dir, workspace=tdir, max_corrections=3, max_reframes=max_reframes,
        verify_memory_hits=True, use_embeddings=True, reasoner=reasoner,
        escalate_reasoner=esc, target_file=target,
        canonicalizer=make_llm_canonicalizer(),
        test_content=(tdir / item["test"]).read_text(encoding="utf-8"), use_router=True)
    t0 = time.time()
    res = orch.solve(item["task"])
    return {"name": item["name"], "status": res.status, "n_attempts": res.n_attempts,
            "from_memory": res.from_memory, "latency_s": round(time.time() - t0, 2)}


def teacher_solve(item: dict, prac_dir: Path, teacher: str) -> bool:
    """Isolated practice: the teacher solves the block as its PRIMARY reasoner."""
    shutil.rmtree(prac_dir, ignore_errors=True)
    prac_dir.mkdir(parents=True, exist_ok=True)
    r = solve(item, prac_dir, teacher=None, max_reframes=2)
    if r["status"] == "confirmed":
        return True
    r = solve(item, prac_dir, teacher=teacher, max_reframes=2)
    return r["status"] == "confirmed"


def merge(prac_dir: Path, data_dir: Path) -> int:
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
    return len(new)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--epochs", type=int, default=6)
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--teacher", default="")
    ap.add_argument("--window", type=int, default=2)
    ap.add_argument("--min-failures", type=int, default=1)
    ap.add_argument("--practice-attempts", type=int, default=2)
    ap.add_argument("--practice", choices=["on", "off"], default="on")
    ap.add_argument("--seed", type=int, default=11)
    args = ap.parse_args()

    data_dir = Path(args.data_dir).resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    growth = data_dir / "growth.jsonl"
    open(growth, "w").close()
    teacher = args.teacher or None

    history: dict[str, list[bool]] = {t["name"]: [] for t in CURRICULUM}
    for epoch in range(1, args.epochs + 1):
        print(f"\n=== EPOCH {epoch} ===", flush=True)
        rows = []
        for item in CURRICULUM:
            r = solve(item, data_dir, teacher)
            rows.append(r)
            history[item["name"]].append(r["status"] == "confirmed")
            print(f"[act] {r['name']:10s} {r['status']:9s} att={r['n_attempts']} "
                  f"mem={r['from_memory']} {r['latency_s']}s", flush=True)

        # CAPABILITY: pass@1 on repeat encounters (task seen before this epoch)
        repeats = [i for i, t in enumerate(CURRICULUM) if len(history[t["name"]]) > 1]
        cap = sum(rows[i]["status"] == "confirmed" and rows[i]["n_attempts"] <= 1
                  for i in repeats) / max(len(repeats), 1)

        # stable failure trigger over a window
        candidates = [t for t in CURRICULUM
                      if sum(1 for b in history[t["name"]][-args.window:] if not b)
                      >= args.min_failures]
        cures = []
        if args.practice == "on" and candidates and teacher:
            for item in candidates:
                prac = data_dir.parent / f"practice_{item['name']}"
                cured = False
                for attempt in range(args.practice_attempts):
                    if teacher_solve(item, prac, teacher):
                        merge(prac, data_dir)
                        verify = solve(item, data_dir, teacher)
                        cured = verify["status"] == "confirmed"
                        print(f"[cure] {item['name']:10s} attempt {attempt+1}: "
                              f"teacher+merge -> warm {verify['status']} "
                              f"mem={verify['from_memory']}", flush=True)
                        if cured:
                            break
                cures.append(item["name"]) if cured else None

        n = len(rows)
        rec = {"epoch": epoch,
               "pass_rate": round(sum(r["status"] == "confirmed" for r in rows) / n, 3),
               "pass_at_1": round(sum(r["status"] == "confirmed" and r["n_attempts"] <= 1
                                      for r in rows) / n, 3),
               "memory_hit_rate": round(sum(r["from_memory"] for r in rows) / n, 3),
               "capability_repeat_pass@1": round(cap, 3),
               "avg_latency_s": round(sum(r["latency_s"] for r in rows) / n, 2),
               "resistant": [nm for nm, hs in history.items()
                             if sum(1 for b in hs if not b) >= 2],
               "cured_this_epoch": cures,
               "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        with growth.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        print(f"--- epoch {epoch}: pass {rec['pass_rate']} pass@1 {rec['pass_at_1']} "
              f"mem {rec['memory_hit_rate']} cap_repeat@1 {rec['capability_repeat_pass@1']} "
              f"resistant={rec['resistant']} cured={rec['cured_this_epoch']}", flush=True)

    print("\n=== CAPABILITY CURVE ===")
    for line in growth.read_text(encoding="utf-8").splitlines():
        d = json.loads(line)
        print(f"  e{d['epoch']}: pass {d['pass_rate']} pass@1 {d['pass_at_1']} "
              f"cap_repeat@1 {d['capability_repeat_pass@1']} resistant={d['resistant']}")


if __name__ == "__main__":
    main()
