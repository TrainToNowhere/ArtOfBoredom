"""The only place that starts ``kraken``: public market data, nothing else.

Security:

- Every command line is built here from fixed words, and none of them places an order, not even a simulated one: the
  positions are simulated in ``positions``. Market names are checked, so none can become an option.
- The process gets a fixed environment and a home folder of its own, so it cannot find an account of the user.
- The binary is pinned by its SHA-256 (version 0.6.0): another version could change what a command does.
"""

import hashlib
import json
import re
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

PINNED_SHA256 = "51793841f51a7690c511d5198a0974ff6addd8bd50b5c6d48d15316372b548e1"
TICKERS_PER_CALL = 100
Interval = Literal[1, 15, 60, 1440]  # minutes
Runner = Callable[..., subprocess.CompletedProcess[str]]

_MARKET = re.compile(r"[A-Z0-9.]+/USD")


class KrakenError(Exception):
    @property
    def unknown_market(self) -> bool:
        return "Unknown asset pair" in str(self)


@dataclass(frozen=True)
class Pair:
    name: str
    base: str
    order_min: Decimal
    cost_min: Decimal
    online: bool
    max_long: int  # leverage; 1: only with own money
    max_short: int  # leverage; 0: not possible


@dataclass(frozen=True)
class Ticker:
    ask: Decimal
    bid: Decimal
    last: Decimal
    volume_usd: Decimal  # of the last 24 hours
    change_pct: Decimal  # since midnight UTC


@dataclass(frozen=True)
class Candle:
    start: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal


@dataclass(frozen=True)
class RecentTrade:
    at: datetime
    side: str
    price: Decimal
    volume: Decimal


@dataclass(frozen=True)
class Activity:
    trades: list[RecentTrade]  # oldest first
    asks: list[tuple[Decimal, Decimal]]  # price, volume; best first
    bids: list[tuple[Decimal, Decimal]]


@dataclass(frozen=True)
class Derivative:
    """The perpetual future of a coin."""

    base: str
    funding_pct_day: float  # what longs pay to shorts, in percent of the position; negative: shorts pay
    premium_pct: float  # price of the future compared with the coin
    open_interest_usd: float


class Kraken:
    def __init__(
        self,
        binary: Path,
        home: Path,
        *,
        runner: Runner = subprocess.run,
        timeout_s: float = 30,
        sha256: str = PINNED_SHA256,
    ) -> None:
        if not binary.is_file() or hashlib.sha256(binary.read_bytes()).hexdigest() != sha256:
            raise KrakenError(f"{binary} is missing or not the pinned version 0.6.0; run `make setup`")
        home.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._binary = binary
        self._env = {"HOME": str(home), "PATH": "/usr/bin:/bin", "KRAKEN_NO_UPDATE_CHECK": "1"}
        self._runner = runner
        self._timeout_s = timeout_s

    def pairs(self) -> dict[str, Pair]:
        """All markets against USD."""
        return {
            name: Pair(
                name=name,
                base=name.split("/")[0],
                order_min=Decimal(raw["ordermin"]),
                cost_min=Decimal(raw["costmin"]),
                online=raw["status"] == "online",
                max_long=max(raw["leverage_buy"], default=1),
                max_short=max(raw["leverage_sell"], default=0),
            )
            for name, raw in self._run("pairs").items()
            if _MARKET.fullmatch(name)
        }

    def tickers(self, names: Sequence[str]) -> dict[str, Ticker]:
        for name in names:
            _check_market(name)
        found: dict[str, Ticker] = {}
        for start in range(0, len(names), TICKERS_PER_CALL):
            answer = self._run("ticker", *names[start : start + TICKERS_PER_CALL])
            found.update({name: _ticker(raw) for name, raw in answer.items()})
        return found

    def candles(self, name: str, interval: Interval) -> list[Candle]:
        """The latest 721 candles, oldest first; the last one is not finished yet."""
        _check_market(name)
        return [
            Candle(
                start=datetime.fromtimestamp(raw["time"], UTC),
                **{key: Decimal(raw[key]) for key in ("open", "high", "low", "close", "volume")},
            )
            for raw in self._run("ohlc", name, "--interval", str(interval))["candles"]
        ]

    def activity(self, name: str) -> Activity:
        """What other traders do right now: the latest trades and the open orders."""
        _check_market(name)
        trades = self._run("trades", name)["trades"]
        book = self._run("orderbook", name)
        return Activity(
            trades=[
                RecentTrade(
                    at=datetime.fromtimestamp(float(raw["time"]), UTC),
                    side=raw["side"],
                    price=Decimal(raw["price"]),
                    volume=Decimal(raw["volume"]),
                )
                for raw in trades
            ],
            asks=[(Decimal(raw["price"]), Decimal(raw["volume"])) for raw in book["asks"]],
            bids=[(Decimal(raw["price"]), Decimal(raw["volume"])) for raw in book["bids"]],
        )

    def derivatives(self) -> list[Derivative]:
        """What the traders of perpetual futures expect. Read only: nothing is traded there."""
        found = []
        for raw in self._run("futures", "tickers")["tickers"]:
            base, _, quote = raw.get("pair", "").partition(":")
            if raw.get("tag") == "perpetual" and quote == "USD" and raw.get("indexPrice") and raw.get("markPrice"):
                index, mark = float(raw["indexPrice"]), float(raw["markPrice"])
                found.append(
                    Derivative(
                        base="BTC" if base == "XBT" else base,
                        funding_pct_day=float(raw.get("relativeFundingRate") or 0) * 24 * 100,
                        premium_pct=(mark / index - 1) * 100,
                        open_interest_usd=float(raw.get("openInterest") or 0) * mark,
                    )
                )
        return found

    def _run(self, *args: str) -> dict[str, Any]:
        try:
            done = self._runner(
                [str(self._binary), *args, "-o", "json"],
                env=self._env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=self._timeout_s,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise KrakenError(f"kraken gave no answer within {self._timeout_s:g} s") from exc
        try:
            answer = json.loads(done.stdout, parse_float=Decimal)
        except ValueError:
            answer = None
        if isinstance(answer, dict) and done.returncode == 0:
            return answer
        if isinstance(answer, dict) and "error" in answer:
            raise KrakenError(str(answer.get("message", answer["error"])))
        raise KrakenError(f"kraken gave no readable answer (exit code {done.returncode})")


def _check_market(name: str) -> None:
    if not _MARKET.fullmatch(name):
        raise KrakenError(f"{name!r} is not a market against USD, e.g. BTC/USD")


def _ticker(raw: dict[str, Any]) -> Ticker:
    last, opened = Decimal(raw["last_price"]), Decimal(raw["open"])
    return Ticker(
        ask=Decimal(raw["ask_price"]),
        bid=Decimal(raw["bid_price"]),
        last=last,
        volume_usd=Decimal(raw["volume_24h"]) * Decimal(raw["vwap_24h"]),
        change_pct=(last / opened - 1) * 100 if opened else Decimal(0),
    )
