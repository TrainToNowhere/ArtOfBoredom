"""Fakes: a ``kraken`` process that replays answers recorded from version 0.6.0, and an exchange in memory."""

import hashlib
import json
import subprocess
from collections.abc import Sequence
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from gambler.kraken import Activity, Candle, Fill, Interval, Kraken, KrakenError, Pair, RecentTrade, Side, Ticker
from gambler.trading import FEE, SLIPPAGE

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


class FakeExchange:
    """Paper trading of ``kraken``, with the same prices, fees and refusals; ``fail`` breaks the next order."""

    def __init__(self, **balances: str) -> None:
        self.balances = {"agent": {coin: Decimal(amount) for coin, amount in balances.items()}}
        self.history: list[Fill] = []
        self.fail: tuple[str, bool, bool] | None = None  # message, sent, carried out
        self.existing: set[str] = set()

    def create_workspace(self, name: str, capital: Decimal, fee: Decimal, slippage: Decimal) -> None:
        if name in self.existing:
            raise KrakenError(f"Validation error: Workspace '{name}' already exists.")
        self.existing.add(name)
        self.balances[name] = {"USD": capital}

    def tickers(self, names: list[str]) -> dict[str, Ticker]:
        return dict.fromkeys(names, PRICE)

    def balance(self, workspace: str) -> dict[str, Decimal]:
        return dict(self.balances[workspace])

    def fills(self, workspace: str) -> list[Fill]:
        return list(self.history)

    def paper(self, workspace: str, side: Side, name: str, volume: Decimal) -> Fill:
        fail, self.fail = self.fail, None
        if fail is not None and not fail[2]:
            raise KrakenError(fail[0], sent=fail[1])
        base, held = name.split("/")[0], self.balances[workspace]
        price = PRICE.ask * (1 + SLIPPAGE) if side == "buy" else PRICE.bid * (1 - SLIPPAGE)
        fee = price * volume * FEE
        if side == "buy":
            assert held["USD"] >= price * volume + fee
            held["USD"] -= price * volume + fee
            held[base] = held.get(base, Decimal(0)) + volume
        else:
            assert held[base] >= volume
            held[base] -= volume
            held["USD"] += price * volume - fee
        fill = Fill(f"PAPER-{len(self.history):05}", name.replace("/", ""), side, volume, price, fee)
        self.history.append(fill)
        if fail is not None:
            raise KrakenError(fail[0], sent=fail[1])
        return fill


class FakeKraken(FakeExchange):
    """The exchange with two coins, a stablecoin, and flat prices up to ``now``."""

    def __init__(self, now: datetime, **balances: str) -> None:
        super().__init__(**balances)
        self.now = now
        self.close = Decimal(50005)
        self.trades: list[RecentTrade] = [
            RecentTrade(now, "buy", Decimal(50010), Decimal(1)),
            RecentTrade(now, "sell", Decimal(50000), Decimal(2)),
        ]

    def pairs(self) -> dict[str, Pair]:
        return {
            f"{base}/USD": Pair(f"{base}/USD", base, Decimal("0.0001"), Decimal("0.5"), 8, True)
            for base in ("BTC", "ETH", "USDT")
        }

    def candles(self, name: str, interval: Interval) -> list[Candle]:
        step = timedelta(minutes=interval)
        return [Candle(self.now - step * i, *([self.close] * 4), Decimal(1)) for i in range(720, -1, -1)]

    def activity(self, name: str) -> Activity:
        return Activity(self.trades, [(Decimal(50010), Decimal(1))], [(Decimal(50000), Decimal(2))])
