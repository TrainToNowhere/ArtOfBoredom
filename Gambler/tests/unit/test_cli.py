import sqlite3
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

import pytest

from gambler import cli
from gambler.book import finish_run, start_run
from gambler.cli import World, run_command
from gambler.forecasts import make_forecast, settle_due
from gambler.kraken import Kraken, KrakenError
from gambler.run import RunResult
from gambler.settings import load_settings
from gambler.timer import Timer, TimerError
from tests.conftest import T0
from tests.helpers import FakeKraken
from tests.unit.test_run import FakeMemory


class FakeTimer(Timer):
    def __init__(self) -> None:
        self.command: list[str] | None = None
        self.env: dict[str, str] = {}
        self.starts = 0
        self.running = False

    def active(self) -> bool:
        return self.command is not None

    def run_active(self) -> bool:
        return self.running

    def next_run(self) -> str:
        return "soon"

    def start(self, command: Any, env: Any) -> None:
        self.command, self.env, self.starts = list(command), dict(env), self.starts + 1

    def stop(self) -> None:
        self.command = None


class Setup:
    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.kraken, self.memory, self.timer = FakeKraken(T0), FakeMemory(), FakeTimer()
        env = {"HOME": "/h", "PATH": "/bin", "GAMBLER_DATA_DIR": str(tmp_path), "CLAUDE_CODE_X": "1"}
        self.world = World(
            load_settings(env), env, self.memory, self.timer, lambda: cast(Kraken, self.kraken), lambda: T0
        )
        self.result = RunResult("done", "fine", "s", 1500, 0.1)
        self.models: list[str | None] = []
        monkeypatch.setattr(cli, "run_once", self.run_once)

    def run_once(self, *args: Any, model: str | None, **more: Any) -> RunResult:
        self.models.append(model)
        return self.result

    def __call__(self, *argv: str) -> int:
        return run_command(argv, self.world)


@pytest.fixture
def system(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Setup:
    return Setup(tmp_path, monkeypatch)


def test_starting_twice_changes_nothing(system: Setup, capsys: pytest.CaptureFixture[str]) -> None:
    assert system("start", "--model", "sonnet") == 0
    portfolios = {name: dict(held) for name, held in system.kraken.balances.items()}
    assert set(portfolios) == {"agent", "hold"}
    assert system("start") == 0
    assert system.timer.starts == 1
    assert system.kraken.balances == portfolios
    assert system.timer.command is not None
    assert system.timer.command[-6:] == ["-m", "gambler.cli", "run", "--timed", "--model", "sonnet"]
    assert set(system.timer.env) == {"PATH", "GAMBLER_DATA_DIR"}
    assert "already running" in capsys.readouterr().out


def test_a_new_start_continues_with_the_same_portfolios(system: Setup, capsys: pytest.CaptureFixture[str]) -> None:
    system("start")
    assert system("stop") == 0
    capsys.readouterr()
    assert system("start") == 0
    assert "portfolios created" not in capsys.readouterr().out
    assert system.timer.command is not None and "--model" not in system.timer.command


def test_without_the_memory_nothing_starts(system: Setup, capsys: pytest.CaptureFixture[str]) -> None:
    system.memory.up = False
    assert system("start") == 1
    assert "make daemon-start" in capsys.readouterr().err
    assert system.timer.starts == 0


def test_a_start_waits_for_a_run_that_outlived_the_stop(system: Setup, capsys: pytest.CaptureFixture[str]) -> None:
    system.timer.running = True
    assert system("start") == 1
    assert "a run is still active" in capsys.readouterr().err
    assert system.timer.starts == 0


def test_stopping_a_stopped_system(system: Setup, capsys: pytest.CaptureFixture[str]) -> None:
    assert system("stop") == 0
    assert "not running" in capsys.readouterr().out


def test_a_single_run_needs_no_start(system: Setup, capsys: pytest.CaptureFixture[str]) -> None:
    assert system("run", "--model", "haiku") == 0
    assert set(system.kraken.balances) == {"agent", "hold"}
    assert system.models == ["haiku"]
    assert "done (1,500 tokens): fine" in capsys.readouterr().out


def test_five_failures_in_a_row_stop_the_system_and_a_new_start_gives_five_more(
    system: Setup, book: sqlite3.Connection, capsys: pytest.CaptureFixture[str]
) -> None:
    finish_run(book, 1, T0, "failed")
    system.result = RunResult("failed", "broken")
    for expected_active in (True, True, True, False, True, True, True, True, False):
        if not system.timer.active():
            system("start")
        finish_run(book, start_run(book, T0), T0, "failed")
        assert system("run", "--timed") == 1
        assert system.timer.active() is expected_active
    assert "10 runs failed in a row" in capsys.readouterr().out
    system("status")
    assert "the last 10 runs failed" in capsys.readouterr().out


def test_status(
    system: Setup, book: sqlite3.Connection, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli, "unmarked_cases", lambda path, sessions: [f"case of {sessions}"])
    forecast_id = make_forecast(
        book, 1, "BTC/USD", Decimal(-1), 1, 0.5, "r", ["lesson_a"], price=Decimal(60000), base_rate=0.5, now=T0
    )
    later = T0 + timedelta(hours=2)
    system.kraken.now = later
    settle_due(book, system.kraken, 1, later)
    finish_run(book, 1, T0 + timedelta(seconds=90), "done", "I waited.\n" + "x" * 300, session_id="s", tokens=1500)
    start_run(book, later)
    system("start")
    capsys.readouterr()
    assert system("status") == 0
    out = capsys.readouterr().out
    assert "running; next run: soon" in out
    assert "done, 90 s, 1,500 tokens: I waited. xxx" in out and "x…" in out
    assert "running, …" in out
    assert "forecasts: 1, of these settled: 1; trades: 0" in out
    assert f"lesson_a  2027-01-01T00:00:00Z  supports  {forecast_id}" in out
    assert "without the category 'gambler', which SillyQuestions counts for H1: case of ['s']" in out
    system.memory.up = False
    system.timer.command = None
    assert system("status") == 0
    out = capsys.readouterr().out
    assert out.startswith("not running") and "evidence: the memory daemon does not answer" in out


@pytest.mark.parametrize("problem", [KrakenError("no binary"), TimerError("no bus")])
def test_problems_are_named(
    system: Setup, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], problem: Exception
) -> None:
    def broken() -> bool:
        raise problem

    monkeypatch.setattr(system.timer, "active", broken)
    assert system("start") == 1
    assert str(problem) in capsys.readouterr().err


def test_main_uses_the_real_places(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("GAMBLER_DATA_DIR", str(tmp_path))
    seen: list[World] = []

    def record(argv: Any, world: World) -> int:
        seen.append(world)
        return 0

    monkeypatch.setattr(cli, "run_command", record)
    assert cli.main(["status"]) == 0
    assert seen[0].settings.data_dir == tmp_path


def test_the_result_of_a_new_book(system: Setup, capsys: pytest.CaptureFixture[str]) -> None:
    assert system("result") == 0
    assert capsys.readouterr().out == "no run yet\n"
