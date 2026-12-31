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
    (lambda k: k.derivatives(), "futures", ["futures", "tickers"]),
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
    assert public == {"pairs", "tickers", "candles", "activity", "derivatives"}


def test_the_process_sees_nothing_of_the_users_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KRAKEN_API_KEY", "k")
    runner = FakeRunner(recorded("pairs"))
    fake_kraken(tmp_path, runner).pairs()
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
    assert pairs["PEPE/USD"].online
    assert (pairs["PEPE/USD"].max_long, pairs["PEPE/USD"].max_short) == (5, 5)
    assert (pairs["BTC/USD"].max_long, pairs["BTC/USD"].max_short) == (10, 10)


def test_a_market_without_margin_allows_only_own_money(tmp_path: Path) -> None:
    raw = json.loads(recorded("pairs"))
    raw["BTC/USD"].update(leverage_buy=[], leverage_sell=[])
    pair = fake_kraken(tmp_path, FakeRunner(json.dumps(raw))).pairs()["BTC/USD"]
    assert (pair.max_long, pair.max_short) == (1, 0)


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


def test_futures_show_what_others_bet_on(tmp_path: Path) -> None:
    raw = json.loads(recorded("futures"))
    raw["tickers"] += [{"tag": "perpetual", "pair": "NEW:USD", "markPrice": 1}, {"symbol": "index"}]
    found = fake_kraken(tmp_path, FakeRunner(json.dumps(raw))).derivatives()
    assert [d.base for d in found] == ["BTC", "ETH"]  # only perpetual ones with a price
    assert found[0].funding_pct_day == pytest.approx(0.0082, abs=1e-4)
    assert found[1].funding_pct_day == pytest.approx(-0.0104, abs=1e-4)
    assert found[0].premium_pct == pytest.approx(0.0070, abs=1e-4)
    assert found[0].open_interest_usd == pytest.approx(2396.3161 * 50194.477, rel=1e-6)


def test_an_error_answer_is_named(tmp_path: Path) -> None:
    with pytest.raises(KrakenError, match="busy"):
        fake_kraken(tmp_path, FakeRunner(error("busy"))).pairs()


@pytest.mark.parametrize(
    "answer",
    [subprocess.TimeoutExpired("kraken", 30), (0, "no json"), (1, ""), (1, "[]"), (0, "[]"), (2, "{}")],
)
def test_without_a_clear_answer_there_is_an_error(tmp_path: Path, answer: Any) -> None:
    with pytest.raises(KrakenError, match="no answer|no readable answer"):
        fake_kraken(tmp_path, FakeRunner(answer)).pairs()


def test_an_unknown_market_is_recognisable(tmp_path: Path) -> None:
    kraken = fake_kraken(tmp_path, FakeRunner(error("EQuery:Unknown asset pair"), error("busy")))
    with pytest.raises(KrakenError) as caught:
        kraken.candles("BTC/USD", 1)
    assert caught.value.unknown_market
    with pytest.raises(KrakenError) as caught:
        kraken.candles("BTC/USD", 1)
    assert not caught.value.unknown_market
