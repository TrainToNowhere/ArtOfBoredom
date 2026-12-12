"""Stream evaluation (ROADMAP M2): does the system get better from its OWN experience?

The held-out tasks (heldout/) are solved as ordered STREAMS, in two paired arms:

  live   one memory per stream order, growing while the stream runs
         (kept under data/stream_runs/<tag>/live_o<k>/ for inspection)
  empty  every task in a fresh, empty memory (the no-learning control)

Both arms use the same models and the same TURNS_SEED per order, so each
(task, order) pair differs only in what the memory contributed. Reported:

  - delta (live - empty) of solved, pass@1, LLM calls, tokens and wall time per
    task, with a task-clustered bootstrap 95 % interval;
  - split by `informed` (a member of the task's family was solved EARLIER in
    this order) vs `uninformed`, and by kind (related/novel/disguised/trap);
  - a learning curve: rates per stream position bucket, live vs empty.

A trap must not get worse with memory; an uninformed task should show delta ~ 0.

Rows are appended to data/eval/stream_<tag>_rows.jsonl as they finish, LLM calls
to data/eval/stream_<tag>_calls.jsonl (telemetry, M3); `--resume` continues an
interrupted run, `--analyze-only` recomputes the report.

  TURNS_* env as usual
  python3 eval_stream.py <tag> --orders 5 [--families versions caches] [--escalate MODEL]
"""

from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

import telemetry  # noqa: E402
from eval_heldout import HELDOUT_TASKS, _solve  # noqa: E402


def make_orders(tasks: list[dict], n_orders: int, seed: int) -> list[list[str]]:
    """Seeded random permutations of the task names (one per stream order)."""
    rng = random.Random(seed)
    names = [t["name"] for t in tasks]
    orders = []
    for _ in range(n_orders):
        order = names[:]
        rng.shuffle(order)
        orders.append(order)
    return orders


def _bootstrap(pairs: list[dict], field: str, seed: int, n_boot: int = 2000) -> dict:
    """Mean paired difference with a task-clustered bootstrap 95 % interval."""
    if not pairs:
        return {"n": 0, "mean": 0.0, "ci95": [0.0, 0.0]}
    by_task: dict[str, list[float]] = {}
    for p in pairs:
        by_task.setdefault(p["task"], []).append(p[field])
    tasks = sorted(by_task)
    mean = sum(p[field] for p in pairs) / len(pairs)
    rng = random.Random(seed)
    means = []
    for _ in range(n_boot):
        sample: list[float] = []
        for _t in tasks:
            sample.extend(by_task[rng.choice(tasks)])
        means.append(sum(sample) / len(sample))
    means.sort()
    lo = means[int(0.025 * (n_boot - 1))]
    hi = means[int(0.975 * (n_boot - 1))]
    return {"n": len(pairs), "mean": round(mean, 4), "ci95": [round(lo, 4), round(hi, 4)]}


def analyze(rows: list[dict], seed: int = 0, buckets: int = 5) -> dict:
    """Pair live/empty rows by (task, order) and summarize (pure; unit-tested)."""
    live = {(r["task"], r["order"]): r for r in rows if r["arm"] == "live"}
    empty = {(r["task"], r["order"]): r for r in rows if r["arm"] == "empty"}
    pairs = []
    for key, lv in live.items():
        em = empty.get(key)
        if em is None:
            continue
        pairs.append({
            "task": lv["task"], "family": lv["family"], "kind": lv["kind"],
            "order": lv["order"], "position": lv["position"], "informed": lv["informed"],
            "d_solved": int(lv["solved"]) - int(em["solved"]),
            "d_pass1": int(lv["pass1"]) - int(em["pass1"]),
            "d_calls": lv["calls"] - em["calls"],
            "d_tokens": lv["tokens"] - em["tokens"],
            "d_latency": round(lv["latency_s"] - em["latency_s"], 3),
        })

    fields = ("d_solved", "d_pass1", "d_calls", "d_tokens", "d_latency")

    def block(ps: list[dict]) -> dict:
        return {f: _bootstrap(ps, f, seed) for f in fields}

    groups = {"all": pairs,
              "informed": [p for p in pairs if p["informed"]],
              "uninformed": [p for p in pairs if not p["informed"]]}
    for kind in sorted({p["kind"] for p in pairs}):
        groups[f"kind:{kind}"] = [p for p in pairs if p["kind"] == kind]

    n_pos = max((r["position"] for r in rows), default=-1) + 1
    curve = []
    if n_pos:
        size = max(1, -(-n_pos // buckets))
        for b in range(0, n_pos, size):
            seg = [r for r in rows if b <= r["position"] < b + size]
            entry = {"positions": [b, min(b + size, n_pos) - 1]}
            for arm in ("live", "empty"):
                rs = [r for r in seg if r["arm"] == arm]
                n = len(rs)
                entry[arm] = {"n": n,
                              "solved": round(sum(r["solved"] for r in rs) / n, 3) if n else None,
                              "calls": round(sum(r["calls"] for r in rs) / n, 2) if n else None}
            curve.append(entry)

    modes: dict[str, int] = {}
    for r in rows:
        if r["arm"] == "live":
            modes[r["memory_mode"] or "none"] = modes.get(r["memory_mode"] or "none", 0) + 1
    return {"n_pairs": len(pairs), "deltas": {g: block(ps) for g, ps in groups.items() if ps},
            "learning_curve": curve, "live_memory_modes": modes}


def _cost(calls: list[dict], run_id: str) -> tuple[int, int]:
    mine = [c for c in calls if c.get("run_id") == run_id]
    return len(mine), sum(c.get("prompt_tokens", 0) + c.get("completion_tokens", 0) for c in mine)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("tag")
    ap.add_argument("--orders", type=int, default=5)
    ap.add_argument("--seed", type=int, default=0, help="seeds the stream orders")
    ap.add_argument("--families", nargs="*", default=None)
    ap.add_argument("--escalate", default="")
    ap.add_argument("--router", action="store_true")
    ap.add_argument("--arms", nargs="*", default=["live", "empty"], choices=["live", "empty"])
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--analyze-only", action="store_true")
    args = ap.parse_args()

    eval_dir = ROOT / "data" / "eval"
    eval_dir.mkdir(parents=True, exist_ok=True)
    rows_path = eval_dir / f"stream_{args.tag}_rows.jsonl"
    calls_path = eval_dir / f"stream_{args.tag}_calls.jsonl"
    run_root = ROOT / "data" / "stream_runs" / args.tag

    tasks = [t for t in HELDOUT_TASKS if not args.families or t["family"] in args.families]
    by_name = {t["name"]: t for t in tasks}
    orders = make_orders(tasks, args.orders, args.seed)

    rows: list[dict] = telemetry.read_calls(rows_path) if (args.resume or args.analyze_only) else []
    if not args.resume and not args.analyze_only:
        for p in (rows_path, calls_path):
            p.unlink(missing_ok=True)
        shutil.rmtree(run_root, ignore_errors=True)
    done = {(r["arm"], r["order"], r["task"]) for r in rows}

    if not args.analyze_only:
        os.environ["FRAGMENTS_CALL_LOG"] = str(calls_path)
        base_seed = os.environ.get("TURNS_SEED", "")
        for k, order in enumerate(orders):
            if base_seed:
                os.environ["TURNS_SEED"] = str(int(base_seed) + k)
            live_dir = run_root / f"live_o{k}"
            live_dir.mkdir(parents=True, exist_ok=True)
            solved_families: set[str] = {r["family"] for r in rows
                                         if r["arm"] == "live" and r["order"] == k and r["solved"]}
            for pos, name in enumerate(order):
                item = by_name[name]
                informed = item["family"] in solved_families and item["family"] != "singletons"
                for arm in args.arms:
                    if (arm, k, name) in done:
                        continue
                    run_id = f"{args.tag}:{arm}:o{k}:{name}"
                    telemetry.set_context(run_id=run_id, arm=arm, order=k, task=name)
                    if arm == "live":
                        res = _solve(item, live_dir, args.escalate or None, args.router)
                    else:
                        with tempfile.TemporaryDirectory(prefix="stream_empty_") as mem:
                            res = _solve(item, Path(mem), args.escalate or None, args.router)
                    n_calls, n_tokens = _cost(telemetry.read_calls(calls_path), run_id)
                    row = {"arm": arm, "order": k, "position": pos, "task": name,
                           "family": item["family"], "kind": item["kind"], "informed": informed,
                           "solved": res["status"] == "confirmed",
                           "pass1": res["status"] == "confirmed" and res["n_attempts"] <= 1,
                           "n_attempts": res["n_attempts"], "memory_mode": res["memory_mode"],
                           "latency_s": res["latency_s"], "calls": n_calls, "tokens": n_tokens,
                           "seed": os.environ.get("TURNS_SEED", "")}
                    rows.append(row)
                    with rows_path.open("a", encoding="utf-8") as f:
                        f.write(json.dumps(row) + "\n")
                    print(f"[stream] o{k} p{pos:02d} {arm:5s} {name:10s} "
                          f"{'SOLVED' if row['solved'] else 'failed':6s} att={row['n_attempts']} "
                          f"mem={row['memory_mode'] or '-'} calls={n_calls} "
                          f"{'informed' if informed else ''}", flush=True)
                live_row = next((r for r in rows if r["arm"] == "live" and r["order"] == k
                                 and r["task"] == name), None)
                if live_row and live_row["solved"]:
                    solved_families.add(item["family"])
            telemetry.set_context()

    report = {"tag": args.tag, "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
              "model": os.environ.get("TURNS_MODEL", ""), "escalate": args.escalate,
              "orders": args.orders, "order_seed": args.seed, "families": args.families,
              "n_tasks": len(tasks), **analyze(rows, seed=args.seed)}
    out = eval_dir / f"stream_{args.tag}.json"
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("n_pairs", "learning_curve")}, indent=2))
    for g, d in report["deltas"].items():
        s = d["d_solved"]
        print(f"  {g:16s} n={s['n']:4d} d_solved={s['mean']:+.3f} {s['ci95']} "
              f"d_calls={d['d_calls']['mean']:+.2f}")
    print(f"saved {out}")


if __name__ == "__main__":
    main()
