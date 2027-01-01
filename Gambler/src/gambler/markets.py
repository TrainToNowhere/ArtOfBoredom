"""Which markets the agent may use, what trading costs there, and how large a position may be."""

import json
from collections.abc import Collection, Mapping
from pathlib import Path

from gambler.kraken import Pair, Ticker

# Maker and taker fee by the traded volume of 30 days: www.kraken.com/pro/fees on 2026-12-31. More volume than in the
# last line changes nothing here, although Kraken has further tiers.
FEES = (
    (0, 0.0040, 0.0080),
    (2_500, 0.0030, 0.0060),
    (10_000, 0.0022, 0.0038),
    (25_000, 0.0020, 0.0035),
    (50_000, 0.0015, 0.0030),
    (100_000, 0.0012, 0.0025),
    (250_000, 0.0010, 0.0022),
    (500_000, 0.0008, 0.0020),
    (1_000_000, 0.0006, 0.0018),
)
SLIPPAGE = 0.0005
MIN_ORDER_USD = 10.0
MAX_SHARE_OF_VOLUME = 0.01  # the simulation fills any amount at the best price; thin markets would not


def load_excluded(path: Path) -> frozenset[str]:
    """Fiat currencies and stablecoins."""
    return frozenset(json.loads(path.read_text(encoding="utf-8"))["excluded"])


def allowed(pairs: Mapping[str, Pair], excluded: Collection[str]) -> dict[str, Pair]:
    return {name: pair for name, pair in pairs.items() if pair.online and pair.base not in excluded}


def fees(volume_usd: float) -> tuple[float, float]:
    """Maker and taker fee after trading ``volume_usd`` within 30 days."""
    return next((maker, taker) for start, maker, taker in reversed(FEES) if volume_usd >= start)


def margin_rate(market: str) -> float:
    """For opening a position with borrowed money or coins, and again every 4 hours; the upper end of Kraken's range."""
    return 0.0002 if market == "BTC/USD" else 0.0004


def order_limits(pair: Pair, ticker: Ticker, traded_usd: float) -> tuple[float, float]:
    """The smallest and the largest size of a position in USD, leverage included.

    ``traded_usd`` is what the account already opened in this market within 24 hours, and what waits there:
    otherwise many small positions would get around the limit. The largest can be below the smallest: then the market
    allows none now.
    """
    smallest = max(MIN_ORDER_USD, float(pair.cost_min), float(pair.order_min * ticker.ask))
    return smallest, max(float(ticker.volume_usd) * MAX_SHARE_OF_VOLUME - traded_usd, 0.0)
