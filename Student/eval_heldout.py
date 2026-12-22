"""Held-out evaluation: tasks that appear in NO training set, NO label description
and NO earlier corpus (heldout/tasks/*). Created 2026-12-07 after the review found
train-on-test leakage (semver in the adapter training data) and disguise hints in
the canonical-label vocabulary.

Tasks live in heldout/tasks/<name>/ (test_<name>.py + task.json), grouped in
FAMILIES of related building blocks (for the stream eval, eval_stream.py).
Kinds:
  novel      building blocks the machine has never seen (no label exists)
  related    a sibling of other tasks in the same family (reuse should help)
  disguised  a known block under new names/format (should map to `base`)
  trap       shares a coarse label with a known block but needs DIFFERENT
             behavior (fifo vs lru, kelvin vs celsius/fahrenheit): reusing the
             known solution must fail - tests that memory does not over-reuse

Each (task, repeat) runs in a FRESH memory directory so repeats are independent:
  --memory cold   empty memory
  --memory warm   a copy of --seed-memory (default data/qmem.jsonl), the
                  machine's experience from the base/transfer corpora
Rates are reported with Wilson 95 % intervals; n = tasks x repeats.

  TURNS_* env as usual (TURNS_SEED makes sampling reproducible where supported)
  python3 eval_heldout.py <tag> --memory warm --repeats 3 [--escalate MODEL]
Reference solutions live in heldout/reference/ (outside the task dirs) and are
checked by tools/check_heldout.py (`make heldout-check`), not used here.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from stats import rate  # noqa: E402

HELDOUT_DIR = ROOT / "heldout"


def make_stub(reference_source: str) -> str:
    """Derive the starting stub from a reference solution (signatures only).

    Keeps typing imports, public functions and classes with their signatures; every body
    becomes `raise NotImplementedError`; private helpers and module constants are
    dropped, so the stub leaks no solution.
    """
    import ast

    tree = ast.parse(reference_source)
    raise_body = [ast.Raise(exc=ast.Name(id="NotImplementedError", ctx=ast.Load()), cause=None)]

    def stub_fn(fn: ast.FunctionDef) -> ast.FunctionDef:
        fn.body = list(raise_body)
        fn.decorator_list = [d for d in fn.decorator_list
                             if isinstance(d, ast.Name) and d.id in ("staticmethod", "classmethod")]
        return fn

    body: list[ast.stmt] = []
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module in ("typing", "__future__"):
            body.append(node)  # annotations only; other imports would hint the solution
        elif isinstance(node, ast.FunctionDef) and not node.name.startswith("_"):
            body.append(stub_fn(node))
        elif isinstance(node, ast.ClassDef) and not node.name.startswith("_"):
            node.body = [stub_fn(b) for b in node.body if isinstance(b, ast.FunctionDef)] or \
                [ast.Pass()]
            body.append(node)
    tree.body = body
    return ast.unparse(ast.fix_missing_locations(tree)) + "\n"


def load_tasks(root: Path = HELDOUT_DIR) -> list[dict]:
    """Held-out registry: one `task.json` per task directory, stub from the reference.

    task.json keys: name, family, kind (novel|related|disguised|trap), base (a
    known corpus label or null), target, task. `dir`, `test` and `stub` are derived.
    """
    tasks = []
    for meta_path in sorted((root / "tasks").glob("*/task.json")):
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        name = meta["name"]
        ref = root / "reference" / meta["target"]
        meta["dir"] = str(meta_path.parent.relative_to(ROOT))
        meta["test"] = f"test_{name}.py"
        meta["stub"] = make_stub(ref.read_text(encoding="utf-8")) if ref.exists() else ""
        tasks.append(meta)
    return tasks


HELDOUT_TASKS = load_tasks()


def _solve(item: dict, data_dir: Path, escalate: str | None, use_router: bool) -> dict:
    from llm_reasoner import make_llm_canonicalizer, make_llm_reasoner, make_llm_rephraser
    from orchestrator import Orchestrator

    tdir = ROOT / item["dir"]
    target = tdir / item["target"]
    target.write_text(item["stub"], encoding="utf-8")
    reasoner = make_llm_reasoner(str(target), item["test"])
    esc = (make_llm_reasoner(str(target), item["test"], model_override=escalate,
                             temperature_override=0.3) if escalate else None)
    orch = Orchestrator(
        data_dir=data_dir, workspace=tdir, max_corrections=3, max_reframes=1,
        verify_memory_hits=True, use_embeddings=True, reasoner=reasoner,
        escalate_reasoner=esc, target_file=target, canonicalizer=make_llm_canonicalizer(),
        test_content=(tdir / item["test"]).read_text(encoding="utf-8"), use_router=use_router)
    reps = make_llm_rephraser()
    if reps is not None:
        orch.reframer.rephrase_fn = reps
    try:
        res = orch.solve(item["task"])
    finally:
        target.write_text(item["stub"], encoding="utf-8")  # leave the task dir clean
    return {"name": item["name"], "kind": item["kind"], "base": item["base"],
            "status": res.status, "n_attempts": res.n_attempts, "reframed": res.reframed,
            "memory_mode": res.memory_mode, "canonical": res.canonical,
            "latency_s": res.latency_s}


def summarize(rows: list[dict]) -> dict:
    """Aggregate rows into rates with Wilson intervals (overall and per kind)."""
    def block(rs: list[dict]) -> dict:
        n = len(rs)
        ok = sum(r["status"] == "confirmed" for r in rs)
        p1 = sum(r["status"] == "confirmed" and r["n_attempts"] <= 1 for r in rs)
        modes: dict[str, int] = {}
        for r in rs:
            modes[r["memory_mode"] or "none"] = modes.get(r["memory_mode"] or "none", 0) + 1
        out = {"pass": rate(ok, n), "pass_at_1": rate(p1, n), "memory_modes": modes,
               "avg_latency_s": round(sum(r["latency_s"] for r in rs) / n, 2) if n else 0.0}
        with_base = [r for r in rs if r["base"]]
        if with_base:
            hit = sum(r["canonical"] == r["base"] for r in with_base)
            out["canonical_matches_base"] = rate(hit, len(with_base))
        return out

    kinds = sorted({r["kind"] for r in rows})
    return {"overall": block(rows), "by_kind": {k: block([r for r in rows if r["kind"] == k])
                                               for k in kinds}}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("tag")
    ap.add_argument("--memory", choices=["cold", "warm"], default="cold")
    ap.add_argument("--seed-memory", default=str(ROOT / "data" / "qmem.jsonl"))
    ap.add_argument("--repeats", type=int, default=3)
    ap.add_argument("--escalate", default="")
    ap.add_argument("--router", action="store_true")
    ap.add_argument("--only", nargs="*", default=None, help="task names to run")
    args = ap.parse_args()

    tasks = [t for t in HELDOUT_TASKS if not args.only or t["name"] in args.only]
    base_seed = os.environ.get("TURNS_SEED", "")
    rows: list[dict] = []
    t0 = time.time()
    for rep in range(args.repeats):
        if base_seed:
            os.environ["TURNS_SEED"] = str(int(base_seed) + rep)
        for item in tasks:
            with tempfile.TemporaryDirectory(prefix="heldout_mem_") as mem:
                if args.memory == "warm" and Path(args.seed_memory).exists():
                    shutil.copy(args.seed_memory, Path(mem) / "qmem.jsonl")
                row = _solve(item, Path(mem), args.escalate or None, args.router)
            row["repeat"] = rep
            rows.append(row)
            print(f"[heldout] r{rep} {row['name']:10s} {row['kind']:9s} {row['status']:9s} "
                  f"att={row['n_attempts']} mem={row['memory_mode'] or '-'} "
                  f"canon={row['canonical']}", flush=True)

    report = {"tag": args.tag, "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
              "memory": args.memory, "repeats": args.repeats,
              "model": os.environ.get("TURNS_MODEL", ""), "escalate": args.escalate,
              "seed": base_seed, "total_time_s": round(time.time() - t0, 1),
              **summarize(rows), "rows": rows}
    out = ROOT / "data" / "eval" / f"heldout_{args.tag}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("overall", "by_kind")}, indent=2))
    print(f"saved {out}")


if __name__ == "__main__":
    main()
