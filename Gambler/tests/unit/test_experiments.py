import sqlite3
from datetime import timedelta
from typing import Any, get_args

import pytest

from gambler.experiments import (
    ExperimentRejected,
    Idea,
    IdeaRecord,
    conclude,
    concluded,
    ideas,
    note_research,
    require_open,
    running,
    start_experiment,
    to_conclude,
)
from gambler.modes import MODES
from gambler.positions import Order, open_account, open_position
from tests.conftest import T0
from tests.helpers import PRICE, PRICES, forecast, pair


def settle(book: sqlite3.Connection, forecast_id: str, came_true: bool | None) -> None:
    price = None if came_true is None else "1"
    book.execute("insert into settlement values (?, 1, 'x', ?, ?)", (forecast_id, price, came_true))


def ids(rows: list[sqlite3.Row]) -> list[str]:
    return [row["id"] for row in rows]


def test_an_experiment_goes_from_the_question_to_the_next_one(book: sqlite3.Connection) -> None:
    assert ids(running(book, 9)) == ["exp_1"]
    first = forecast(book, T0)
    second = forecast(book, T0, move_pct=-3)
    settle(book, first, True)
    assert (ids(running(book, 9)), to_conclude(book, 9)) == (["exp_1"], [])
    with pytest.raises(ExperimentRejected, match="1 forecasts of exp_1 are not settled"):
        conclude(book, 1, "exp_1", "holds", "It works.", T0)
    settle(book, second, False)
    [row] = to_conclude(book, 9)
    assert (row["settled"], row["came_true"], running(book, 9)) == (2, 1, [])
    assert (row["probability"], row["base_rate"]) == (0.6, 0.25)
    require_open(book, "exp_1")
    conclude(book, 1, "exp_1", "holds", " It works. ", T0)
    assert to_conclude(book, 9) == []
    [row] = concluded(book, 9)
    assert (row["verdict"], row["learned"], row["question"]) == ("holds", "It works.", "What if?")
    with pytest.raises(ExperimentRejected, match="conclusion already"):
        conclude(book, 1, "exp_1", "fails", "No.", T0)
    with pytest.raises(ExperimentRejected, match="conclusion already"):
        require_open(book, "exp_1")
    following = start_experiment(book, 1, " Where does it end? ", "At 5 %.", "reversal", "exp_1", T0)
    row = book.execute("select question, follows from experiment where id = ?", (following,)).fetchone()
    assert tuple(row) == ("Where does it end?", "exp_1")


def test_without_a_settled_forecast_nothing_holds(book: sqlite3.Connection) -> None:
    settle(book, forecast(book, T0), None)
    with pytest.raises(ExperimentRejected, match="only settled forecasts"):
        conclude(book, 1, "exp_1", "holds", "The past looks good.", T0)
    conclude(book, 1, "exp_1", "unclear", "No price.", T0)


def test_the_experiment_of_a_watched_rule_never_waits_for_a_conclusion(book: sqlite3.Connection) -> None:
    settle(book, forecast(book, T0), True)
    book.execute("insert into pattern values ('pat_1', 1, '{}', 20, 0.6, 0.5, 1, 'x')")
    book.execute("insert into watch values ('pat_1', 'exp_1', 'lesson_a', 'x', null)")
    assert (to_conclude(book, 9), running(book, 9)) == ([], [])
    with pytest.raises(ExperimentRejected, match="watched rule"):
        conclude(book, 1, "exp_1", "holds", "x", T0)
    book.execute("update watch set ended = 'refuted'")
    assert ids(to_conclude(book, 9)) == ["exp_1"]


@pytest.mark.parametrize(
    "wrong", [{"question": " "}, {"question": "x" * 501}, {"hypothesis": ""}, {"follows": "exp_unknown"}]
)
def test_experiments_that_say_nothing_are_refused(book: sqlite3.Connection, wrong: dict[str, Any]) -> None:
    values = {"question": "q", "hypothesis": "h", "idea": "trend", "follows": None, **wrong}
    with pytest.raises(ExperimentRejected):
        start_experiment(book, 1, now=T0, **values)


def test_an_unknown_experiment_has_no_conclusion(book: sqlite3.Connection) -> None:
    with pytest.raises(ExperimentRejected, match="unknown experiment"):
        conclude(book, 1, "exp_unknown", "fails", "x", T0)


def test_every_kind_of_idea_has_a_record_also_without_an_experiment(book: sqlite3.Connection) -> None:
    open_account(book, "explorative", PRICES, T0)
    first = forecast(book, T0, probability=0.8, base_rate=0.4)
    settle(book, first, True)
    settle(book, forecast(book, T0, probability=0.6, base_rate=0.2), False)
    settle(book, forecast(book, T0, probability=0.1), None)
    forecast(book, T0)
    order = Order("long", 100, 1, "market", 0, 0, 0, 0, "why")
    for _ in range(2):
        open_position(
            book, 1, MODES["explorative"], first, order, pair=pair(), ticker=PRICE, prices=PRICES,
            standing=lambda _: None, now=T0,
        )  # fmt: skip
    book.execute(
        "update position set status = 'closed', closed_at = 'x', exit_price = 1, pnl = -7.5, ended_in = 1 where id = 1"
    )
    found = {item.idea: item for item in ideas(book)}
    assert list(found) == list(get_args(Idea))
    assert found["unusual"] == IdeaRecord("unusual", 0, 0, 0, 0, 0, 0, 0)
    trend = found["trend"]
    assert (trend.experiments, trend.forecasts, trend.came_true, trend.positions, trend.pnl) == (1, 2, 0.5, 1, -7.5)
    assert (trend.probability, trend.base_rate) == (pytest.approx(0.7), pytest.approx(0.3))


def test_research_needs_its_sources(book: sqlite3.Connection) -> None:
    note_research(book, 1, "What is funding?", "Longs pay shorts.", ["https://a.example", "https://b.example"], T0)
    row = book.execute("select question, sources from research").fetchone()
    assert tuple(row) == ("What is funding?", "https://a.example https://b.example")
    for sources in ([], ["a book"], ["https://a.example", "http://b.example"]):
        with pytest.raises(ExperimentRejected, match="sources"):
            note_research(book, 1, "q", "f", sources, T0)
    with pytest.raises(ExperimentRejected, match="1 to 1500"):
        note_research(book, 1, "q", "x" * 1501, ["https://a.example"], T0)


def test_the_newest_running_experiment_comes_first(book: sqlite3.Connection) -> None:
    newer = start_experiment(book, 1, "q", "h", "unusual", None, T0 + timedelta(hours=1))
    assert ids(running(book, 9)) == [newer, "exp_1"]
    assert ids(running(book, 1)) == [newer]
