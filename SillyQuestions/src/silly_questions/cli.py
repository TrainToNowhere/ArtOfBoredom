"""Command line: ``python -m silly_questions.cli {stats,checkpoint <report.json>}``.

- ``stats``: counts of real-use task cases, the repetition rate and whether the 40-case threshold of the checkpoint is
  reached (data directory from ``SQ_DATA_DIR``; ``make stats``). It opens the main store read-only and never creates,
  migrates or writes a file, so it is safe while the daemon (the only writer) runs.
- ``checkpoint``: reads ``diff``, ``cost_ratio`` and ``harm_rate`` from an evaluation ``report.json`` and prints the
  decision. A ``cost_ratio`` of ``null`` (an arm without success) counts as infinite; a missing or non-numeric value
  is an error (exit code 2).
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

THRESHOLD_CASES = 40


def main(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m silly_questions.cli")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("stats", help="real-use case counts and repetition rate")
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
        rate = Statistics(conn, clock=lambda: datetime.now(UTC)).repetition_rate(run_kind="real")
    finally:
        conn.close()
    print(f"cases: {rate.cases}")
    print(f"in recurring families: {rate.in_recurring_families}")
    print(f"rate: {rate.rate:.2f}")
    print(f"threshold reached: {'yes' if rate.cases >= THRESHOLD_CASES else 'no'}")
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
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(f"decision: {decide_checkpoint(diff=diff, cost_ratio=cost_ratio, harm_rate=harm_rate)}")
    return 0


def _number(report: dict[str, object], key: str) -> float:
    if key not in report:
        raise ValueError(f"the report has no {key!r}")
    value = report[key]
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError(f"{key!r} in the report is not a number: {value!r}")
    return float(value)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
