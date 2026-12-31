import json
import subprocess
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from gambler.kraken import Kraken, KrakenError
from tests.helpers import FakeRunner, error, fake_kraken, recorded

CALLS: list[tuple[Callable[[Kraken], Any], str, list[str]]] = [
    (lambda k: k.pairs(), "pairs", ["pairs"]),
    (lambda k: k.tickers(["BTC/USD", "PEPE/USD"]), "ticker", ["ticker", "BTC/USD", "PEPE/USD"]),
    (lambda k: k.candles("BTC/USD", 60), "ohlc", ["ohlc", "BTC/USD", "--interval", "60"]),
    (
        lambda k: k.create_workspace("agent", Decimal(10000), Decimal("0.004"), Decimal("0.0005")),
        "workspace",
        ["workspace", "create", "agent", "--capital", "10000", "--mode", "paper"]
        + ["--fee-rate", "0.004", "--slippage-rate", "0.0005"],
    ),
    (
        lambda k: k.paper("agent", "buy", "BTC/USD", Decimal("0.01")),
        "buy",
        ["--workspace", "agent", "paper", "buy", "BTC/USD", "0.01"],
    ),
    (
        lambda k: k.paper("agent", "sell", "DOGE/USD", Decimal("400.5")),
        "sell",
        ["--workspace", "agent", "paper", "sell", "DOGE/USD", "400.5"],
    ),
    (lambda k: k.balance("agent"), "balance", ["--workspace", "agent", "paper", "balance"]),
    (lambda k: k.fills("agent"), "history", ["--workspace", "agent", "paper", "history"]),
]


@pytest.mark.parametrize(("call", "fixture", "expected"), CALLS)
def test_every_method_runs_exactly_one_known_command(
    tmp_path: Path, call: Callable[[Kraken], Any], fixture: str, expected: list[str]
) -> None:
    runner = FakeRunner(recorded(fixture))
    call(fake_kraken(tmp_path, runner))
    assert runner.calls == [[*expected, "-o", "json"]]


def test_the_table_above_covers_every_public_method() -> None:
    public = {name for name in vars(Kraken) if not name.startswith("_")}
    assert public == {"pairs", "tickers", "candles", "activity", "create_workspace", "paper", "balance", "fills"}


def test_the_process_sees_nothing_of_the_users_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KRAKEN_API_KEY", "k")
    runner = FakeRunner(recorded("balance"))
    fake_kraken(tmp_path, runner).balance("agent")
    assert runner.options[0]["env"] == {
        "HOME": str(tmp_path / "home"),
        "PATH": "/usr/bin:/bin",
        "KRAKEN_NO_UPDATE_CHECK": "1",
    }
    assert (tmp_path / "home").stat().st_mode & 0o777 == 0o700


def test_another_binary_is_refused(tmp_path: Path) -> None:
    (tmp_path / "kraken").write_bytes(b"something else")
    with pytest.raises(KrakenError, match="make setup"):
        Kraken(tmp_path / "kraken", tmp_path / "home")


def test_a_missing_binary_is_refused(tmp_path: Path) -> None:
    with pytest.raises(KrakenError, match="make setup"):
        Kraken(tmp_path / "kraken", tmp_path / "home")


@pytest.mark.parametrize("name", ["--help", "BTC", "btc/usd", "BTC/USD --x", ""])
def test_a_name_that_is_no_usd_market_never_reaches_the_command_line(tmp_path: Path, name: str) -> None:
    runner = FakeRunner()
    kraken = fake_kraken(tmp_path, runner)
    for call in (
        lambda: kraken.tickers([name]),
        lambda: kraken.candles(name, 1),
        lambda: kraken.activity(name),
        lambda: kraken.paper("agent", "buy", name, Decimal(1)),
    ):
        with pytest.raises(KrakenError, match="not a market"):
            call()
    assert runner.calls == []


def test_pairs_keeps_usd_markets_only(tmp_path: Path) -> None:
    pairs = fake_kraken(tmp_path, FakeRunner(recorded("pairs"))).pairs()
    assert "BTC/EUR" not in pairs
    assert pairs["PEPE/USD"].base == "PEPE"
    assert pairs["PEPE/USD"].order_min == Decimal(1100000)
    assert pairs["PEPE/USD"].cost_min == Decimal("0.5")
    assert pairs["PEPE/USD"].lot_decimals == 5
    assert pairs["PEPE/USD"].online


def test_a_ticker_has_price_volume_in_usd_and_change(tmp_path: Path) -> None:
    raw = json.loads(recorded("ticker"), parse_float=Decimal)["BTC/USD"]
    ticker = fake_kraken(tmp_path, FakeRunner(recorded("ticker"))).tickers(["BTC/USD"])["BTC/USD"]
    assert (ticker.ask, ticker.bid, ticker.last) == (raw["ask_price"], raw["bid_price"], raw["last_price"])
    assert ticker.volume_usd == raw["volume_24h"] * raw["vwap_24h"]
    assert ticker.change_pct == (raw["last_price"] / raw["open"] - 1) * 100


def test_a_market_that_never_opened_has_no_change(tmp_path: Path) -> None:
    raw = json.loads(recorded("ticker"))
    raw["BTC/USD"]["open"] = 0
    ticker = fake_kraken(tmp_path, FakeRunner(json.dumps(raw))).tickers(["BTC/USD"])["BTC/USD"]
    assert ticker.change_pct == 0


def test_tickers_are_asked_for_in_groups_of_100(tmp_path: Path) -> None:
    runner = FakeRunner("{}", "{}", "{}")
    fake_kraken(tmp_path, runner).tickers([f"A{i}/USD" for i in range(201)])
    assert [len(call) - 3 for call in runner.calls] == [100, 100, 1]


def test_candles_have_a_start_and_prices(tmp_path: Path) -> None:
    candles = fake_kraken(tmp_path, FakeRunner(recorded("ohlc"))).candles("BTC/USD", 60)
    assert candles[0].start == datetime.fromtimestamp(1798707600, UTC)
    assert candles[0].close == Decimal("50827.9")


def test_activity_shows_trades_and_the_order_book(tmp_path: Path) -> None:
    runner = FakeRunner(recorded("trades"), recorded("orderbook"))
    activity = fake_kraken(tmp_path, runner).activity("BTC/USD")
    assert runner.calls == [["trades", "BTC/USD", "-o", "json"], ["orderbook", "BTC/USD", "-o", "json"]]
    assert activity.trades[0].side == "buy"
    assert activity.trades[0].price == Decimal("50693.4")
    assert activity.trades[0].at == datetime.fromtimestamp(1798727369.132178, UTC)
    assert activity.asks[0] == (Decimal("50698.9"), Decimal("0.004"))
    assert activity.bids[0] == (Decimal("50698.8"), Decimal("0.001"))


def test_a_paper_order_returns_its_fill(tmp_path: Path) -> None:
    fill = fake_kraken(tmp_path, FakeRunner(recorded("buy"))).paper("agent", "buy", "BTC/USD", Decimal("0.01"))
    assert (fill.id, fill.side, fill.pair) == ("PAPER-00002", "buy", "BTCUSD")
    assert (fill.volume, fill.price, fill.fee) == (Decimal("0.01"), Decimal("50724.24945"), Decimal("2.028969978"))


def test_an_answer_that_is_not_marked_as_paper_is_an_alarm(tmp_path: Path) -> None:
    answer = json.dumps({**json.loads(recorded("buy")), "mode": "live"})
    with pytest.raises(KrakenError, match="paper") as caught:
        fake_kraken(tmp_path, FakeRunner(answer)).paper("agent", "buy", "BTC/USD", Decimal("0.01"))
    assert caught.value.sent


def test_volumes_are_written_without_exponent(tmp_path: Path) -> None:
    runner = FakeRunner(recorded("buy"))
    fake_kraken(tmp_path, runner).paper("agent", "buy", "BTC/USD", Decimal("0.0000001"))
    assert "0.0000001" in runner.calls[0]


def test_balances_and_fills(tmp_path: Path) -> None:
    kraken = fake_kraken(tmp_path, FakeRunner(recorded("balance"), recorded("history")))
    assert kraken.balance("agent")["DOGE"] == Decimal("599.5")
    fills = kraken.fills("agent")
    assert [fill.id for fill in fills] == ["PAPER-00002", "PAPER-00004", "PAPER-00006"]


def test_an_error_answer_was_not_carried_out(tmp_path: Path) -> None:
    kraken = fake_kraken(tmp_path, FakeRunner((1, recorded("insufficient"))))
    with pytest.raises(KrakenError, match="Insufficient BTC balance") as caught:
        kraken.paper("agent", "sell", "BTC/USD", Decimal(5))
    assert not caught.value.sent


@pytest.mark.parametrize(
    "answer",
    [subprocess.TimeoutExpired("kraken", 30), (0, "no json"), (1, ""), (1, "[]"), (0, "[]"), (2, "{}")],
)
def test_without_a_clear_answer_an_order_may_have_been_placed(tmp_path: Path, answer: Any) -> None:
    kraken = fake_kraken(tmp_path, FakeRunner(answer, answer))
    with pytest.raises(KrakenError) as caught:
        kraken.paper("agent", "buy", "BTC/USD", Decimal(1))
    assert caught.value.sent
    with pytest.raises(KrakenError) as caught:
        kraken.balance("agent")
    assert not caught.value.sent


def test_an_unknown_market_is_recognisable(tmp_path: Path) -> None:
    kraken = fake_kraken(tmp_path, FakeRunner(error("EQuery:Unknown asset pair"), error("busy")))
    with pytest.raises(KrakenError) as caught:
        kraken.candles("BTC/USD", 1)
    assert caught.value.unknown_market
    with pytest.raises(KrakenError) as caught:
        kraken.candles("BTC/USD", 1)
    assert not caught.value.unknown_market
