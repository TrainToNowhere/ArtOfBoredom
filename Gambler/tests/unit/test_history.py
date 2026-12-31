from datetime import timedelta

import pytest

from gambler.history import History
from gambler.kraken import KrakenError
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


def test_a_candle_that_ended_after_it_was_asked_for_is_not_finished() -> None:
    kraken = FakeKraken(T0 + timedelta(seconds=30))
    history = History(kraken)
    history.candles("BTC/USD", 1)
    later = T0 + timedelta(seconds=65)
    kraken.now = later
    candles, _ = history.since("BTC/USD", T0 - timedelta(minutes=5), later)
    assert candles[-1].start == T0 - timedelta(minutes=1)
    kraken.at = lambda market, end: 7
    assert history.price_at("BTC/USD", later, 4) == 50005


def test_a_failing_coin_does_not_stop_the_others() -> None:
    kraken = FakeKraken(T0)
    kraken.broken["BAD/USD"] = KrakenError("EGeneral:Internal error")
    history = History(kraken, patience_s=60, timer=lambda: 0)
    for _ in range(9):
        with pytest.raises(KrakenError, match="Internal error"):
            history.candles("BAD/USD", 60)
    assert history.candles("BTC/USD", 60)
    assert len(kraken.asked) == 2  # the failure is remembered for this run


def test_a_run_does_not_wait_for_an_exchange_that_hangs() -> None:
    times = iter(range(0, 9000, 30))
    kraken = FakeKraken(T0)
    history = History(kraken, patience_s=60, timer=lambda: next(times))
    history.candles("BTC/USD", 60)
    kraken.broken = {f"{name}/USD": KrakenError("no answer") for name in "ABCDE"}
    for name in "ABCDE":
        with pytest.raises(KrakenError, match="no answer" if name in "AB" else "takes too long"):
            history.candles(f"{name}/USD", 60)
    assert [name for name, _ in kraken.asked] == ["BTC/USD", "A/USD", "B/USD"]
    assert history.candles("BTC/USD", 60)


def test_without_a_limit_a_failure_is_asked_for_again() -> None:
    kraken = FakeKraken(T0)
    kraken.broken["BTC/USD"] = KrakenError("no answer")
    history = History(kraken)
    with pytest.raises(KrakenError):
        history.candles("BTC/USD", 60)
    kraken.broken.clear()
    assert history.candles("BTC/USD", 60)
