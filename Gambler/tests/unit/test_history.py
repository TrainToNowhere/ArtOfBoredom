from datetime import timedelta

import pytest

from gambler.history import History
from tests.conftest import T0
from tests.helpers import FakeKraken


def test_the_same_candles_are_asked_for_once() -> None:
    kraken = FakeKraken(T0)
    history = History(kraken)
    assert history.candles("BTC/USD", 60) is history.candles("BTC/USD", 60)
    assert kraken.asked == [("BTC/USD", 60)]


@pytest.mark.parametrize(
    ("hours_ago", "minutes", "first"),
    [(1, 1, T0 - timedelta(hours=1)), (24, 15, T0 - timedelta(hours=24)), (24 * 40, 60, T0 - timedelta(hours=720))],
)
def test_the_finest_candles_that_reach_back_are_used(hours_ago: int, minutes: int, first: object) -> None:
    candles, length = History(FakeKraken(T0)).since("BTC/USD", T0 - timedelta(hours=hours_ago), T0)
    assert length == timedelta(minutes=minutes)
    assert candles[0].start == first
    assert candles[-1].start + length == T0


def test_a_candle_that_began_before_the_position_does_not_count() -> None:
    start = T0 - timedelta(hours=1, seconds=-30)
    candles, _ = History(FakeKraken(T0)).since("BTC/USD", start, T0)
    assert candles[0].start == T0 - timedelta(minutes=59)
