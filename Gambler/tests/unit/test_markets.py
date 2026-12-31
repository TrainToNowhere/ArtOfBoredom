from decimal import Decimal
from pathlib import Path

from gambler.kraken import Pair, Ticker
from gambler.markets import allowed, load_excluded, order_limits
from tests.helpers import FakeRunner, fake_kraken, recorded

CONFIG = Path(__file__).parents[2] / "config" / "markets.json"


def ticker(ask: str, volume_usd: int) -> Ticker:
    return Ticker(Decimal(ask), Decimal(ask), Decimal(ask), Decimal(volume_usd), Decimal(0))


def pair(order_min: str, cost_min: str = "0.5") -> Pair:
    return Pair("X/USD", "X", Decimal(order_min), Decimal(cost_min), 8, True)


def test_coins_are_allowed_but_no_currencies_stablecoins_or_closed_markets(tmp_path: Path) -> None:
    pairs = fake_kraken(tmp_path, FakeRunner(recorded("pairs"))).pairs()
    assert set(allowed(pairs, load_excluded(CONFIG))) == {"BTC/USD", "ETH/USD", "PEPE/USD", "DOGE/USD"}
    assert not all(pair.online for pair in pairs.values())


def test_the_smallest_order_is_ten_dollars_or_the_minimum_of_the_market() -> None:
    assert order_limits(pair("0.00006"), ticker("50000", 1_000_000)) == (Decimal(10), Decimal(10_000))
    assert order_limits(pair("5000000"), ticker("0.000004", 1_000_000))[0] == Decimal(20)
    assert order_limits(pair("0.1", cost_min="15"), ticker("1", 1_000_000))[0] == Decimal(15)


def test_a_thin_market_allows_no_order_at_all() -> None:
    smallest, largest = order_limits(pair("1"), ticker("1", 500))
    assert largest == Decimal(5) < smallest
