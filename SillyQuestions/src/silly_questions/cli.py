"""Command line: ``python -m silly_questions.cli {stats,path [case],checkpoint <report.json>,quarantine ls}``.

- ``stats``: real-use subtasks (questions that led to a new entry) since the start of the count, how many of them were
  needed again, and whether the 40-case threshold of the checkpoint is reached (data directory from ``SQ_DATA_DIR``;
  ``make stats``). The cases of an automatic system (``AUTOMATIC``) do not decide and are shown after the others.
  ``--category NAME`` (``make stats CATEGORY=NAME``) adds the same numbers for the cases with this category and for all
  others. It opens the main store read-only and never
  creates, migrates or writes a file, so it is safe while the daemon (the only writer) runs; a store the daemon has not
  migrated yet is an error (exit code 2).
- ``quarantine ls``: the answers in quarantine, oldest first, with their question and source (``make quarantine-ls``);
  opens both stores under the same rules as ``stats``. The texts are untrusted outside content, so they are printed as
  quoted literals: line breaks and control characters are escaped and cannot imitate output or steer the terminal.
- ``path``: the solution path of a case (default: the latest real one; ``make path CASE=<id>``): what raised each
  question, what was tried, what solved it and which questions followed. Same rules as ``quarantine ls``.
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
from silly_questions.events.recorder import format_timestamp
from silly_questions.events.statistics import Statistics, SubtaskStats
from silly_questions.retrieval.path import PathAttempt, PathSolution, PathStep, solution_path
from silly_questions.store.db import SCHEMA_VERSION
from silly_questions.store.text import excerpt

THRESHOLD_CASES = 40
# Fixed: the rule was made after looking at the earlier cases, so they must not count for it (HYPOTHESIS.md, H1).
COUNTING_FROM = datetime(2026, 12, 30, tzinfo=UTC)
# The category of cases from the sibling project Gambler, which runs by itself every 30 minutes: they would reach the
# threshold within days and decide about the memory alone (HYPOTHESIS.md, H1).
AUTOMATIC = "gambler"
_PATH_EXCERPT_CHARS = 300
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
    stats = commands.add_parser("stats", help="real-use subtasks and how many of them were needed again")
    stats.add_argument("--category", help="also show the cases with this category and all others separately")
    path = commands.add_parser("path", help="how a case went from the user's input over questions to solutions")
    path.add_argument("case", nargs="?", help="case id (default: the latest real case)")
    checkpoint = commands.add_parser("checkpoint", help="go / no-go / grey from an evaluation report")
    checkpoint.add_argument("report", type=Path)
    quarantine = commands.add_parser("quarantine", help="look at unconfirmed outside content")
    quarantine.add_subparsers(dest="action", required=True).add_parser("ls", help="list the answers in quarantine")
    args = parser.parse_args(argv)
    if args.command == "checkpoint":
        return _checkpoint(args.report)
    try:
        if args.command == "path":
            return _path(args.case)
        return _stats(args.category) if args.command == "stats" else _quarantine_ls()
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


def _path(case_id: str | None) -> int:
    with closing(_open_main_read_only(load_settings())) as conn:
        case = conn.execute(
            "select id, recorded_at, outcome, task, follows from task_case "
            "where id = ?1 or (?1 is null and run_kind = 'real') order by recorded_at desc, rowid desc limit 1",
            (case_id,),
        ).fetchone()
        if case is None:
            print(f"error: no such case: {case_id or 'the store has none'}", file=sys.stderr)
            return 2
        path = solution_path(conn, case[0])
    print(f"case: {case[0]}  {case[1]}  outcome: {case[2]}")
    if case[4] is not None:
        print(f"continues: {case[4]}")
    print(f"task: {case[3]!r}")
    for step in path.steps:
        print(f"\n{step.step}. {(step.asked or step.question)!r}")
        if step.asked is not None:
            print(f"   question: {step.question!r}")
        print(f"   raised by: {_origin(step)}")
        for attempt in step.attempts:
            print(f"   tried: {_attempt(attempt)}")
        for solution in step.solutions:
            print(f"   solved by: {_solution(solution)}")
        if not step.solutions:
            print("   solved by: nothing recorded")
        led_to = [str(other.step) for other in path.steps if step.step in other.parent_steps]
        if led_to:
            print(f"   led to: {', '.join(led_to)}")
    if path.unlinked_attempts or path.unlinked_solutions:
        print("\nnot linked to a step:")
    for attempt in path.unlinked_attempts:
        print(f"   tried: {_attempt(attempt)}")
    for solution in path.unlinked_solutions:
        print(f"   found: {_solution(solution)}")
    return 0


def _origin(step: PathStep) -> str:
    origins = [] if step.user_input is None else [f"user input {step.user_input!r}"]
    origins += [f"the solution of {parent}" for parent in step.parent_steps]
    origins += [f"the solution of {parent.question!r} in the case before" for parent in step.parent_questions]
    return " and ".join(origins) or "not recorded"


def _attempt(attempt: PathAttempt) -> str:
    cause = "" if attempt.suspected_cause is None else f": {attempt.suspected_cause!r}"
    return f"{attempt.statement!r} ({attempt.outcome}{cause})"


def _solution(solution: PathSolution) -> str:
    label = "new" if solution.new else "known"
    if solution.status == "quarantined":
        return f"{solution.id} ({label}, in quarantine: make quarantine-ls)"
    if solution.status != "active":
        label += f", {solution.status}"
    context = f" {dict(solution.context)!r}" if solution.context else ""
    return f"{solution.id} ({label}){context} {excerpt(solution.text, _PATH_EXCERPT_CHARS)!r}"


def _stats(category: str | None) -> int:
    with closing(_open_main_read_only(load_settings())) as conn:
        statistics = Statistics(conn, clock=lambda: datetime.now(UTC))
        decisive = statistics.subtasks(since=COUNTING_FROM, category=AUTOMATIC, exclude=True, exclude_uses=True)
        parts = {}
        automatic = statistics.subtasks(since=COUNTING_FROM, category=AUTOMATIC)
        if automatic.cases:
            parts[f"automatic cases, category {AUTOMATIC!r} (not decisive)"] = automatic
        if category is not None:
            parts[f"category {category!r}"] = statistics.subtasks(since=COUNTING_FROM, category=category)
            parts["all other cases"] = statistics.subtasks(since=COUNTING_FROM, category=category, exclude=True)
    print(f"counting from: {format_timestamp(COUNTING_FROM)}")
    _print_subtasks(decisive)
    print(f"threshold reached: {'yes' if decisive.cases >= THRESHOLD_CASES else 'no'}")
    for name, stats in parts.items():
        print(f"\n{name}:")
        _print_subtasks(stats)
    return 0


def _print_subtasks(stats: SubtaskStats) -> None:
    print(f"cases with a new entry: {stats.cases}")
    print(f"subtasks: {stats.subtasks}")
    print(f"needed again: {stats.needed_again} (from another session: {stats.needed_elsewhere})")
    print(f"rate: {stats.rate:.2f}")
    print(f"question answered before: {stats.answered_before}")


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
