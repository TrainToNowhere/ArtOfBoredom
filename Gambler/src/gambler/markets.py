"""Which markets the agent may use, and how large an order may be."""

import json
from collections.abc import Collection, Mapping
from decimal import Decimal
from pathlib import Path

from gambler.kraken import Pair, Ticker

MIN_ORDER_USD = Decimal(10)
MAX_SHARE_OF_VOLUME = Decimal("0.01")  # paper trading fills any amount at the best price; thin markets would not


def load_excluded(path: Path) -> frozenset[str]:
    """Fiat currencies and stablecoins."""
    return frozenset(json.loads(path.read_text(encoding="utf-8"))["excluded"])


def allowed(pairs: Mapping[str, Pair], excluded: Collection[str]) -> dict[str, Pair]:
    return {name: pair for name, pair in pairs.items() if pair.online and pair.base not in excluded}


def order_limits(pair: Pair, ticker: Ticker) -> tuple[Decimal, Decimal]:
    """The smallest and the largest order in USD. The largest can be below the smallest: the market is too thin."""
    smallest = max(MIN_ORDER_USD, pair.cost_min, pair.order_min * ticker.ask)
    return smallest, ticker.volume_usd * MAX_SHARE_OF_VOLUME
