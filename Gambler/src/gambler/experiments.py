"""Experiments: a question, a hypothesis, forecasts that can turn out wrong, and what was learned from them.

Every experiment has a kind of idea. The kinds show what was explored so far, and which kinds are worth more.
"""

import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, get_args

from gambler.book import stamp

MAX_TEXT = 500
MAX_FINDINGS = 1500
Idea = Literal[
    "trend",
    "reversal",
    "breakout",
    "volatility",
    "volume",
    "order flow",
    "time of day",
    "news and mood",
    "relative strength",
    "lead and lag",
    "funding",
    "execution",
    "risk control",
    "unusual",
]
Verdict = Literal["holds", "fails", "unclear"]


class ExperimentRejected(Exception):
    """Nothing was stored."""


@dataclass(frozen=True)
class IdeaRecord:
    idea: str
    experiments: int
    forecasts: int  # settled ones
    came_true: float  # shares
    probability: float
    base_rate: float
    positions: int  # finished ones
    pnl: float


def start_experiment(
    conn: sqlite3.Connection,
    run_id: int,
    question: str,
    hypothesis: str,
    idea: Idea,
    follows: str | None,
    now: datetime,
) -> str:
    _check_text("question", question)
    _check_text("hypothesis", hypothesis)
    if follows is not None:
        _require(conn, follows)
    experiment_id = f"exp_{uuid.uuid4().hex[:12]}"
    conn.execute(
        "insert into experiment(id, run_id, question, hypothesis, idea, follows, made_at) values (?, ?, ?, ?, ?, ?, ?)",
        (experiment_id, run_id, question.strip(), hypothesis.strip(), idea, follows, stamp(now)),
    )
    return experiment_id


def conclude(
    conn: sqlite3.Connection, run_id: int, experiment_id: str, verdict: Verdict, learned: str, now: datetime
) -> None:
    _check_text("learned", learned)
    require_open(conn, experiment_id)
    if conn.execute("select 1 from watch where experiment_id = ? and ended is null", (experiment_id,)).fetchone():
        raise ExperimentRejected(f"{experiment_id} belongs to a watched rule, which is still tested")
    settled, still_open = conn.execute(
        "select count(s.came_true), count(*) - count(s.forecast_id) from forecast f "
        "left join settlement s on s.forecast_id = f.id where f.experiment_id = ?",
        (experiment_id,),
    ).fetchone()
    if still_open:
        raise ExperimentRejected(f"{still_open} forecasts of {experiment_id} are not settled yet")
    if verdict == "holds" and not settled:
        raise ExperimentRejected("only settled forecasts can show that a hypothesis holds, not past prices alone")
    conn.execute(
        "insert into conclusion(experiment_id, run_id, verdict, learned, made_at) values (?, ?, ?, ?, ?)",
        (experiment_id, run_id, verdict, learned.strip(), stamp(now)),
    )


def to_conclude(conn: sqlite3.Connection, limit: int) -> list[sqlite3.Row]:
    """Experiments whose forecasts are all settled; not those of watched rules, which never end."""
    return conn.execute(
        "select e.*, count(s.came_true) settled, coalesce(sum(s.came_true), 0) came_true, "
        "avg(case when s.came_true is not null then f.probability end) probability, "
        "avg(case when s.came_true is not null then f.base_rate end) base_rate, "
        "(select coalesce(sum(p.pnl), 0) from position p join forecast g on g.id = p.forecast_id "
        "where g.experiment_id = e.id) pnl "
        "from experiment e join forecast f on f.experiment_id = e.id left join settlement s on s.forecast_id = f.id "
        "where e.id not in (select experiment_id from conclusion) "
        "and e.id not in (select experiment_id from watch where ended is null) "
        "group by e.id having count(*) = count(s.forecast_id) order by e.made_at limit ?",
        (limit,),
    ).fetchall()


def running(conn: sqlite3.Connection, limit: int) -> list[sqlite3.Row]:
    """Experiments that still wait for something, the newest first; not those of watched rules."""
    return conn.execute(
        "select e.*, count(f.id) forecasts, count(f.id) - count(s.forecast_id) open "
        "from experiment e left join forecast f on f.experiment_id = e.id "
        "left join settlement s on s.forecast_id = f.id "
        "where e.id not in (select experiment_id from conclusion) "
        "and e.id not in (select experiment_id from watch where ended is null) "
        "group by e.id having count(f.id) = 0 or count(f.id) > count(s.forecast_id) "
        "order by e.made_at desc, e.id limit ?",
        (limit,),
    ).fetchall()


def concluded(conn: sqlite3.Connection, limit: int) -> list[sqlite3.Row]:
    """The latest conclusions, newest first."""
    return conn.execute(
        "select e.*, c.verdict, c.learned from conclusion c join experiment e on e.id = c.experiment_id "
        "order by c.made_at desc, e.id limit ?",
        (limit,),
    ).fetchall()


def ideas(conn: sqlite3.Connection) -> list[IdeaRecord]:
    """What every kind of idea brought so far, also of the kinds that nobody tried."""
    found = {
        row["idea"]: IdeaRecord(**dict(row))
        for row in conn.execute(
            "select e.idea, count(distinct e.id) experiments, count(s.came_true) forecasts, "
            "coalesce(avg(s.came_true), 0.0) came_true, "
            "coalesce(avg(case when s.came_true is not null then f.probability end), 0.0) probability, "
            "coalesce(avg(case when s.came_true is not null then f.base_rate end), 0.0) base_rate, "
            "(select count(*) from position p join forecast g on g.id = p.forecast_id join experiment h "
            "on h.id = g.experiment_id where h.idea = e.idea and p.status = 'closed') positions, "
            "(select coalesce(sum(p.pnl), 0.0) from position p join forecast g on g.id = p.forecast_id "
            "join experiment h on h.id = g.experiment_id where h.idea = e.idea) pnl "
            "from experiment e left join forecast f on f.experiment_id = e.id "
            "left join settlement s on s.forecast_id = f.id group by e.idea"
        )
    }
    return [found.get(idea, IdeaRecord(idea, 0, 0, 0.0, 0.0, 0.0, 0, 0.0)) for idea in get_args(Idea)]


def note_research(
    conn: sqlite3.Connection, run_id: int, question: str, findings: str, sources: list[str], now: datetime
) -> None:
    _check_text("question", question)
    _check_text("findings", findings, MAX_FINDINGS)
    if not sources or not all(source.startswith("https://") for source in sources):
        raise ExperimentRejected("research needs its sources: the https addresses of the pages")
    conn.execute(
        "insert into research(run_id, question, findings, sources, made_at) values (?, ?, ?, ?, ?)",
        (run_id, question.strip(), findings.strip(), " ".join(sources), stamp(now)),
    )


def require_open(conn: sqlite3.Connection, experiment_id: str) -> None:
    """Refuse an experiment that does not exist or has its conclusion: nobody would evaluate what is added to it."""
    _require(conn, experiment_id)
    if conn.execute("select 1 from conclusion where experiment_id = ?", (experiment_id,)).fetchone():
        raise ExperimentRejected(f"{experiment_id} has a conclusion already; start a new experiment that follows it")


def _require(conn: sqlite3.Connection, experiment_id: str) -> None:
    if conn.execute("select 1 from experiment where id = ?", (experiment_id,)).fetchone() is None:
        raise ExperimentRejected(f"unknown experiment {experiment_id!r}")


def _check_text(name: str, text: str, limit: int = MAX_TEXT) -> None:
    if not text.strip() or len(text) > limit:
        raise ExperimentRejected(f"{name} must have 1 to {limit} characters")
