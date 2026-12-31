from decimal import Decimal
from pathlib import Path

import pytest

from gambler.kraken import Pair
from gambler.markets import allowed, fees, load_excluded, margin_rate, order_limits
from tests.helpers import FakeRunner, fake_kraken, recorded, ticker

CONFIG = Path(__file__).parents[2] / "config" / "markets.json"


def pair(order_min: str, cost_min: str = "0.5") -> Pair:
    return Pair("X/USD", "X", Decimal(order_min), Decimal(cost_min), True, 1, 0)


def test_coins_are_allowed_but_no_currencies_stablecoins_or_closed_markets(tmp_path: Path) -> None:
    pairs = fake_kraken(tmp_path, FakeRunner(recorded("pairs"))).pairs()
    assert set(allowed(pairs, load_excluded(CONFIG))) == {"BTC/USD", "ETH/USD", "PEPE/USD", "DOGE/USD"}
    assert not all(pair.online for pair in pairs.values())


@pytest.mark.parametrize(
    ("volume", "expected"),
    [(0, (0.004, 0.008)), (2499.99, (0.004, 0.008)), (2500, (0.003, 0.006)), (60_000, (0.0015, 0.003)),
     (9e9, (0.0006, 0.0018))],
)  # fmt: skip
def test_whoever_trades_more_pays_less(volume: float, expected: tuple[float, float]) -> None:
    assert fees(volume) == expected


def test_borrowing_bitcoin_is_cheaper() -> None:
    assert (margin_rate("BTC/USD"), margin_rate("DOGE/USD")) == (0.0002, 0.0004)


def test_the_smallest_position_is_ten_dollars_or_the_minimum_of_the_market() -> None:
    assert order_limits(pair("0.00006"), ticker(50000), 0) == (10, 10_000)
    assert order_limits(pair("5000000"), ticker(0.000004), 0)[0] == 20
    assert order_limits(pair("0.1", cost_min="15"), ticker(1), 0)[0] == 15


def test_a_thin_market_allows_no_position_at_all() -> None:
    smallest, largest = order_limits(pair("1"), ticker(1, volume=500), 0)
    assert largest == 5 < smallest


def test_what_was_opened_already_counts_for_the_largest_position() -> None:
    for traded, largest in ((0, 100), (30, 70), (100, 0), (200, 0)):
        assert order_limits(pair("1"), ticker(1, volume=10_000), traded)[1] == largest
