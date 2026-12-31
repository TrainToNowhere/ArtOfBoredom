"""The experiments for a human: what the agent asked, what it expected and why, how it tested it, what came of it."""

import sqlite3
import textwrap
from collections.abc import Mapping
from datetime import datetime

from gambler.book import latest_prices
from gambler.briefing import number
from gambler.coverage import THIN, coverage, swings
from gambler.positions import Position, Prices, equity, load, mark

WIDTH = 110
LABEL = 12
MAX_FORECASTS = 4  # without a trade, of one experiment; a watched rule has many


def ideas_report(conn: sqlite3.Connection, now: datetime, count: int) -> str:
    """The newest ``count`` experiments, the newest first, and what was covered so far."""
    kinds, prices = swings(conn), latest_prices(conn)
    held = {position.id: position for position in load(conn)}
    rows = conn.execute(
        "select e.*, c.verdict, c.learned, "
        "exists (select 1 from watch w where w.experiment_id = e.id and w.ended is null) watched "
        "from experiment e left join conclusion c on c.experiment_id = e.id order by e.made_at desc, e.rowid desc "
        "limit ?",
        (count,),
    ).fetchall()
    total = conn.execute("select count(*) from experiment").fetchone()[0]
    parts = [f"{len(rows)} of {total} experiments, the newest first"]
    parts += ["\n".join(_experiment(conn, row, kinds, prices, held, now)) for row in rows]
    return "\n\n".join([*parts, coverage(conn)])


def _experiment(
    conn: sqlite3.Connection,
    row: sqlite3.Row,
    kinds: Mapping[str, str],
    prices: Prices,
    held: Mapping[int, Position],
    now: datetime,
) -> list[str]:
    forecasts = conn.execute(
        "select f.*, s.forecast_id is not null settled, s.came_true from forecast f "
        "left join settlement s on s.forecast_id = f.id where f.experiment_id = ? order by f.made_at desc, f.id",
        (row["id"],),
    ).fetchall()
    lines = [
        f"{row['id']}  [{row['idea']}]  {_time(row['made_at'])}  {_state(row, forecasts)}",
        *_text("question", row["question"]),
        *_text("expects", row["hypothesis"]),
    ]
    hidden = 0
    for i, forecast in enumerate(forecasts):
        positions = conn.execute("select * from position where forecast_id = ? order by id", (forecast["id"],))
        trades = positions.fetchall()
        if i >= MAX_FORECASTS and not trades:
            hidden += 1
            continue
        lines += _forecast(forecast, kinds)
        for position in trades:
            lines += _text("trade", _trade(position, held, prices, now))
            lines += _text("  because", position["reasoning"])
    if hidden:
        lines += _text("", f"and {hidden} more forecasts without a trade")
    lines += _result(conn, row["id"], forecasts)
    if row["learned"]:
        lines += _text("learned", row["learned"])
    return lines


def _state(row: sqlite3.Row, forecasts: list[sqlite3.Row]) -> str:
    if row["verdict"]:
        return f"finished: {row['verdict']}"
    if row["watched"]:
        return "became a rule: the script tests it whenever its condition is met"
    if not forecasts:
        return "no forecast yet"
    waiting = sum(not forecast["settled"] for forecast in forecasts)
    return f"running, open forecasts: {waiting}" if waiting else "settled, the agent has to draw its conclusion"


def _forecast(row: sqlite3.Row, kinds: Mapping[str, str]) -> list[str]:
    move = float(row["move_pct"])
    what = f"{row['market']} ({kinds.get(row['market'], THIN)}) {'rises' if move > 0 else 'falls'} "
    what += f"at least {abs(move):g} % in {row['hours']} h"
    if row["versus"]:
        what += f" compared with {row['versus']}"
    if not row["settled"]:
        state = f"open until {_time(row['due_at'])}"
    elif row["came_true"] is None:
        state = "void, no price known"
    else:
        state = "came true" if row["came_true"] else "was wrong"
    chance = f"{row['probability']:.0%}, usual are {row['base_rate']:.0%}; {state}"
    return [*_text("forecast", what), *_text("  chance", chance), *_text("  because", row["reasoning"])]


def _trade(row: sqlite3.Row, held: Mapping[int, Position], prices: Prices, now: datetime) -> str:
    leverage = f"leverage x{row['leverage']}" if row["leverage"] > 1 else "no leverage"
    exits = [
        f"{name} {row[key]:g} %"
        for name, key in (("stop", "stop_pct"), ("target", "target_pct"), ("trailing stop", "trailing_pct"))
        if row[key]
    ]
    what = f"{row['direction']} {row['market']}, {row['usd']:.2f} USD, {leverage}, {', '.join(exits) or 'no stop'}"
    position = held.get(row["id"])
    if row["status"] == "cancelled":
        return f"{what}; cancelled ({row['exit_reason']})"
    if position is None:
        return f"{what}; ended ({row['exit_reason']}) with {row['pnl']:+.2f} USD"
    if position.status == "waiting":
        return f"{what}; {position.entry} order waits for {number(position.entry_level or 0)}"
    return f"{what}; open, now {equity(position, mark(position, prices), now) - position.usd:+.2f} USD"


def _result(conn: sqlite3.Connection, experiment_id: str, forecasts: list[sqlite3.Row]) -> list[str]:
    decided = [row for row in forecasts if row["came_true"] is not None]
    trades, pnl = conn.execute(
        "select count(*), coalesce(sum(p.pnl), 0) from position p join forecast f on f.id = p.forecast_id "
        "where f.experiment_id = ? and p.status = 'closed'",
        (experiment_id,),
    ).fetchone()
    found = []
    if decided:
        usual = sum(row["base_rate"] for row in decided) / len(decided)
        found.append(f"{sum(row['came_true'] for row in decided)} of {len(decided)} came true, usual are {usual:.0%}")
    if trades:
        found.append(f"{trades} trades ended with {pnl:+.2f} USD")
    return _text("result", "; ".join(found)) if found else []


def _time(stamp: str) -> str:
    return f"{stamp[:10]} {stamp[11:16]} UTC"


def _text(label: str, text: str) -> list[str]:
    """Wrapped. Texts of the agent can quote web pages, so nothing in them may control the terminal."""
    clean = "".join(char if char.isprintable() else " " for char in text)
    return textwrap.wrap(clean, WIDTH, initial_indent=f"  {label:<{LABEL}}", subsequent_indent=" " * (LABEL + 2))
