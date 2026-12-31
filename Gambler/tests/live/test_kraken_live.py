"""Against the real Kraken: live prices, and a paper workspace in a temporary home (``make test-live``)."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from gambler.kraken import Kraken

pytestmark = pytest.mark.live
BINARY = Path(__file__).parents[2] / ".tools" / "kraken"


def test_prices_and_a_paper_round_trip(tmp_path: Path) -> None:
    kraken = Kraken(BINARY, tmp_path)
    pairs = kraken.pairs()
    assert pairs["BTC/USD"].online
    tickers = kraken.tickers(["BTC/USD", "DOGE/USD"])
    assert tickers["BTC/USD"].bid <= tickers["BTC/USD"].ask
    candles = kraken.candles("BTC/USD", 1)
    assert datetime.now(UTC) - candles[-1].start < timedelta(minutes=5)
    assert kraken.activity("BTC/USD").trades

    kraken.create_workspace("live-test", Decimal(1000), Decimal("0.004"), Decimal("0.0005"))
    bought = kraken.paper("live-test", "buy", "DOGE/USD", Decimal(100))
    assert kraken.balance("live-test")["DOGE"] == 100
    assert abs(bought.fee / (bought.price * bought.volume) - Decimal("0.004")) < Decimal("0.0001")
    kraken.paper("live-test", "sell", "DOGE/USD", Decimal(100))
    assert kraken.balance("live-test")["DOGE"] == 0
    assert [fill.side for fill in kraken.fills("live-test")] == ["buy", "sell"]
