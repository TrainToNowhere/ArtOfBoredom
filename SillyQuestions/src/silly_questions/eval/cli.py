"""Command line of the evaluation: ``python -m silly_questions.eval {calibrate,probe,run} --out DIR --confirm``.

All three commands run the real ``claude`` headless and spend subscription quota, so they refuse to start without
``--confirm`` (the make targets pass it only for ``CONFIRM=1``).

- ``calibrate``: arm A with and without the project fact for every logic variant; writes ``calibration.json`` and prints
  one verdict per variant (invalid pairs must be replaced before the evaluation).
- ``probe``: six runs (A, B, C, D on the first logic original, A and B on the first logic variant) and the
  extrapolated cost of the full run (24 tasks × 4 arms × 3 runs = 288 runs), says whether D changed its notes file;
  then stops.
- ``run``: B and C first, then A with the token budget set to B's mean per task, then D; writes ``report.json`` and
  ``report.md``.

The memory arms (B, C) start from ``--snapshot`` (a data directory) or, by default, from an empty store in
``<out>/snapshot``.
"""

import argparse
import json
import os
import sys
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import asdict
from pathlib import Path

from silly_questions.config import load_settings
from silly_questions.eval.calibration import run_calibration
from silly_questions.eval.funnel import funnel
from silly_questions.eval.memory_metrics import collect_memory_metrics
from silly_questions.eval.metrics import calibration_verdict
from silly_questions.eval.report import TASKS_DIR, write_report
from silly_questions.eval.runner import (
    DEFAULT_TIMEOUT_S,
    Arm,
    ModelFactory,
    RunRecord,
    run_arm,
    total_tokens,
)
from silly_questions.eval.tasks import EvalTask, load_tasks
from silly_questions.store.db import open_store

FULL_RUN_COUNT = 288


def main(argv: Sequence[str], *, env: Mapping[str, str] | None = None, models: ModelFactory | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m silly_questions.eval")
    parser.add_argument("command", choices=("calibrate", "probe", "run"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--model")
    parser.add_argument("--claude-bin", default="claude")
    parser.add_argument("--snapshot", type=Path)
    parser.add_argument("--tasks", type=Path, default=TASKS_DIR)
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_S)
    parser.add_argument("--confirm", action="store_true", help="acknowledge that this spends quota")
    args = parser.parse_args(argv)
    print("WARNING: this runs the real claude headless and spends subscription quota.", file=sys.stderr)
    if not args.confirm:
        print("refusing to start without --confirm (make: CONFIRM=1)", file=sys.stderr)
        return 2
    base_env = os.environ if env is None else env
    tasks = load_tasks(args.tasks)
    common = {"claude_bin": args.claude_bin, "model": args.model, "env": base_env, "timeout_s": args.timeout}
    if args.command == "calibrate":
        return _calibrate(tasks, args, common)
    snapshot_dir = _snapshot_dir(args, base_env)
    memory = {**common, "models": models, "snapshot_dir": snapshot_dir}
    if args.command == "probe":
        return _probe(tasks, args, memory)
    return _run(tasks, args, memory)


def _calibrate(tasks: Sequence[EvalTask], args: argparse.Namespace, common: Mapping[str, object]) -> int:
    records = run_calibration(tasks, runs=args.runs, out_dir=args.out, **common)  # type: ignore[arg-type]
    verdicts = calibration_verdict(records)
    (args.out / "calibration.json").write_text(
        json.dumps({"records": [asdict(r) for r in records], "verdicts": verdicts}, indent=2), encoding="utf-8"
    )
    for task_id, verdict in sorted(verdicts.items()):
        print(f"{task_id}: {verdict}")
    invalid = sorted(t for t, v in verdicts.items() if v != "valid")
    print(f"invalid pairs to replace before the evaluation: {', '.join(invalid) if invalid else 'none'}")
    return 0


def _probe(tasks: Sequence[EvalTask], args: argparse.Namespace, memory: Mapping[str, object]) -> int:
    original = next(t for t in tasks if t.variant_of is None and t.verifiability == "logic")
    variant = next(t for t in tasks if t.variant_of is not None and t.verifiability == "logic")
    plan: list[tuple[Arm, EvalTask]] = [
        ("A", original),
        ("B", original),
        ("C", original),
        ("D", original),
        ("A", variant),
        ("B", variant),
    ]
    records: list[RunRecord] = []
    for index, (arm, task) in enumerate(plan, start=1):
        records += run_arm(arm, [task], runs=1, out_dir=args.out / f"probe-{index}", **memory)  # type: ignore[arg-type]
    tokens = sum(total_tokens(r) for r in records) / len(plan)
    costs = [r.cost_usd for r in records if r.cost_usd is not None]
    print(f"probe: {len(plan)} runs, mean {tokens:.0f} tokens per run")
    print(f"extrapolated for {FULL_RUN_COUNT} runs: {tokens * FULL_RUN_COUNT:.0f} tokens")
    if costs:
        print(f"extrapolated cost: {sum(costs) / len(costs) * FULL_RUN_COUNT:.2f} USD")
    changed = any(r.arm == "D" and r.notes_changed for r in records)
    answer = "yes" if changed else "NO - check --add-dir and the D output (README)"
    print(f"arm D changed its notes file: {answer}")
    return 0


def _run(tasks: Sequence[EvalTask], args: argparse.Namespace, memory: Mapping[str, object]) -> int:
    records = run_arm("B", tasks, runs=args.runs, out_dir=args.out, **memory)  # type: ignore[arg-type]
    records += run_arm("C", tasks, runs=args.runs, out_dir=args.out, **memory)  # type: ignore[arg-type]
    spent: dict[str, int] = defaultdict(int)
    for r in records:
        if r.arm == "B":
            spent[r.task_id] += total_tokens(r)
    budget = {task_id: total // args.runs for task_id, total in spent.items()}
    records += run_arm("A", tasks, runs=args.runs, out_dir=args.out, budget_tokens=budget, **memory)  # type: ignore[arg-type]
    records += run_arm("D", tasks, runs=args.runs, out_dir=args.out, **memory)  # type: ignore[arg-type]
    write_report(
        records,
        collect_memory_metrics(args.out, tasks),
        args.out / "report.json",
        tasks=tasks,
        funnel_rows=funnel(args.out, tasks),
    )
    decision = json.loads((args.out / "report.json").read_text(encoding="utf-8"))["decision"]
    print(f"decision: {decision} (see {args.out / 'report.md'})")
    return 0


def _snapshot_dir(args: argparse.Namespace, env: Mapping[str, str]) -> Path:
    if args.snapshot is not None:
        return Path(args.snapshot)
    settings = load_settings(env)
    directory = Path(args.out) / "snapshot"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    open_store(directory / "memory.db", directory / "quarantine.db", vector_dim=settings.vector_dim).close()
    return directory
