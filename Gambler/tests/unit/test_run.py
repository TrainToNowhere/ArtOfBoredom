import fcntl
import json
import os
import sqlite3
import time
from collections.abc import Mapping
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

import pytest
from mcp.server.mcpserver import MCPServer
from silly_questions.daemon.client import DaemonUnavailable

from gambler import run, server
from gambler.book import finish_run, start_run
from gambler.forecasts import make_forecast
from gambler.kraken import Kraken, KrakenError
from gambler.run import RunResult, failures_in_a_row, run_once
from gambler.settings import Settings, load_settings
from tests.conftest import T0
from tests.helpers import FakeKraken

GOOD = {
    "subtype": "success", "is_error": False, "result": "I waited.", "total_cost_usd": 0.5,
    "modelUsage": {
        "opus": {"inputTokens": 1, "outputTokens": 2, "cacheReadInputTokens": 3},
        "sonnet": {"inputTokens": 4},
    },
}  # fmt: skip


class FakeMemory:
    def __init__(self) -> None:
        self.up = True
        self.cases: list[dict[str, str]] = []

    def call(self, op: str, args: Mapping[str, Any]) -> Any:
        if not self.up:
            raise DaemonUnavailable("x")
        return {"evidence_cases": self.cases}


class World:
    """A book, an exchange, a memory and a ``claude`` that is a small shell script."""

    def __init__(self, tmp_path: Path, book: sqlite3.Connection) -> None:
        self.path, self.book = tmp_path, book
        finish_run(book, 1, T0, "done")
        self.settings: Settings = load_settings({"HOME": "/h", "GAMBLER_DATA_DIR": str(tmp_path)})
        self.kraken = FakeKraken(T0, USD="10000")
        self.kraken.balances["hold"] = {"USD": Decimal(1), "BTC": Decimal("0.1"), "ETH": Decimal("0.1")}
        self.memory = FakeMemory()
        self.script(f"echo '{json.dumps(GOOD)}'")

    def script(self, body: str) -> None:
        path = self.path / "claude"
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(0o755)

    def run(self, **more: Any) -> RunResult:
        return run_once(
            self.settings, cast(Kraken, self.kraken), self.memory,
            clock=lambda: self.kraken.now, env={"PATH": "/usr/bin:/bin", "HOME": "/h", "CLAUDE_X": "1"},
            claude=str(self.path / "claude"), **more,
        )  # fmt: skip

    def last(self) -> sqlite3.Row:
        return cast(sqlite3.Row, self.book.execute("select * from run order by id desc limit 1").fetchone())


@pytest.fixture
def world(tmp_path: Path, book: sqlite3.Connection) -> World:
    return World(tmp_path, book)


def test_a_run_stores_prices_values_and_what_the_agent_used(world: World) -> None:
    result = world.run()
    assert (result.status, result.reason, result.tokens, result.cost_usd) == ("done", "I waited.", 10, 0.5)
    row = world.last()
    assert (row["status"], row["tokens"], row["session_id"]) == ("done", 10, result.session_id)
    markets = {r[0] for r in world.book.execute("select market from price where run_id = ?", (row["id"],))}
    assert markets == {"BTC/USD", "ETH/USD"}
    values = dict(world.book.execute("select portfolio, total from value where run_id = ?", (row["id"],)).fetchall())
    assert values == {"agent": 10000.0, "hold": 10001.0}


def test_the_agent_starts_without_the_variables_of_an_enclosing_session(world: World) -> None:
    world.script(f"env > {world.path}/seen; pwd >> {world.path}/seen; echo '{json.dumps(GOOD)}'")
    world.run()
    seen = (world.path / "seen").read_text()
    assert "CLAUDE_X" not in seen
    assert f"{world.path}/work" in seen


def test_due_forecasts_are_settled_before_the_agent_starts(world: World) -> None:
    make_forecast(
        world.book, 1, "BTC/USD", Decimal(-1), 1, 0.5, "r", ["lesson_a"], price=Decimal(60000), base_rate=0.5, now=T0
    )
    world.kraken.now = T0 + timedelta(hours=2)
    for _ in range(4):
        world.run()
    assert world.book.execute("select came_true from settlement").fetchone()[0] == 1
    assert world.book.execute("select offered from evidence").fetchone()[0] == 3


def test_reported_evidence_is_not_offered_again(world: World) -> None:
    make_forecast(
        world.book, 1, "BTC/USD", Decimal(-1), 1, 0.5, "r", ["lesson_a"], price=Decimal(60000), base_rate=0.5, now=T0
    )
    world.kraken.now = T0 + timedelta(hours=2)
    world.memory.cases = [{"began_at": "2027-01-01T00:00:00Z", "verification": "logic"}]
    world.run()
    assert world.book.execute("select offered from evidence").fetchone()[0] == 0


def test_only_one_run_at_a_time(world: World) -> None:
    with (world.path / "run.lock").open("w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        assert world.run() == RunResult("skipped", "another run is active")
    assert world.last()["id"] == 1


def test_without_the_memory_the_agent_does_not_start_but_forecasts_are_settled(world: World) -> None:
    world.memory.up = False
    world.script("exit 9")
    assert world.run().status == "skipped"
    assert "make daemon-start" in world.last()["reason"]
    assert world.book.execute("select count(*) from value").fetchone()[0] == 2


@pytest.mark.parametrize(
    ("body", "status", "reason"),
    [
        ("echo oops >&2; exit 3", "failed", "exit code 3: oops"),
        ("exit 0", "failed", "exit code 0: no output"),
        ("echo \"You've hit your weekly limit\"; exit 1", "limit", "weekly limit"),
        ("echo \"You've hit your limit · resets 3pm\"; exit 1", "limit", "3pm"),
        ("echo \"You've hit your org's monthly spend limit\"; exit 1", "limit", "spend"),
        ("echo \"You're out of extra usage\"; exit 1", "limit", "extra"),
        ("echo 'Concurrent subagent limit reached'; exit 1", "failed", "subagent"),
        (f"echo '{json.dumps({**GOOD, 'is_error': True, 'result': 'Your session limit is hit'})}'", "limit", "hit"),
        (f"echo '{json.dumps({**GOOD, 'is_error': True, 'result': 'Not logged in'})}'", "failed", "Not logged in"),
        (f"echo '{json.dumps({'subtype': 'error_max_turns'})}'", "failed", "error_max_turns"),
        (f"echo '{json.dumps(GOOD)}'; exit 1", "failed", "I waited."),
    ],
)  # fmt: skip
def test_every_other_end_is_recorded_with_its_reason(world: World, body: str, status: str, reason: str) -> None:
    world.script(body)
    result = world.run()
    assert result.status == status
    assert result.reason is not None and reason in result.reason
    assert (world.last()["status"], world.last()["reason"]) == (status, result.reason)


def test_an_agent_that_takes_too_long_is_ended_with_its_children(world: World) -> None:
    world.script(f"sleep 60 & echo $! > {world.path}/child; wait")
    assert "longer than" in (world.run(timeout_s=0.5).reason or "")
    child = int((world.path / "child").read_text())
    for _ in range(50):
        try:
            os.kill(child, 0)
        except ProcessLookupError:
            return
        if Path(f"/proc/{child}/stat").read_text().split()[2] == "Z":
            return
        time.sleep(0.02)
    pytest.fail("the child still runs")


def test_a_descendant_that_left_the_group_does_not_hold_up_the_run(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(run, "END_TIMEOUT_S", 0.1)
    world.script("setsid sleep 3 & wait")
    began = time.monotonic()
    assert "longer than" in (world.run(timeout_s=0.3).reason or "")
    assert time.monotonic() - began < 2


def test_a_memory_that_ends_during_the_run_does_not_spoil_its_result(world: World) -> None:
    make_forecast(
        world.book, 1, "BTC/USD", Decimal(-1), 1, 0.5, "r", ["lesson_a"], price=Decimal(60000), base_rate=0.5, now=T0
    )
    world.kraken.now = T0 + timedelta(hours=2)
    answers = iter([True, True, False])
    call = world.memory.call

    def ending(op: str, args: Mapping[str, Any]) -> Any:
        world.memory.up = next(answers, False)
        return call(op, args)

    world.memory.call = ending  # type: ignore[method-assign]
    assert (world.run().status, world.last()["tokens"]) == ("done", 10)
    assert world.book.execute("select offered from evidence").fetchone()[0] == 0


def test_a_failing_exchange_fails_the_run(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken() -> None:
        raise KrakenError("no answer")

    monkeypatch.setattr(world.kraken, "pairs", broken)
    assert world.run() == RunResult("failed", "KrakenError: no answer")
    assert world.last()["status"] == "failed"


def test_an_unexpected_error_counts_as_a_failure_and_names_its_place(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def broken() -> None:
        raise KeyError("ordermin")

    monkeypatch.setattr(world.kraken, "pairs", broken)
    assert world.run() == RunResult("failed", "KeyError: 'ordermin'")
    assert world.last()["reason"] == "KeyError: 'ordermin'"
    assert "in broken" in capsys.readouterr().err


def test_an_interrupted_run_is_closed(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    def interrupted() -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(world.kraken, "pairs", interrupted)
    with pytest.raises(KeyboardInterrupt):
        world.run()
    assert (world.last()["status"], world.last()["reason"]) == ("failed", "interrupted")


def test_failures_in_a_row_ignore_limits_and_skipped_runs(book: sqlite3.Connection) -> None:
    finish_run(book, 1, T0, "failed")
    for status in ("done", "failed", "limit", "skipped", "failed"):
        finish_run(book, start_run(book, T0), T0, status)  # type: ignore[arg-type]
    assert failures_in_a_row(book) == 2


def test_the_server_process_belongs_to_the_run_of_its_environment(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    served = []
    monkeypatch.setenv("GAMBLER_RUN", "1")
    monkeypatch.setenv("GAMBLER_DATA_DIR", str(world.path))
    monkeypatch.setattr(Settings, "kraken", lambda self: world.kraken)
    monkeypatch.setattr(MCPServer, "run", lambda self, transport: served.append(transport))
    server.main()
    assert served == ["stdio"]


def test_a_system_that_never_worked_has_only_failures(book: sqlite3.Connection) -> None:
    finish_run(book, 1, T0, "failed")
    assert failures_in_a_row(book) == 1
