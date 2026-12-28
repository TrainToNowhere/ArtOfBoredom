"""Command line: ``python -m silly_questions.cli {stats,checkpoint <report.json>,quarantine ls}``.

- ``stats``: counts of real-use task cases and tasks (a case with its follow-ups), the repetition rate and whether the
  40-task threshold of the checkpoint is reached (data directory from ``SQ_DATA_DIR``; ``make stats``). It opens the
  main store read-only and never creates, migrates or writes a file, so it is safe while the daemon (the only writer)
  runs; a store the daemon has not migrated yet is an error (exit code 2).
- ``quarantine ls``: the answers in quarantine, oldest first, with their question and source (``make quarantine-ls``);
  opens both stores under the same rules as ``stats``. The texts are untrusted outside content, so they are printed as
  quoted literals: line breaks and control characters are escaped and cannot imitate output or steer the terminal.
- ``checkpoint``: reads ``diff``, ``diff_low``, ``cost_ratio``, ``harm_rate``, ``diff_b_d``, ``diff_b_d_low`` and
  ``notes_active`` from an evaluation ``report.json`` and prints the decision. A ``cost_ratio`` of ``null`` (an arm
  without success) counts as infinite; a missing value, a non-numeric number or a non-boolean ``notes_active`` is an
  error (exit code 2).
"""

import argparse
import json
import math
import sqlite3
import sys
from collections.abc import Sequence
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from silly_questions.config import Settings, load_settings
from silly_questions.eval.metrics import decide_checkpoint
from silly_questions.events.statistics import Statistics
from silly_questions.store.db import SCHEMA_VERSION

THRESHOLD_TASKS = 40
_QUARANTINED = """
select a.id, a.recorded_at, a.status, a.verification, q.template, s.kind, s.trust, s.location, a.content
from q.answer a left join main.question q on q.id = a.question_id left join main.source s on s.id = a.source_id
order by a.recorded_at, a.id
"""


class StoreUnreadable(Exception):
    """The memory store is missing or not migrated yet."""


def main(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m silly_questions.cli")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("stats", help="real-use case and task counts and repetition rate")
    checkpoint = commands.add_parser("checkpoint", help="go / no-go / grey from an evaluation report")
    checkpoint.add_argument("report", type=Path)
    quarantine = commands.add_parser("quarantine", help="look at unconfirmed outside content")
    quarantine.add_subparsers(dest="action", required=True).add_parser("ls", help="list the answers in quarantine")
    args = parser.parse_args(argv)
    if args.command == "checkpoint":
        return _checkpoint(args.report)
    try:
        return _stats() if args.command == "stats" else _quarantine_ls()
    except StoreUnreadable as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


def _open_main_read_only(settings: Settings) -> sqlite3.Connection:
    if not settings.main_db.is_file():
        raise StoreUnreadable(f"no memory store at {settings.main_db}")
    conn = sqlite3.connect(_read_only_uri(settings.main_db), uri=True)
    version = conn.execute("pragma user_version").fetchone()[0]
    if version < SCHEMA_VERSION:  # read-only: the daemon migrates the store when it starts
        conn.close()
        raise StoreUnreadable(
            f"the memory store has schema version {version}, this code needs {SCHEMA_VERSION}: "
            "restart the daemon once to migrate it"
        )
    return conn


def _read_only_uri(path: Path) -> str:
    return f"{path.resolve().as_uri()}?mode=ro"


def _quarantine_ls() -> int:
    settings = load_settings()
    with closing(_open_main_read_only(settings)) as conn:
        if not settings.quarantine_db.is_file():
            raise StoreUnreadable(f"no quarantine store at {settings.quarantine_db}")
        conn.execute("attach database ? as q", (_read_only_uri(settings.quarantine_db),))
        rows = conn.execute(_QUARANTINED).fetchall()
    print(f"answers in quarantine: {len(rows)}")
    for answer_id, recorded_at, status, verification, question, kind, trust, location, content in rows:
        print(f"\n{answer_id}  {recorded_at}  status: {status}  verification: {verification}")
        print(f"  question: {question!r}")
        print(f"  source: {kind!r}, trust {trust}, {location!r}")
        print(f"  content: {content!r}")
    return 0


def _stats() -> int:
    with closing(_open_main_read_only(load_settings())) as conn:
        rate = Statistics(conn, clock=lambda: datetime.now(UTC)).repetition_rate(run_kind="real")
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
        diff_low = _number(report, "diff_low")
        cost_ratio = (
            math.inf if "cost_ratio" in report and report["cost_ratio"] is None else _number(report, "cost_ratio")
        )
        harm_rate = _number(report, "harm_rate")
        diff_b_d = _number(report, "diff_b_d")
        diff_b_d_low = _number(report, "diff_b_d_low")
        notes_active = _boolean(report, "notes_active")
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    decision = decide_checkpoint(
        diff=diff,
        diff_low=diff_low,
        cost_ratio=cost_ratio,
        harm_rate=harm_rate,
        diff_b_d=diff_b_d,
        diff_b_d_low=diff_b_d_low,
        notes_active=notes_active,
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
