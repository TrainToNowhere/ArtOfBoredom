"""What was tried so far: kinds of coins, directions, horizons, sizes, leverage, orders and exits.

The largest moves catch the eye, but whoever looks only at them finds only the rules of wild coins. So the agent sees
the gaps, and the human can check that it fills them.
"""

import sqlite3
from collections import Counter
from collections.abc import Iterable, Sequence
from datetime import datetime, timedelta

from gambler.book import stamp
from gambler.positions import CAPITAL

SWING_DAYS = timedelta(days=7)
SWING_MIN_VOLUME = 1_000_000  # USD a day; a coin that hardly anybody trades only seems to be calm
THIN = "hardly traded"
COINS = ("calm", "medium", "wild", THIN)


def swings(conn: sqlite3.Connection, now: datetime) -> dict[str, str]:
    """Every coin that is traded enough as calm, medium or wild: a third each, the calmest first.

    What counts is how far the coins were from the price at midnight, on average over all runs of the last days. All
    coins are compared at the same moments, so it does not matter that some days have only begun.
    """
    moves = conn.execute(
        "select market, avg(abs(change_pct)) swing from price join run on run.id = run_id where started_at >= ? "
        "group by market having avg(volume_usd) >= ? order by swing, market",
        (stamp(now - SWING_DAYS), SWING_MIN_VOLUME),
    ).fetchall()
    return {row["market"]: COINS[3 * i // len(moves)] for i, row in enumerate(moves)}


def coverage(conn: sqlite3.Connection, now: datetime) -> str:
    kinds = swings(conn, now)
    forecasts = conn.execute("select market, hours, cast(move_pct as real) move from forecast where not by_rule")
    asked = forecasts.fetchall()
    traded = conn.execute("select * from position").fetchall()
    return "\n".join(
        [
            f"COVERED SO FAR (calm, medium, wild: a third of the coins each, by their moves of {SWING_DAYS.days} days)",
            "your forecasts",
            _line("coins", COINS, (kinds.get(row["market"], THIN) for row in asked)),
            _line("horizon", _HORIZONS, (_step(row["hours"], (4, 24, 168), _HORIZONS) for row in asked)),
            _line("direction", ("up", "down"), ("up" if row["move"] > 0 else "down" for row in asked)),
            "your positions",
            _line("coins", COINS, (kinds.get(row["market"], THIN) for row in traded)),
            _line("direction", ("long", "short"), (row["direction"] for row in traded)),
            _line("size", _SIZES, (_step(row["usd"] / CAPITAL, (0.02, 0.1), _SIZES) for row in traded)),
            _line("leverage", _LEVERAGE, (_step(row["leverage"], (1, 3), _LEVERAGE) for row in traded)),
            _line("entry", ("market", "limit", "stop"), (row["entry"] for row in traded)),
            _line("exits", _EXITS, (name for row in traded for name in _exits(row))),
        ]
    )


_HORIZONS = ("up to 4 h", "up to 24 h", "up to 7 days", "longer")
_SIZES = ("up to 2 % of the starting capital", "up to 10 %", "more")
_LEVERAGE = ("none", "x2 to x3", "more than x3")
_EXITS = ("stop-loss", "take-profit", "trailing stop", "only the end of the forecast")


def _step(value: float, limits: Sequence[float], names: Sequence[str]) -> str:
    return names[sum(value > limit for limit in limits)]


def _exits(row: sqlite3.Row) -> list[str]:
    used = [name for name, key in zip(_EXITS, ("stop_pct", "target_pct", "trailing_pct"), strict=False) if row[key]]
    return used or [_EXITS[-1]]


def _line(title: str, names: Iterable[str], seen: Iterable[str]) -> str:
    counts = Counter(seen)
    return f"  {title}: " + ", ".join(f"{name} {counts[name] or 'never'}" for name in names)
