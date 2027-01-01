"""Command line: ``python -m gambler.cli {start,stop,status,run,result,ideas}`` (``make trade-start`` and so on)."""

import argparse
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime

from silly_questions.daemon.client import DaemonClient, DaemonUnavailable

from gambler.book import BookError, open_book, parse
from gambler.forecasts import unreported
from gambler.ideas import ideas_report
from gambler.kraken import Kraken, KrakenError
from gambler.memory import (
    TIMEOUT_S,
    Client,
    LessonUnreadable,
    Standing,
    available,
    reported_in,
    standing_in,
    strict,
    unmarked_cases,
)
from gambler.modes import DEFAULT, MODES, parse_modes, whose_turn
from gambler.result import lessons_tested, report
from gambler.run import MAX_FAILURES, RunResult, close_interrupted, failures_in_a_row, run_once
from gambler.server import utc_now
from gambler.settings import Settings, load_settings
from gambler.timer import Timer, TimerError

PASSED_ON = ("PATH", "GAMBLER_DATA_DIR", "SQ_DATA_DIR", "CLAUDE_CONFIG_DIR")  # to the runs of the timer
LAST_RUNS = 6
LAST_IDEAS = 10
NO_MEMORY = "the memory daemon does not answer; run `make daemon-start` in SillyQuestions"


@dataclass(frozen=True)
class World:
    """What the commands act on."""

    settings: Settings
    env: Mapping[str, str]
    memory: Client
    timer: Timer
    kraken: Callable[[], Kraken]
    clock: Callable[[], datetime] = utc_now
    claude: str = "claude"


def main(argv: Sequence[str]) -> int:
    settings = load_settings()
    memory = DaemonClient(settings.memory_socket, TIMEOUT_S)
    return run_command(argv, World(settings, os.environ, memory, Timer(), settings.kraken))


def run_command(argv: Sequence[str], world: World) -> int:
    parser = argparse.ArgumentParser(prog="python -m gambler.cli")
    commands = parser.add_subparsers(dest="command", required=True)
    start = commands.add_parser("start", help="start the system: a run every 30 minutes")
    commands.add_parser("stop", help="stop it; an active run finishes")
    commands.add_parser("status", help="is it running, and what did the last runs do")
    commands.add_parser("result", help="every mode against buy and hold and chance, and what was learned")
    ideas = commands.add_parser("ideas", help="the newest experiments: question, reasons, forecasts, trades, result")
    ideas.add_argument("--count", type=int, default=LAST_IDEAS, help=f"how many (default: {LAST_IDEAS})")
    run = commands.add_parser("run", help="one run now")
    run.add_argument("--timed", action="store_true", help="started by the timer: the run before may have been killed")
    for command in (start, run):
        command.add_argument("--model", help="model of the agent (default: opus)")
        command.add_argument(
            "--mode",
            type=_modes,
            default=DEFAULT,
            help=f"{', '.join(MODES)}; several, separated by commas, take turns (default: {DEFAULT})",
        )
    args = parser.parse_args(argv)
    try:
        if args.command == "start":
            return _start(world, args.model, args.mode)
        if args.command == "stop":
            return _stop(world)
        if args.command == "status":
            return _status(world)
        if args.command == "result":
            return _result(world)
        if args.command == "ideas":
            return _ideas(world, args.count)
        return _run(world, args.model, args.mode, args.timed)
    except (BookError, KrakenError, TimerError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


def _modes(text: str) -> str:
    try:
        parse_modes(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc
    return text


def _start(world: World, model: str | None, modes: str) -> int:
    if world.timer.active():
        print(
            "already running; to change the mode or the model, run `make trade-stop` first; "
            f"next run: {world.timer.next_run()}"
        )
        return 0
    if world.timer.run_active():
        print("error: a run is still active; try again when it has finished (`make trade-status`)", file=sys.stderr)
        return 1
    if not available(world.memory):
        print(f"error: {NO_MEMORY}", file=sys.stderr)
        return 1
    world.kraken()  # both fail now, not in every run
    open_book(world.settings.book).close()
    command = [sys.executable, "-I", "-m", "gambler.cli", "run", "--timed", "--mode", modes]
    command += ["--model", model] if model else []
    world.timer.start(command, {key: world.env[key] for key in PASSED_ON if key in world.env})
    print(f"started with mode {modes}; next run: {world.timer.next_run()}")
    return 0


def _stop(world: World) -> int:
    if not world.timer.active():
        print("not running")
        return 0
    world.timer.stop()
    print("stopped; an active run finishes")
    return 0


def _result(world: World) -> int:
    with closing(open_book(world.settings.book)) as conn:
        standing = strict(conn, standing_in(world.memory))
        try:
            standings = {lesson: _readable(standing, lesson) for lesson in lessons_tested(conn)}
        except DaemonUnavailable:
            standings = {}
        print(report(conn, standings))
    return 0


def _readable(standing: Standing, lesson_id: str) -> str | None:
    """None also for a lesson that the memory cannot read: that says nothing about the others."""
    try:
        return standing(lesson_id)
    except LessonUnreadable:
        return None


def _ideas(world: World, count: int) -> int:
    with closing(open_book(world.settings.book)) as conn:
        conn.execute("begin")  # all of it as it was at one moment: a run may be active
        print(ideas_report(conn, world.clock(), count))
    return 0


def _run(world: World, model: str | None, modes: str, timed: bool) -> int:
    if (timed or world.timer.active()) and _was_killed(world) and _stopped(world):
        return 1
    result = run_once(
        world.settings,
        world.kraken(),
        world.memory,
        clock=world.clock,
        env=world.env,
        mode=whose_turn(parse_modes(modes), world.clock()),
        claude=world.claude,
        model=model,
    )
    print(_outcome(result))
    if result.status == "failed" and (timed or world.timer.active()):  # a run by hand counts too
        _stopped(world)
    return 1 if result.status == "failed" else 0


def _was_killed(world: World) -> bool:
    """Whether the run before took too long and was killed; then it could not count its failure itself."""
    try:
        return close_interrupted(world.settings, world.clock())
    except BookError:
        world.timer.stop()  # no run could work
        raise


def _stopped(world: World) -> bool:
    """After a failure: stop the system if there were too many in a row."""
    with closing(open_book(world.settings.book)) as conn:
        failures = failures_in_a_row(conn)
    if failures % MAX_FAILURES:  # not `<`: after a new start it gets as many tries again
        return False
    world.timer.stop()
    print(f"stopped the system: {failures} runs failed in a row")
    return True


def _status(world: World) -> int:
    if world.timer.active():
        print(f"running; next run: {world.timer.next_run()}")
    else:
        print("not running")
    with closing(open_book(world.settings.book)) as conn:
        failures = failures_in_a_row(conn)
        if failures >= MAX_FAILURES:
            print(f"the last {failures} runs failed")
        print("\nlast runs:")
        for row in conn.execute("select * from run order by id desc limit ?", (LAST_RUNS,)):
            took = (
                f"{(parse(row['finished_at']) - parse(row['started_at'])).total_seconds():.0f} s"
                if row["finished_at"]
                else "…"
            )
            tokens = f", {row['tokens']:,} tokens" if row["tokens"] else ""
            print(
                f"  {row['id']}  {row['started_at']}  {row['mode']}  {row['status']}, {took}{tokens}: "
                f"{_short(row['reason'])}"
            )
        counts = conn.execute(
            "select (select count(*) from forecast), (select count(*) from settlement), "
            "(select count(*) from position), (select count(*) from experiment)"
        ).fetchone()
        print(
            f"\nexperiments: {counts[3]}; forecasts: {counts[0]}, of these settled: {counts[1]}; "
            f"positions and orders: {counts[2]}"
        )
        sessions = [row[0] for row in conn.execute("select session_id from run where session_id is not null")]
        try:
            missing = unreported(conn, reported_in(world.memory))
        except DaemonUnavailable:
            print(f"evidence: {NO_MEMORY}")
            return 0
    print(f"evidence for lessons that is not in the memory yet: {len(missing)}")
    for item in missing:
        print(f"  {item.lesson_id}  {item.began_at}  {item.stance}  {item.forecast_id}")
    if unmarked := unmarked_cases(world.settings.memory_db, sessions):
        print(f"cases without the category 'gambler', which SillyQuestions counts for H1: {', '.join(unmarked)}")
    return 0


def _outcome(result: RunResult) -> str:
    used = f" ({result.tokens:,} tokens)" if result.tokens else ""
    return f"{result.status}{used}: {result.reason}"


def _short(reason: str | None) -> str:
    text = " ".join((reason or "").split())
    return text if len(text) <= 160 else f"{text[:159]}…"


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
