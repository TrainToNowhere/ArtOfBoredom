import fcntl
import json
import os
import sqlite3
import time
from collections.abc import Mapping
from datetime import timedelta
from pathlib import Path
from typing import Any, cast

import pytest
from mcp.server.mcpserver import MCPServer
from silly_questions.daemon.client import DaemonUnavailable

from gambler import run, server
from gambler.book import finish_run, save_prices, start_run
from gambler.kraken import Kraken, KrakenError
from gambler.modes import MODES
from gambler.patterns import Finding, Pattern, Term, store, watch
from gambler.run import RunResult, close_interrupted, failures_in_a_row, run_once
from gambler.settings import Settings, load_settings
from tests.conftest import T0
from tests.helpers import FakeKraken, forecast, ticker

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
        return {"evidence_cases": self.cases, "standing": "open", "status": "active"}


class World:
    """A book, an exchange, a memory and a ``claude`` that is a small shell script."""

    def __init__(self, tmp_path: Path, book: sqlite3.Connection) -> None:
        self.path, self.book = tmp_path, book
        finish_run(book, 1, T0, "done")
        self.settings: Settings = load_settings({"HOME": "/h", "GAMBLER_DATA_DIR": str(tmp_path)})
        self.kraken = FakeKraken(T0)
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
    [values] = world.book.execute("select * from value").fetchall()
    assert (values["mode"], values["total"], values["exposure"]) == ("explorative", 10000, 0)
    assert values["hold"] == pytest.approx(9924, abs=1)


def test_every_account_is_valued_in_every_run(world: World) -> None:
    world.run()
    world.run(mode=MODES["proven"])
    assert world.last()["mode"] == "proven"
    rows = world.book.execute("select run_id, mode from value order by run_id, mode").fetchall()
    assert [tuple(row) for row in rows] == [(2, "explorative"), (3, "explorative"), (3, "proven")]


def add_position(book: sqlite3.Connection, market: str, usd: float, volume: float, entry: float) -> None:
    book.execute(
        "insert into position(run_id, mode, forecast_id, reasoning, placed_at, market, direction, leverage, usd, "
        "entry, maker, taker, half_spread, closes_at, checked_until, status, opened_at, entry_price, volume, "
        "entry_costs) values (1, 'explorative', ?, 'r', ?1, ?, 'long', 10, ?, 'market', 0, 0, 0, "
        "'2027-01-09T00:00:00Z', '2027-01-01T00:00:00Z', 'open', '2027-01-01T00:00:00Z', ?, ?, 0)".replace("?1", "'x'"),
        (forecast(book, T0, hours=200), market, usd, entry, volume),
    )


def test_the_value_shows_how_the_money_is_spread(world: World) -> None:
    world.run()
    add_position(world.book, "BTC/USD", 3000, 0.1, 50000)
    add_position(world.book, "DOGE/USD", 1000, 100, 10)
    world.run()
    row = world.book.execute("select * from value order by run_id desc").fetchone()
    assert (row["largest_share"], row["other_share"]) == (pytest.approx(0.3), pytest.approx(0.1))
    assert row["exposure"] == pytest.approx(0.6)


def test_an_account_that_lost_everything_goes_on_with_new_money(world: World) -> None:
    world.run()
    add_position(world.book, "GONE/USD", 9000, 1000, 100)
    save_prices(world.book, 2, {"GONE/USD": ticker(75)})
    world.run()
    assert world.book.execute("select refills from account").fetchone()[0] == 2
    assert world.book.execute("select total from value order by run_id desc").fetchone()[0] == -15000


def test_watched_rules_are_tested_before_the_agent_starts(world: World) -> None:
    pattern = Pattern("BTC/USD", 60, (Term("change", 1, "at_least", 0),), 1.0, 1)
    pattern_id = store(world.book, 1, pattern, Finding(9, 30, 0.6, 0.4, (0.1, 0.1), 1, T0), T0)
    watch(world.book, pattern_id, "exp_1", "lesson_a", "untested", T0)
    world.run()
    assert tuple(world.book.execute("select run_id, by_rule from forecast").fetchone()) == (2, 1)


def test_the_agent_starts_without_the_variables_of_an_enclosing_session(world: World) -> None:
    world.script(f"env > {world.path}/seen; pwd >> {world.path}/seen; echo '{json.dumps(GOOD)}'")
    world.run()
    seen = (world.path / "seen").read_text()
    assert "CLAUDE_X" not in seen
    assert f"{world.path}/work" in seen


def test_due_forecasts_are_settled_before_the_agent_starts(world: World) -> None:
    forecast(world.book, T0, move_pct=-1, hours=1, price=60000)
    world.kraken.now = T0 + timedelta(hours=2)
    for _ in range(4):
        world.run()
    assert world.book.execute("select came_true from settlement").fetchone()[0] == 1
    assert world.book.execute("select offered from evidence").fetchone()[0] == 3


def test_reported_evidence_is_not_offered_again(world: World) -> None:
    forecast(world.book, T0, move_pct=-1, hours=1, price=60000)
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
    assert world.book.execute("select count(*) from value").fetchone()[0] == 1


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
    forecast(world.book, T0, move_pct=-1, hours=1, price=60000)
    world.kraken.now = T0 + timedelta(hours=2)
    answers = iter([True, True, False])
    call = world.memory.call

    def ending(op: str, args: Mapping[str, Any]) -> Any:
        world.memory.up = next(answers, False)
        return call(op, args)

    world.memory.call = ending  # type: ignore[method-assign]
    assert (world.run().status, world.last()["tokens"]) == ("done", 10)
    assert world.book.execute("select offered from evidence").fetchone()[0] == 0


def test_a_memory_that_fails_after_the_check_does_not_cost_the_run(world: World) -> None:
    forecast(world.book, T0, move_pct=-1, hours=1, price=60000)
    world.kraken.now = T0 + timedelta(hours=2)
    call = world.memory.call

    def only_health(op: str, args: Mapping[str, Any]) -> Any:
        world.memory.up = op == "health"
        return call(op, args)

    world.memory.call = only_health  # type: ignore[method-assign]
    assert world.run().status == "done"


def test_a_rule_can_be_tested_in_every_run_although_runs_begin_a_little_late(world: World) -> None:
    pattern = Pattern("BTC/USD", 60, (Term("change", 1, "at_least", 0),), 1.0, 1)
    pattern_id = store(world.book, 1, pattern, Finding(9, 30, 0.6, 0.4, (0.1, 0.1), 1, T0), T0)
    watch(world.book, pattern_id, "exp_1", "lesson_a", "untested", T0)
    for hours, seconds in enumerate((9, 2, 5)):
        world.kraken.now = T0 + timedelta(hours=hours, seconds=seconds)
        world.run()
    made = [row[0] for row in world.book.execute("select made_at from forecast order by made_at")]
    assert made == [f"2027-01-01T0{hour}:00:00Z" for hour in range(3)]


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


def test_the_agent_gets_only_the_time_that_is_left(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(run, "RUN_BUDGET_S", 0.5)
    world.script(f'echo "$@" > {world.path}/seen; sleep 60')
    assert "longer than 0." in (world.run().reason or "")
    assert "at 2027-01-01T00:00:00Z you are stopped" in (world.path / "seen").read_text()


def test_an_interrupted_run_is_found_unless_it_is_still_active(world: World) -> None:
    assert not close_interrupted(world.settings, T0)
    start_run(world.book, T0, "proven")
    with (world.path / "run.lock").open("w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        assert not close_interrupted(world.settings, T0)
    assert close_interrupted(world.settings, T0)
    assert (world.last()["status"], world.last()["reason"]) == ("failed", "interrupted")
    assert not close_interrupted(world.settings, T0)


def test_failures_in_a_row_ignore_limits_and_skipped_runs(book: sqlite3.Connection) -> None:
    finish_run(book, 1, T0, "failed")
    for status in ("done", "failed", "limit", "skipped", "failed"):
        finish_run(book, start_run(book, T0, "proven"), T0, status)  # type: ignore[arg-type]
    assert failures_in_a_row(book) == 2


def test_the_server_process_belongs_to_the_run_of_its_environment(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    served = []
    monkeypatch.setenv("GAMBLER_RUN", "1")
    monkeypatch.setenv("GAMBLER_DEADLINE", "2027-01-01T00:20:00Z")
    monkeypatch.setenv("GAMBLER_DATA_DIR", str(world.path))
    monkeypatch.setattr(Settings, "kraken", lambda self: world.kraken)
    monkeypatch.setattr(MCPServer, "run", lambda self, transport: served.append(transport))
    server.main()
    assert served == ["stdio"]


def test_a_system_that_never_worked_has_only_failures(book: sqlite3.Connection) -> None:
    finish_run(book, 1, T0, "failed")
    assert failures_in_a_row(book) == 1
