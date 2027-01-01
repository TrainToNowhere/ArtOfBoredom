import sqlite3
from datetime import timedelta

from gambler.experiments import conclude, start_experiment
from gambler.forecasts import settle_due
from gambler.history import History
from gambler.ideas import WIDTH, ideas_report
from gambler.kraken import KrakenError
from gambler.patterns import Finding, Pattern, Term, store, watch
from gambler.positions import close_position
from tests.conftest import T0
from tests.helpers import FakeKraken, forecast, ticker
from tests.unit.test_briefing import place, prepare


def part(whole: str, experiment_id: str) -> list[str]:
    return next(part for part in whole.split("\n\n") if part.startswith(experiment_id)).splitlines()


def test_an_experiment_tells_its_story(book: sqlite3.Connection) -> None:
    prepare(book, 1)
    made = forecast(book, T0, hours=2, move_pct=2, probability=0.4, base_rate=0.3, reasoning="It fell too far.")
    place(book, made, usd=400.0, stop_pct=5.0, reasoning="with a stop")
    place(book, made, usd=300.0, leverage=2, entry="limit", entry_level=40000.0, reasoning="cheaper")
    whole = ideas_report(book, T0, 10)
    assert whole.startswith("1 of 1 experiments, the newest first\n\n")
    assert part(whole, "exp_1") == [
        "exp_1  [trend]  2027-01-01 00:00 UTC  running, open forecasts: 1",
        "  question    What if?",
        "  expects     It rises.",
        "  forecast    BTC/USD (calm) rises at least 2 % in 2 h",
        "    chance    40%, usual are 30%; open until 2027-01-01 02:00 UTC",
        "    because   It fell too far.",
        "  trade       long BTC/USD, 400.00 USD, no leverage, stop 5 %; open, now -3.37 USD",
        "    because   with a stop",
        "  trade       long BTC/USD, 300.00 USD, leverage x2, no stop; limit order waits for 40000",
        "    because   cheaper",
    ]
    assert "COVERED SO FAR" in whole


def test_the_result_and_what_was_learned_are_shown(book: sqlite3.Connection) -> None:
    prepare(book, 1)
    kraken = FakeKraken(T0)
    kraken.broken["ETH/USD"] = KrakenError("Unknown asset pair")
    made = forecast(book, T0, hours=1, move_pct=-1, base_rate=0.3, price=60000)
    forecast(book, T0, hours=1, move_pct=1, base_rate=0.5, price=60000)
    forecast(book, T0, hours=1, market="ETH/USD", versus="BTC/USD")
    place(book, made)
    close_position(book, 1, History(kraken), "explorative", 1, ticker(50000), T0)
    kraken.now = T0 + timedelta(hours=1)
    settle_due(book, History(kraken), 1, kraken.now)
    lines = part(ideas_report(book, kraken.now, 10), "exp_1")
    assert lines[0].endswith("settled, the agent has to draw its conclusion")
    ends = [line.rsplit("; ", 1)[1] for line in lines if line.startswith("    chance")]
    assert sorted(ends) == ["came true", "void, no price known", "was wrong"]
    assert any("ETH/USD (medium) rises at least 2 % in 1 h compared with BTC/USD" in line for line in lines)
    pnl = book.execute("select pnl from position").fetchone()[0]
    assert f"no stop; ended (closed by the agent) with {pnl:+.2f} USD" in "\n".join(lines)
    assert lines[-1] == f"  result      1 of 2 came true, usual are 40%; 1 trades ended with {pnl:+.2f} USD"

    conclude(book, 1, "exp_1", "fails", "Only luck.", T0)
    lines = part(ideas_report(book, kraken.now, 10), "exp_1")
    assert lines[0].endswith("finished: fails") and lines[-1] == "  learned     Only luck."


def test_only_the_newest_are_shown_and_a_rule_does_not_flood_the_list(book: sqlite3.Connection) -> None:
    prepare(book, 1)
    rule = start_experiment(book, 1, "A rule?", "Yes.", "volume", None, T0 + timedelta(minutes=1))
    newest = start_experiment(book, 1, "New?", "Yes.", "unusual", None, T0 + timedelta(minutes=2))
    pattern = Pattern("BTC/USD", 60, (Term("change", 1, "at_least", 0),), 1.0, 1)
    watch(book, store(book, 1, pattern, Finding(9, 30, 0.6, 0.4, (0.1, 0.1), 1, T0), T0), rule, "lesson_a", "open", T0)
    for hours in range(1, 8):
        forecast(book, T0, hours=hours, experiment_id=rule, by_rule=1)
    whole = ideas_report(book, T0, 2)
    assert whole.startswith("2 of 3 experiments") and "exp_1 " not in whole  # an id drawn by chance can begin like this
    assert whole.index(newest) < whole.index(rule)
    assert part(whole, newest)[0].endswith("no forecast yet")
    lines = part(whole, rule)
    assert lines[0].endswith("became a rule: the script tests it whenever its condition is met")
    assert sum(line.startswith("  forecast") for line in lines) == 4
    assert lines[-1].strip() == "and 3 more forecasts without a trade"


def test_every_trade_is_shown_however_many_forecasts_follow(book: sqlite3.Connection) -> None:
    prepare(book, 1)
    place(book, forecast(book, T0, hours=9), usd=5000.0, reasoning="the first")
    for hours in range(1, 7):
        forecast(book, T0 + timedelta(minutes=hours), hours=hours)
    lines = part(ideas_report(book, T0, 1), "exp_1")
    assert "    because   the first" in lines
    assert sum(line.startswith("  forecast") for line in lines) == 5
    assert lines[-1].strip() == "and 2 more forecasts without a trade"


def test_an_order_that_never_became_a_position_is_no_trade_with_a_result(book: sqlite3.Connection) -> None:
    prepare(book, 1)
    place(book, forecast(book, T0), entry="limit", entry_level=40000.0)
    close_position(book, 1, History(FakeKraken(T0)), "explorative", 1, ticker(50000), T0)
    lines = part(ideas_report(book, T0, 1), "exp_1")
    assert any(line.endswith("no stop; cancelled (cancelled by the agent)") for line in lines)
    assert not any(line.startswith("  result") for line in lines)


def test_coins_keep_their_kind_while_the_system_is_stopped(book: sqlite3.Connection) -> None:
    prepare(book, 1)
    forecast(book, T0)
    assert "BTC/USD (calm)" in ideas_report(book, T0 + timedelta(days=30), 1)


def test_long_texts_are_wrapped_and_cannot_control_the_terminal(book: sqlite3.Connection) -> None:
    prepare(book, 1)
    forecast(book, T0, reasoning="\x1b[2J\x1b]0;title\x07 word\r\n" * 20)
    whole = ideas_report(book, T0, 1)
    assert all(char == "\n" or char.isprintable() for char in whole)
    assert max(map(len, part(whole, "exp_1"))) <= WIDTH
