"""Which markets the agent may use, and how large an order may be."""

import json
from collections.abc import Collection, Mapping
from decimal import Decimal
from pathlib import Path

from gambler.kraken import Pair, Ticker

FEE = Decimal("0.004")
SLIPPAGE = Decimal("0.0005")
MIN_ORDER_USD = Decimal(10)
MAX_SHARE_OF_VOLUME = Decimal("0.01")  # paper trading fills any amount at the best price; thin markets would not


def load_excluded(path: Path) -> frozenset[str]:
    """Fiat currencies and stablecoins."""
    return frozenset(json.loads(path.read_text(encoding="utf-8"))["excluded"])


def allowed(pairs: Mapping[str, Pair], excluded: Collection[str]) -> dict[str, Pair]:
    return {name: pair for name, pair in pairs.items() if pair.online and pair.base not in excluded}


def order_limits(pair: Pair, ticker: Ticker, traded_usd: Decimal) -> tuple[Decimal, Decimal]:
    """The smallest and the largest order in USD, costs included.

    ``traded_usd`` is what the agent already traded in this market within 24 hours: otherwise many small orders would
    get around the limit. The largest order can be below the smallest: then the market allows none now.
    """
    smallest = max(MIN_ORDER_USD, pair.cost_min, pair.order_min * ticker.ask * (1 + SLIPPAGE) * (1 + FEE))
    return smallest, max(ticker.volume_usd * MAX_SHARE_OF_VOLUME - traded_usd, Decimal(0))
