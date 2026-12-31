"""Past prices: what the price was at a given time, and everything since a given time."""

import time
from collections.abc import Callable
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Protocol

from gambler.kraken import Candle, Interval, KrakenError

STALE = timedelta(hours=1)  # a market without a candle for so long before the wanted time has stopped
_FINEST_FIRST: tuple[Interval, ...] = (1, 15, 60)  # reach back 12 hours, 7 days and 30 days


class CandleSource(Protocol):
    def candles(self, name: str, interval: Interval) -> list[Candle]: ...


class History:
    """Asks for the candles of a market once, so it belongs to one run.

    With ``patience_s`` it remembers what failed, and asks for nothing more once failures took that long together: an
    exchange that hangs would cost the time of the run, but one failing coin must not hold up the others.
    """

    def __init__(
        self, source: CandleSource, patience_s: float | None = None, timer: Callable[[], float] = time.monotonic
    ) -> None:
        self._source = source
        self._patience_s = patience_s
        self._timer = timer
        self._lost_s = 0.0
        self._failed: dict[tuple[str, Interval], KrakenError] = {}
        self._known: dict[tuple[str, Interval], list[Candle]] = {}

    def candles(self, market: str, interval: Interval) -> list[Candle]:
        """Oldest first; the last one is not finished."""
        if (market, interval) not in self._known:
            if self._patience_s is not None:
                if (market, interval) in self._failed:
                    raise self._failed[market, interval]
                if self._lost_s >= self._patience_s:
                    raise KrakenError(f"kraken takes too long: failures took {self._lost_s:.0f} s in this run")
            began = self._timer()
            try:
                self._known[market, interval] = self._source.candles(market, interval)
            except KrakenError as exc:
                self._lost_s += self._timer() - began
                self._failed[market, interval] = exc
                raise
        return self._known[market, interval]

    def price_at(self, market: str, due: datetime, hours: int) -> Decimal | None:
        """The closing price of the last candle that ended by ``due``, from the finest candles that reach back so far.

        None if that candle ended too long before: the market has stopped, or the candles are too coarse for a horizon
        of ``hours``.
        """
        for interval in _FINEST_FIRST:
            length = timedelta(minutes=interval)
            ended = [candle for candle in self._finished(market, interval) if candle.start + length <= due]
            if ended:
                gap = due - (ended[-1].start + length)
                return ended[-1].close if gap <= min(STALE, timedelta(hours=hours) / 4) else None
        return None

    def since(self, market: str, start: datetime, until: datetime) -> tuple[list[Candle], timedelta]:
        """The candles between two times and their length: the finest that reach back to ``start``, else the hours.

        A candle that began before ``start`` is left out, because nobody knows which of its prices came later. After
        more than 12 hours without a run these are up to 14 minutes, after more than 7 days up to an hour.
        """
        interval: Interval = 60
        for finer in _FINEST_FIRST:
            known = self._finished(market, finer)
            if known and known[0].start <= start:
                interval = finer
                break
        length = timedelta(minutes=interval)
        found = [c for c in self._finished(market, interval) if start <= c.start and c.start + length <= until]
        return found, length

    def _finished(self, market: str, interval: Interval) -> list[Candle]:
        """The last candle was not finished when it was asked for, even if its time is over by now."""
        return self.candles(market, interval)[:-1]
