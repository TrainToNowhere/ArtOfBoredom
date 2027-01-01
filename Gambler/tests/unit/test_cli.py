import sqlite3
from datetime import timedelta
from pathlib import Path
from typing import Any, cast

import pytest

from gambler import cli
from gambler.book import finish_run, start_run
from gambler.cli import World, run_command
from gambler.forecasts import settle_due
from gambler.history import History
from gambler.kraken import Kraken, KrakenError
from gambler.memory import LessonUnreadable
from gambler.modes import Mode
from gambler.positions import open_account
from gambler.run import RunResult
from gambler.settings import load_settings
from gambler.timer import Timer, TimerError
from tests.conftest import T0
from tests.helpers import PRICES, FakeKraken, forecast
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
        self.models: list[tuple[str | None, str]] = []
        monkeypatch.setattr(cli, "run_once", self.run_once)

    def run_once(self, *args: Any, model: str | None, mode: Mode, **more: Any) -> RunResult:
        self.models.append((model, mode.name))
        return self.result

    def __call__(self, *argv: str) -> int:
        return run_command(argv, self.world)


@pytest.fixture
def system(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Setup:
    return Setup(tmp_path, monkeypatch)


def test_starting_twice_changes_nothing(system: Setup, capsys: pytest.CaptureFixture[str]) -> None:
    assert system("start", "--model", "sonnet", "--mode", "explorative,proven") == 0
    assert "started with mode explorative,proven; next run: soon" in capsys.readouterr().out
    assert system("start") == 0
    assert system.timer.starts == 1
    assert system.timer.command is not None
    assert system.timer.command[-8:] == [
        "-m", "gambler.cli", "run", "--timed", "--mode", "explorative,proven", "--model", "sonnet",
    ]  # fmt: skip
    assert set(system.timer.env) == {"PATH", "GAMBLER_DATA_DIR"}
    assert "already running; to change the mode or the model, run `make trade-stop` first" in capsys.readouterr().out


def test_exploring_with_the_default_model_is_the_default(system: Setup) -> None:
    system("start")
    assert system.timer.command is not None
    assert system.timer.command[-2:] == ["--mode", "explorative"]
    assert "--model" not in system.timer.command


def test_an_unknown_mode_starts_nothing(system: Setup, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        system("start", "--mode", "brave")
    assert "choose from explorative, balanced, defensive, proven" in capsys.readouterr().err
    assert system.timer.starts == 0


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


def test_a_stopped_system_can_start_again(system: Setup, capsys: pytest.CaptureFixture[str]) -> None:
    system("start")
    assert system("stop") == 0
    assert "stopped; an active run finishes" in capsys.readouterr().out
    assert system("start") == 0
    assert system.timer.starts == 2


def test_stopping_a_stopped_system(system: Setup, capsys: pytest.CaptureFixture[str]) -> None:
    assert system("stop") == 0
    assert "not running" in capsys.readouterr().out


def test_a_single_run_needs_no_start(system: Setup, capsys: pytest.CaptureFixture[str]) -> None:
    assert system("run", "--model", "haiku", "--mode", "defensive") == 0
    assert system.models == [("haiku", "defensive")]
    assert "done (1,500 tokens): fine" in capsys.readouterr().out


def test_five_failures_in_a_row_stop_the_system_and_a_new_start_gives_five_more(
    system: Setup, book: sqlite3.Connection, capsys: pytest.CaptureFixture[str]
) -> None:
    finish_run(book, 1, T0, "failed")
    system.result = RunResult("failed", "broken")
    for expected_active in (True, True, True, False, True, True, True, True, False):
        if not system.timer.active():
            system("start")
        finish_run(book, start_run(book, T0, "proven"), T0, "failed")
        assert system("run", "--timed") == 1
        assert system.timer.active() is expected_active
    assert "10 runs failed in a row" in capsys.readouterr().out
    system("status")
    assert "the last 10 runs failed" in capsys.readouterr().out


def test_a_run_by_hand_that_is_the_fifth_failure_stops_the_system_too(system: Setup, book: sqlite3.Connection) -> None:
    finish_run(book, 1, T0, "failed")
    for _ in range(4):
        finish_run(book, start_run(book, T0, "proven"), T0, "failed")
    system("start")
    system.result = RunResult("failed", "broken")
    assert system("run") == 1
    assert not system.timer.active()


def test_a_run_by_hand_finds_that_the_fifth_failure_was_a_killed_run(system: Setup, book: sqlite3.Connection) -> None:
    finish_run(book, 1, T0, "failed")
    for _ in range(3):
        finish_run(book, start_run(book, T0, "proven"), T0, "failed")
    start_run(book, T0, "proven")
    system("start")
    assert system("run") == 1
    assert not system.timer.active()


def test_a_run_that_was_interrupted_days_ago_shows_how_long_it_was_open(
    system: Setup, book: sqlite3.Connection, capsys: pytest.CaptureFixture[str]
) -> None:
    finish_run(book, 1, T0 + timedelta(days=3, seconds=4), "failed")
    system("status")
    assert "failed, 259204 s" in capsys.readouterr().out


def test_runs_that_were_killed_stop_the_system_too(system: Setup, book: sqlite3.Connection) -> None:
    finish_run(book, 1, T0, "failed")
    system("start")
    for active in (True, True, True, False):  # each run finds the one before it killed
        start_run(book, T0, "proven")
        system.models.clear()
        system("run", "--timed")
        assert (system.timer.active(), len(system.models)) == (active, active)
    system("start")
    system("run", "--timed")
    assert system.timer.active()


def test_a_book_of_another_version_starts_nothing(
    system: Setup, book: sqlite3.Connection, capsys: pytest.CaptureFixture[str]
) -> None:
    system("start")
    book.execute("pragma user_version = 1")
    assert system("run", "--timed") == 1
    assert not system.timer.active()
    for command in ("start", "status", "result"):
        capsys.readouterr()
        assert system(command) == 1
        assert "move it away" in capsys.readouterr().err
    assert system.timer.starts == 1


def test_status(
    system: Setup, book: sqlite3.Connection, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli, "unmarked_cases", lambda path, sessions: [f"case of {sessions}"])
    forecast_id = forecast(book, T0, move_pct=-1, hours=1, price=60000)
    later = T0 + timedelta(hours=2)
    system.kraken.now = later
    settle_due(book, History(system.kraken), 1, later)
    finish_run(book, 1, T0 + timedelta(seconds=90), "done", "I waited.\n" + "x" * 300, session_id="s", tokens=1500)
    start_run(book, later, "proven")
    system("start")
    capsys.readouterr()
    assert system("status") == 0
    out = capsys.readouterr().out
    assert "running; next run: soon" in out
    assert "explorative  done, 90 s, 1,500 tokens: I waited. xxx" in out and "x…" in out
    assert "proven  running, …" in out
    assert "experiments: 1; forecasts: 1, of these settled: 1; positions and orders: 0" in out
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


def test_the_ideas_of_the_agent(system: Setup, book: sqlite3.Connection, capsys: pytest.CaptureFixture[str]) -> None:
    forecast(book, T0, reasoning="It fell too far.")
    assert system("ideas") == 0
    assert "because   It fell too far." in capsys.readouterr().out
    assert system("ideas", "--count", "0") == 0
    assert capsys.readouterr().out.startswith("0 of 1 experiments")


def test_the_ideas_are_read_at_one_moment_although_a_run_may_be_active(
    system: Setup, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[bool] = []
    monkeypatch.setattr(cli, "ideas_report", lambda conn, *_: seen.append(conn.in_transaction))
    system("ideas")
    assert seen == [True]


@pytest.mark.parametrize(
    ("up", "shown"), [(True, "1 (0 confirmed, 0 refuted"), (False, "1 (the memory does not answer")]
)
def test_the_result_asks_the_memory_what_became_of_the_rules(
    system: Setup, book: sqlite3.Connection, capsys: pytest.CaptureFixture[str], up: bool, shown: str
) -> None:
    forecast(book, T0, hours=1)
    system.kraken.now = T0 + timedelta(hours=1)
    settle_due(book, History(system.kraken), 1, system.kraken.now)
    open_account(book, "explorative", PRICES, T0)
    book.execute("insert into value values (1, 'explorative', 10000, 10000, 0, 0, 0)")
    system.memory.up = up
    assert system("result") == 0
    assert f"Rules tested with new forecasts: {shown}" in capsys.readouterr().out


def test_a_lesson_that_cannot_be_read_does_not_hide_the_result_of_the_others(
    system: Setup, book: sqlite3.Connection, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def standing(lesson_id: str) -> str:
        if lesson_id == "lesson_broken":
            raise LessonUnreadable("x")
        return "refuted"

    monkeypatch.setattr(cli, "standing_in", lambda memory: standing)
    forecast(book, T0, hours=1, lessons=["lesson_broken", "lesson_good"])
    system.kraken.now = T0 + timedelta(hours=1)
    settle_due(book, History(system.kraken), 1, system.kraken.now)
    open_account(book, "explorative", PRICES, T0)
    book.execute("insert into value values (1, 'explorative', 10000, 10000, 0, 0, 0)")
    assert system("result") == 0
    assert "Rules tested with new forecasts: 2 (0 confirmed, 1 refuted)" in capsys.readouterr().out
