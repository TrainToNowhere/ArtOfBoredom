"""Command line: ``python -m silly_questions.cli {stats,checkpoint <report.json>}``.

- ``stats``: counts of real-use task cases and tasks (a case with its follow-ups), the repetition rate and whether the
  40-task threshold of the checkpoint is reached (data directory from ``SQ_DATA_DIR``; ``make stats``). It opens the
  main store read-only and never creates, migrates or writes a file, so it is safe while the daemon (the only writer)
  runs; a store the daemon has not migrated yet is an error (exit code 2).
- ``checkpoint``: reads ``diff``, ``cost_ratio``, ``harm_rate``, ``diff_b_d`` and ``notes_active`` from an evaluation
  ``report.json`` and prints the decision. A ``cost_ratio`` of ``null`` (an arm without success) counts as infinite;
  a missing value, a non-numeric number or a non-boolean ``notes_active`` is an error (exit code 2).
"""

import argparse
import json
import math
import sqlite3
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from silly_questions.config import load_settings
from silly_questions.eval.metrics import decide_checkpoint
from silly_questions.events.statistics import Statistics
from silly_questions.store.db import SCHEMA_VERSION

THRESHOLD_TASKS = 40


def main(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m silly_questions.cli")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("stats", help="real-use case and task counts and repetition rate")
    checkpoint = commands.add_parser("checkpoint", help="go / no-go / grey from an evaluation report")
    checkpoint.add_argument("report", type=Path)
    args = parser.parse_args(argv)
    return _stats() if args.command == "stats" else _checkpoint(args.report)


def _stats() -> int:
    settings = load_settings()
    if not settings.main_db.is_file():
        print(f"error: no memory store at {settings.main_db}", file=sys.stderr)
        return 2
    conn = sqlite3.connect(f"{settings.main_db.resolve().as_uri()}?mode=ro", uri=True)
    try:
        version = conn.execute("pragma user_version").fetchone()[0]
        if version < SCHEMA_VERSION:  # read-only: the daemon migrates the store when it starts
            print(
                f"error: the memory store has schema version {version}, this code needs {SCHEMA_VERSION}: "
                "restart the daemon once to migrate it",
                file=sys.stderr,
            )
            return 2
        rate = Statistics(conn, clock=lambda: datetime.now(UTC)).repetition_rate(run_kind="real")
    finally:
        conn.close()
    print(f"cases: {rate.cases}")
    print(f"tasks: {rate.tasks}")
    print(f"tasks in recurring families: {rate.recurring_tasks}")
    print(f"rate: {rate.rate:.2f}")
    print(f"threshold reached: {'yes' if rate.tasks >= THRESHOLD_TASKS else 'no'}")
    return 0


def _checkpoint(path: Path) -> int:
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"error: cannot read the report {path}: {type(exc).__name__}", file=sys.stderr)
        return 2
    if not isinstance(report, dict):
        print(f"error: cannot read the report {path}: not a JSON object", file=sys.stderr)
        return 2
    try:
        diff = _number(report, "diff")
        cost_ratio = (
            math.inf if "cost_ratio" in report and report["cost_ratio"] is None else _number(report, "cost_ratio")
        )
        harm_rate = _number(report, "harm_rate")
        diff_b_d = _number(report, "diff_b_d")
        notes_active = _boolean(report, "notes_active")
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    decision = decide_checkpoint(
        diff=diff, cost_ratio=cost_ratio, harm_rate=harm_rate, diff_b_d=diff_b_d, notes_active=notes_active
    )
    print(f"decision: {decision}")
    return 0


def _value(report: dict[str, object], key: str) -> object:
    if key not in report:
        raise ValueError(f"the report has no {key!r}")
    return report[key]


def _boolean(report: dict[str, object], key: str) -> bool:
    value = _value(report, key)
    if not isinstance(value, bool):
        raise ValueError(f"{key!r} in the report is not true or false: {value!r}")
    return value


def _number(report: dict[str, object], key: str) -> float:
    value = _value(report, key)
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError(f"{key!r} in the report is not a number: {value!r}")
    return float(value)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
