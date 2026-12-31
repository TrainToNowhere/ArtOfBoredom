"""What was tried so far: kinds of coins, directions, horizons, sizes, leverage, orders and exits.

The largest moves catch the eye, but whoever looks only at them finds only the rules of wild coins. The table shows the
human whether the agent looks everywhere. The agent does not see it: it would choose its questions to fill the table.
"""

import sqlite3
from collections import Counter
from collections.abc import Iterable, Sequence
from datetime import timedelta

from gambler.book import parse, stamp
from gambler.positions import CAPITAL

SWING_DAYS = timedelta(days=7)
SWING_MIN_VOLUME = 1_000_000  # USD a day; a coin that hardly anybody trades only seems to be calm
THIN = "hardly traded"
COINS = ("calm", "medium", "wild", THIN)


def swings(conn: sqlite3.Connection) -> dict[str, str]:
    """Every coin that is traded enough as calm, medium or wild: a third each, the calmest first.

    What counts is how far the coins were from the price at midnight, on average over the last days with runs. All
    coins are compared at the same moments, so it does not matter that some days have only begun. Enough is the volume
    of the latest run or the average: a coin that everybody buys since today is wild, not hardly traded.
    """
    latest = conn.execute(
        "select id, started_at from run where id = (select max(run_id) from price)",
    ).fetchone()
    if latest is None:
        return {}
    moves = conn.execute(
        "select market, avg(abs(change_pct)) swing "
        "from run cross join price on run_id = run.id "  # `cross`: from the few runs to their prices, not all prices
        "where started_at >= ?1 group by market "
        "having avg(volume_usd) >= ?2 or max(case when run_id = ?3 then volume_usd end) >= ?2 order by swing, market",
        (stamp(parse(latest["started_at"]) - SWING_DAYS), SWING_MIN_VOLUME, latest["id"]),
    ).fetchall()
    return {row["market"]: COINS[3 * i // len(moves)] for i, row in enumerate(moves)}


def coverage(conn: sqlite3.Connection) -> str:
    kinds = swings(conn)
    forecasts = conn.execute("select market, hours, cast(move_pct as real) move from forecast where not by_rule")
    asked = forecasts.fetchall()
    orders = conn.execute("select * from position").fetchall()
    traded = [row for row in orders if row["status"] != "cancelled"]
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
            _line("entry", ("market", "limit", "stop"), (row["entry"] for row in orders)),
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
