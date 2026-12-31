"""Command line: ``python -m gambler.cli {start,stop,status,run,result}`` (``make trade-start`` and so on)."""

import argparse
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime

from silly_questions.daemon.client import DaemonClient, DaemonUnavailable

from gambler.book import open_book, parse
from gambler.forecasts import unreported
from gambler.kraken import Kraken, KrakenError
from gambler.memory import TIMEOUT_S, Client, available, reported_in, unmarked_cases
from gambler.result import report
from gambler.run import MAX_FAILURES, RunResult, failures_in_a_row, run_once
from gambler.server import utc_now
from gambler.settings import Settings, load_settings
from gambler.timer import Timer, TimerError
from gambler.trading import set_up_portfolios

PASSED_ON = ("PATH", "GAMBLER_DATA_DIR", "SQ_DATA_DIR", "CLAUDE_CONFIG_DIR")  # to the runs of the timer
LAST_RUNS = 6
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
    commands.add_parser("result", help="portfolio and forecasts against buy and hold, chance and the base rate")
    run = commands.add_parser("run", help="one run now")
    run.add_argument("--timed", action="store_true", help="stop the timer after too many failures in a row")
    for command in (start, run):
        command.add_argument("--model", help="model of the agent (default: opus)")
    args = parser.parse_args(argv)
    try:
        if args.command == "start":
            return _start(world, args.model)
        if args.command == "stop":
            return _stop(world)
        if args.command == "status":
            return _status(world)
        if args.command == "result":
            with closing(open_book(world.settings.book)) as conn:
                print(report(conn))
            return 0
        return _run(world, args.model, args.timed)
    except (KrakenError, TimerError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


def _start(world: World, model: str | None) -> int:
    if world.timer.active():
        print(f"already running; next run: {world.timer.next_run()}")
        return 0
    if world.timer.run_active():
        print("error: a run is still active; try again when it has finished (`make trade-status`)", file=sys.stderr)
        return 1
    if not available(world.memory):
        print(f"error: {NO_MEMORY}", file=sys.stderr)
        return 1
    if set_up_portfolios(world.kraken()):
        print("portfolios created: the agent's, and buy and hold with half BTC and half ETH")
    command = [sys.executable, "-I", "-m", "gambler.cli", "run", "--timed", *(["--model", model] if model else [])]
    world.timer.start(command, {key: world.env[key] for key in PASSED_ON if key in world.env})
    print(f"started; next run: {world.timer.next_run()}")
    return 0


def _stop(world: World) -> int:
    if not world.timer.active():
        print("not running")
        return 0
    world.timer.stop()
    print("stopped; an active run finishes")
    return 0


def _run(world: World, model: str | None, timed: bool) -> int:
    kraken = world.kraken()
    if not timed:
        set_up_portfolios(kraken)
    result = run_once(
        world.settings, kraken, world.memory, clock=world.clock, env=world.env, claude=world.claude, model=model
    )
    print(_outcome(result))
    if timed and result.status == "failed":
        with closing(open_book(world.settings.book)) as conn:
            failures = failures_in_a_row(conn)
        if failures % MAX_FAILURES == 0:  # not `>=`: after a new start it gets as many tries again
            world.timer.stop()
            print(f"stopped the system: {failures} runs failed in a row")
    return 1 if result.status == "failed" else 0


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
            took = f"{(parse(row['finished_at']) - parse(row['started_at'])).seconds} s" if row["finished_at"] else "…"
            tokens = f", {row['tokens']:,} tokens" if row["tokens"] else ""
            print(f"  {row['id']}  {row['started_at']}  {row['status']}, {took}{tokens}: {_short(row['reason'])}")
        counts = conn.execute(
            "select (select count(*) from forecast), (select count(*) from settlement), "
            "(select count(*) from trade where status = 'filled')"
        ).fetchone()
        print(f"\nforecasts: {counts[0]}, of these settled: {counts[1]}; trades: {counts[2]}")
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
