"""Against the real Kraken: public prices only (``make test-live``)."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from gambler.history import History
from gambler.kraken import Kraken
from gambler.patterns import Pattern, Term, examine, load_series

pytestmark = pytest.mark.live
BINARY = Path(__file__).parents[2] / ".tools" / "kraken"


def test_prices_and_what_others_bet_on(tmp_path: Path) -> None:
    kraken = Kraken(BINARY, tmp_path)
    pairs = kraken.pairs()
    assert pairs["BTC/USD"].online
    assert pairs["BTC/USD"].max_long >= 2 and pairs["BTC/USD"].max_short >= 2
    tickers = kraken.tickers(["BTC/USD", "DOGE/USD"])
    assert tickers["BTC/USD"].bid <= tickers["BTC/USD"].ask
    assert kraken.activity("BTC/USD").trades
    assert "BTC" in {derivative.base for derivative in kraken.derivatives()}


def test_the_past_reaches_back_as_far_as_the_simulation_needs(tmp_path: Path) -> None:
    history, now = History(Kraken(BINARY, tmp_path)), datetime.now(UTC)
    for hours, minutes in ((11, 1), (24 * 7, 15), (24 * 29, 60)):
        candles, length = history.since("BTC/USD", now - timedelta(hours=hours), now)
        assert length == timedelta(minutes=minutes)
        assert now - candles[-1].start < 3 * length + timedelta(minutes=5)
    pattern = Pattern("BTC/USD", 60, (Term("change", 1, "at_least", 0),), 0.1, 1)
    finding = examine(pattern, load_series(history, pattern, []))
    assert finding is not None and finding.windows > 200
