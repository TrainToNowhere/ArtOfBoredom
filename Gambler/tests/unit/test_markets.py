from decimal import Decimal
from pathlib import Path

from gambler.kraken import Pair, Ticker
from gambler.markets import FEE, SLIPPAGE, allowed, load_excluded, order_limits
from tests.helpers import FakeRunner, fake_kraken, recorded

COSTS = (1 + SLIPPAGE) * (1 + FEE)  # they are deducted from the order, and the rest must reach the minimum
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
    assert order_limits(pair("0.00006"), ticker("50000", 1_000_000), Decimal(0)) == (Decimal(10), Decimal(10_000))
    assert order_limits(pair("5000000"), ticker("0.000004", 1_000_000), Decimal(0))[0] == 20 * COSTS
    assert order_limits(pair("0.1", cost_min="15"), ticker("1", 1_000_000), Decimal(0))[0] == Decimal(15)


def test_a_thin_market_allows_no_order_at_all() -> None:
    smallest, largest = order_limits(pair("1"), ticker("1", 500), Decimal(0))
    assert largest == Decimal(5) < smallest


def test_what_was_traded_already_counts_for_the_largest_order() -> None:
    for traded, largest in ((0, 100), (30, 70), (100, 0), (200, 0)):
        assert order_limits(pair("1"), ticker("1", 10_000), Decimal(traded))[1] == largest
