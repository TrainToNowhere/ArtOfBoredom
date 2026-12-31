"""Fakes: a ``kraken`` process that replays answers recorded from version 0.6.0, and a market in memory."""

import hashlib
import json
import math
import sqlite3
import subprocess
import zlib
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from gambler.forecasts import make_forecast
from gambler.kraken import Activity, Candle, Derivative, Interval, Kraken, Pair, RecentTrade, Ticker

FIXTURES = Path(__file__).parent / "fixtures" / "kraken"


def recorded(name: str) -> str:
    return (FIXTURES / f"{name}.json").read_text(encoding="utf-8")


class FakeRunner:
    """Answers each call with the next prepared answer and keeps the calls."""

    def __init__(self, *answers: str | Exception | tuple[int, str]) -> None:
        self.answers = list(answers)
        self.calls: list[list[str]] = []
        self.options: list[dict[str, Any]] = []

    def __call__(self, argv: Sequence[str], **options: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append(list(argv)[1:])
        self.options.append(options)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        code, text = answer if isinstance(answer, tuple) else (0, answer)
        return subprocess.CompletedProcess(argv, code, stdout=text, stderr="")


def error(message: str) -> tuple[int, str]:
    return 1, json.dumps({"error": "validation", "message": message})


def fake_kraken(tmp_path: Path, runner: Any) -> Kraken:
    binary = tmp_path / "kraken"
    binary.write_bytes(b"binary")
    return Kraken(binary, tmp_path / "home", runner=runner, sha256=hashlib.sha256(b"binary").hexdigest())


PRICE = Ticker(Decimal(50010), Decimal(50000), Decimal(50005), Decimal(1_000_000), Decimal(1))
PRICES = {"BTC/USD": (50000.0, 50010.0), "ETH/USD": (50000.0, 50010.0)}


def pair(name: str = "BTC/USD", max_long: int = 10, max_short: int = 10) -> Pair:
    return Pair(name, name.split("/")[0], Decimal("0.0001"), Decimal("0.5"), True, max_long, max_short)


def ticker(price: float, volume: float = 1_000_000, change: float = 0) -> Ticker:
    p = Decimal(str(price))
    return Ticker(p, p, p, Decimal(str(volume)), Decimal(str(change)))


def candle(start: datetime, open_: float, high: float, low: float, close: float, volume: float = 1) -> Candle:
    return Candle(start, *(Decimal(str(value)) for value in (open_, high, low, close, volume)))


class FakeKraken:
    """BTC, ETH and a stablecoin with flat prices up to ``now``; ``at`` gives other prices by the end of a candle."""

    def __init__(self, now: datetime) -> None:
        self.now = now
        self.at: Callable[[str, datetime], float] = lambda market, end: 50005
        self.quote = PRICE
        self.broken: dict[str, Exception] = {}  # by market
        self.asked: list[tuple[str, int]] = []
        self.trades: list[RecentTrade] = [
            RecentTrade(now, "buy", Decimal(50010), Decimal(1)),
            RecentTrade(now, "sell", Decimal(50000), Decimal(2)),
        ]

    def pairs(self) -> dict[str, Pair]:
        return {name: pair(name) for name in ("BTC/USD", "ETH/USD", "USDT/USD")}

    def tickers(self, names: Sequence[str]) -> dict[str, Ticker]:
        return dict.fromkeys(names, self.quote)

    def candles(self, name: str, interval: Interval) -> list[Candle]:
        self.asked.append((name, interval))
        if name in self.broken:
            raise self.broken[name]
        step = timedelta(minutes=interval)
        last = datetime.fromtimestamp(
            self.now.timestamp() // step.total_seconds() * step.total_seconds(), self.now.tzinfo
        )
        starts = [last - step * i for i in range(720, -1, -1)]
        return [candle(start, *([self.at(name, start + step)] * 4)) for start in starts]

    def activity(self, name: str) -> Activity:
        return Activity(self.trades, [(Decimal(50010), Decimal(1))], [(Decimal(50000), Decimal(2))])

    def derivatives(self) -> list[Derivative]:
        return [Derivative("ETH", -0.01, -0.2, 5e6), Derivative("BTC", 0.03, 0.1, 9e9)]


def by_words(texts: Sequence[str]) -> tuple[str, list[list[float]]]:
    """Instead of a language model: texts are close if they share words."""
    vectors = []
    for text in texts:
        vector = [0.0] * 256
        for word in text.lower().replace("?", " ").replace(".", " ").split():
            vector[zlib.crc32(word.encode()) % 256] += 1
        length = math.hypot(*vector)
        vectors.append([value / length for value in vector])
    return "words", vectors


def forecast(book: sqlite3.Connection, now: datetime, **more: Any) -> str:
    """A forecast of ``exp_1``: BTC/USD rises by 2 % within 4 hours."""
    values: dict[str, Any] = {
        "run_id": 1, "experiment_id": "exp_1", "market": "BTC/USD", "move_pct": 2, "hours": 4, "probability": 0.6,
        "reasoning": "why", "lessons": ["lesson_a"], "price": 100, "base_rate": 0.25, **more,
    }  # fmt: skip
    values["move_pct"], values["price"] = Decimal(str(values["move_pct"])), Decimal(str(values["price"]))
    return make_forecast(book, now=now, **values)
