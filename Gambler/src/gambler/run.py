"""One run: prices, settlements, then the agent. The book records how it ended, unless another run was active."""

import contextlib
import fcntl
import json
import os
import re
import signal
import sqlite3
import subprocess
import sys
import time
import traceback
import uuid
from collections.abc import Callable, Iterator, Mapping
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from silly_questions.daemon.client import DaemonClient, DaemonUnavailable
from silly_questions.launcher import agents_json, command, scrubbed_env

from gambler.book import (
    RunStatus,
    end_interrupted,
    finish_run,
    latest_prices,
    open_book,
    save_prices,
    stamp,
    start_run,
)
from gambler.forecasts import Evidence, mark_offered, next_evidence, settle_due
from gambler.history import History
from gambler.kraken import Kraken
from gambler.markets import allowed, load_excluded
from gambler.memory import TIMEOUT_S, Client, available, reported_in, standing_in
from gambler.modes import DEFAULT, MODES, Mode
from gambler.patterns import try_watched
from gambler.positions import MAIN_MARKETS, Prices, account, advance_all, open_account, refill
from gambler.server import DEADLINE_ENV, RUN_ENV, SERVER_NAME
from gambler.settings import REPO, Settings

AGENT_TIMEOUT_S = 20 * 60
RUN_BUDGET_S = 24 * 60  # the timer kills the whole run after 25 minutes
KRAKEN_PATIENCE_S = 90  # for failures of the exchange, each of which can take half a minute
END_TIMEOUT_S = 5
MAX_FAILURES = 5
SETTINGS_FILE = REPO / "config" / "trader-settings.json"
PROFILE = REPO / "agents" / "trader.md"
# Not just "limit reached": other limits, such as that of concurrent subagents, are no reason to wait.
_LIMIT = re.compile(r"\b(session|weekly|usage|opus|sonnet|\d+-hour) limit\b|hit your .*limit|out of .*usage", re.I)
_TOKENS = ("inputTokens", "outputTokens", "cacheReadInputTokens", "cacheCreationInputTokens")


@dataclass(frozen=True)
class RunResult:
    status: RunStatus
    reason: str | None = None
    session_id: str | None = None
    tokens: int | None = None
    cost_usd: float | None = None


def run_once(
    settings: Settings,
    kraken: Kraken,
    memory: Client | None = None,
    *,
    clock: Callable[[], datetime],
    env: Mapping[str, str],
    mode: Mode = MODES[DEFAULT],
    claude: str = "claude",
    model: str | None = None,
    timeout_s: float = AGENT_TIMEOUT_S,
) -> RunResult:
    memory = DaemonClient(settings.memory_socket, TIMEOUT_S) if memory is None else memory
    with _lock(settings.data_dir / "run.lock") as free, closing(open_book(settings.book)) as conn:
        if not free:
            return RunResult("skipped", "another run is active")
        run_id = start_run(conn, clock(), mode.name)
        result = RunResult("failed", "interrupted")
        try:
            result = _run(conn, settings, kraken, memory, run_id, mode, clock, env, claude, model, timeout_s)
        except Exception as exc:  # whatever it was: it must count as a failure, so that the system can stop itself
            traceback.print_exc()
            result = RunResult("failed", f"{type(exc).__name__}: {exc}")
        finally:
            finish_run(
                conn,
                run_id,
                clock(),
                result.status,
                result.reason,
                session_id=result.session_id,
                tokens=result.tokens,
                cost_usd=result.cost_usd,
            )
    return result


def close_interrupted(settings: Settings, now: datetime) -> bool:
    """Close a run that was killed as failed. False if there is none, or if it is still active."""
    with _lock(settings.data_dir / "run.lock") as free, closing(open_book(settings.book)) as conn:
        return free and end_interrupted(conn, now)


def failures_in_a_row(conn: sqlite3.Connection) -> int:
    """Runs that failed since the last one that worked; skipped runs and usage limits say nothing."""
    count = 0
    for (status,) in conn.execute("select status from run where status in ('done', 'failed') order by id desc"):
        if status == "done":
            break
        count += 1
    return count


def _run(
    conn: sqlite3.Connection,
    settings: Settings,
    kraken: Kraken,
    memory: Client,
    run_id: int,
    mode: Mode,
    clock: Callable[[], datetime],
    env: Mapping[str, str],
    claude: str,
    model: str | None,
    timeout_s: float,
) -> RunResult:
    began, start = time.monotonic(), clock()
    markets = allowed(kraken.pairs(), load_excluded(settings.markets_file))
    tickers = kraken.tickers(list(markets))
    save_prices(conn, run_id, tickers)
    prices, history = latest_prices(conn), History(kraken, KRAKEN_PATIENCE_S)
    settle_due(conn, history, run_id, clock())
    advance_all(conn, run_id, history, prices, clock())
    open_account(conn, mode.name, prices, clock())
    _save_values(conn, run_id, prices, clock())
    if not available(memory):  # without its memory the agent would learn nothing
        return RunResult("skipped", "the memory daemon does not answer; start it with `make daemon-start`")
    try_watched(conn, history, run_id, tickers, standing_in(memory), start.replace(second=0, microsecond=0))
    reported = reported_in(memory)
    offered: list[Evidence] = []
    with contextlib.suppress(DaemonUnavailable):  # it answered a moment ago; the briefing tries again
        offered = next_evidence(conn, reported)
    left = min(timeout_s, RUN_BUDGET_S - (time.monotonic() - began))
    result = _ask_agent(settings, run_id, mode, clock(), env, claude, model, left)
    if result.status == "done":
        with contextlib.suppress(DaemonUnavailable):  # then it is offered once more; the run itself went well
            still_missing = set(next_evidence(conn, reported))
            mark_offered(conn, [item for item in offered if item in still_missing])
    return result


def _save_values(conn: sqlite3.Connection, run_id: int, prices: Prices, now: datetime) -> None:
    """Of all accounts, also of the modes that do not run now, so that they can be compared."""
    for mode, hold_btc, hold_eth in conn.execute("select mode, hold_btc, hold_eth from account").fetchall():
        state = account(conn, mode, prices, now)
        while refill(conn, state):
            state = account(conn, mode, prices, now)
        in_coins = state.in_coins
        others = sum(usd for market, usd in in_coins.items() if market not in MAIN_MARKETS)
        hold = hold_btc * prices[MAIN_MARKETS[0]][0] + hold_eth * prices[MAIN_MARKETS[1]][0]
        conn.execute(
            "insert into value(run_id, mode, total, hold, largest_share, exposure, other_share) "
            "values (?, ?, ?, ?, ?, ?, ?)",
            (run_id, mode, state.net, hold, max(in_coins.values(), default=0.0) / state.total)
            + (state.exposure / state.total, others / state.total),
        )


def agent_command(
    settings: Settings,
    run_id: int,
    mode: Mode,
    now: datetime,
    end: datetime,
    session_id: str,
    claude: str,
    model: str | None,
) -> list[str]:
    agents = agents_json(
        {"reasoner": PROFILE, "memory": settings.memory_repo / "agents" / "memory.md"},
        python=settings.memory_repo / ".venv" / "bin" / "python",
        data_dir=settings.memory_data_dir,
    )
    prompt = (
        f"Run {run_id} of the trading system, {stamp(now)}, mode {mode.name}. Begin with `briefing`, `markets` and "
        f"`derivatives` in one message and follow the task of your mode. Report to the memory in time: at {stamp(end)} "
        "you are stopped."
    )
    argv = ["-p", prompt, "--session-id", session_id, "--permission-mode", "dontAsk", "--output-format", "json"]
    if model:
        argv += ["--model", model]
    config = settings.data_dir / "mcp.json"
    config.write_text(json.dumps(_mcp_config(settings, run_id, end)), encoding="utf-8")
    return [claude, *command(argv, agents=agents, settings_file=SETTINGS_FILE, mcp_config=config)[1:]]


def _mcp_config(settings: Settings, run_id: int, end: datetime) -> dict[str, Any]:
    server = {
        "type": "stdio",
        "command": sys.executable,
        "args": ["-I", "-m", "gambler.server"],
        "env": {
            RUN_ENV: str(run_id),
            DEADLINE_ENV: stamp(end),
            "GAMBLER_DATA_DIR": str(settings.data_dir),
            "SQ_DATA_DIR": str(settings.memory_data_dir),
        },
        "alwaysLoad": True,
    }
    return {"mcpServers": {SERVER_NAME: server}}


def _ask_agent(
    settings: Settings,
    run_id: int,
    mode: Mode,
    now: datetime,
    env: Mapping[str, str],
    claude: str,
    model: str | None,
    timeout_s: float,
) -> RunResult:
    session_id = str(uuid.uuid4())
    workdir = settings.data_dir / "work"  # empty: nothing of the project is in the agent's sight
    workdir.mkdir(exist_ok=True)
    process = subprocess.Popen(  # noqa: S603 - argv is built here; no shell
        agent_command(settings, run_id, mode, now, now + timedelta(seconds=timeout_s), session_id, claude, model),
        cwd=workdir,
        env=scrubbed_env(env, data_dir=settings.memory_data_dir),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        stdout, stderr = process.communicate(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        _end_group(process)
        return RunResult("failed", f"the agent took longer than {timeout_s:g} s", session_id)
    finally:
        _end_group(process)
    return _result(stdout, stderr, process.returncode, session_id)


def _end_group(process: subprocess.Popen[str]) -> None:
    """End the agent and everything it started, such as its tool server."""
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(process.pid, signal.SIGKILL)
    try:
        process.communicate(timeout=END_TIMEOUT_S)
    except subprocess.TimeoutExpired:  # a descendant in a session of its own still holds the pipes
        for pipe in filter(None, (process.stdout, process.stderr)):
            pipe.close()


def _result(stdout: str, stderr: str, code: int, session_id: str) -> RunResult:
    try:
        answer = json.loads(stdout)
    except ValueError:
        answer = None
    if not isinstance(answer, dict):
        message = (stderr.strip() or stdout.strip() or "no output")[-300:]
        return RunResult("limit" if _LIMIT.search(message) else "failed", f"exit code {code}: {message}", session_id)
    usage = answer.get("modelUsage")
    models = usage.values() if isinstance(usage, dict) else ()  # unlike `usage`, it includes the memory subagent
    tokens = sum(int(model.get(kind, 0)) for model in models for kind in _TOKENS)
    text = str(answer.get("result") or answer.get("subtype") or "")
    status: RunStatus = "done"
    if answer.get("is_error") or answer.get("subtype") != "success" or code != 0:
        status = "limit" if _LIMIT.search(text) else "failed"
    return RunResult(status, text[:2000], session_id, tokens, answer.get("total_cost_usd"))


@contextlib.contextmanager
def _lock(path: Path) -> Iterator[bool]:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with path.open("w") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        yield True
