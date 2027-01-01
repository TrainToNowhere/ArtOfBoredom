import sqlite3
from collections.abc import Sequence
from contextlib import closing
from datetime import timedelta
from pathlib import Path

from silly_questions.daemon.client import DaemonUnavailable
from silly_questions.retrieval.lessons import MIN_CASES

from gambler.experiments import conclude, note_research, start_experiment
from gambler.known import Embed, known
from gambler.memory import Standing
from tests.conftest import T0
from tests.helpers import by_words, forecast


def ask(
    book: sqlite3.Connection, tmp_path: Path, *questions: str, embed: Embed = by_words, state: str | None = "open"
) -> list[str]:
    return known(book, tmp_path / "vectors.db", embed, lambda _: state, questions).splitlines()


def line(book: sqlite3.Connection, tmp_path: Path, experiment: str = "exp_1", state: str | None = "open") -> str:
    [found] = [text for text in ask(book, tmp_path, "What if?", state=state) if text.startswith(f"{experiment} [")]
    return found


def settle(book: sqlite3.Connection, forecast_id: str, came_true: int) -> None:
    book.execute("insert into settlement values (?, 1, 'x', '1', ?)", (forecast_id, came_true))


def test_every_question_gets_the_closest_experiments_first(book: sqlite3.Connection, tmp_path: Path) -> None:
    friday = start_experiment(book, 1, "Does BTC fall on Friday?", "yes", "time of day", None, T0)
    funding = start_experiment(book, 1, "Do longs with high funding lose?", "yes", "funding", None, T0)
    note_research(book, 1, "Is funding a signal?", "Rarely.", ["https://a.example"], T0)
    lines = ask(book, tmp_path, "high funding: do longs lose money", "is Friday bad for BTC")
    assert lines[1].startswith(f"1. {funding}, ") and lines[2].startswith(f"2. {friday}, ")
    assert sum(text.startswith(f"{funding} [") for text in lines) == 1  # described once, however often it is close
    assert 'research_1 UNCHECKED, from web pages: "Is funding a signal?": "Rarely."' in lines


def test_the_state_says_whether_a_question_needs_more_work(book: sqlite3.Connection, tmp_path: Path) -> None:
    assert line(book, tmp_path) == 'exp_1 [trend] NEVER TESTED: "What if?"; nothing settled'
    first = forecast(book, T0)
    assert "RUNNING, 1 of 1 forecasts open" in line(book, tmp_path)
    settle(book, first, 1)
    assert "TO CONCLUDE" in line(book, tmp_path)
    conclude(book, 1, "exp_1", "holds", "Once.", T0)
    assert line(book, tmp_path) == (
        'exp_1 [trend] TOO FEW CASES: "What if?"; tested with BTC/USD over 4 h; 1 of 1 forecasts came true, '
        'base rate 25%; holds: "Once."'
    )
    for i in range(1, MIN_CASES):
        settle(book, forecast(book, T0 + timedelta(days=i)), 0)
    assert "ANSWERED: " in line(book, tmp_path) and "1 of 20 forecasts came true" in line(book, tmp_path)


def test_an_experiment_is_answered_when_all_its_rules_are(book: sqlite3.Connection, tmp_path: Path) -> None:
    for i, lesson in enumerate(("lesson_a", "lesson_b")):
        book.execute("insert into pattern values (?, 1, '{}', 30, 0.7, 0.4, 1, 'x')", (f"pat_{i}",))
        book.execute("insert into watch values (?, 'exp_1', ?, 'x', null)", (f"pat_{i}", lesson))

    def state(standing: Standing) -> str:
        lines = known(book, tmp_path / "vectors.db", by_words, standing, ["What if?"]).splitlines()
        return lines[-1].split("] ")[1].split(': "')[0]

    def silent(lesson_id: str) -> None:
        raise DaemonUnavailable("x")

    running = "RUNNING, the script tests its rules: lesson_a is {}, lesson_b is {}"
    assert state({"lesson_a": "open", "lesson_b": "confirmed"}.get) == running.format("open", "confirmed")
    assert state(silent) == running.format("unknown", "unknown")
    book.execute("update watch set ended = 'refuted' where lesson_id = 'lesson_a'")
    assert state(lambda _: "confirmed") == "ANSWERED, lesson_a is refuted, lesson_b is confirmed"
    book.execute("update watch set ended = 'replaced or unknown'")
    assert state(lambda _: "confirmed") == "NEVER TESTED"


def test_an_experiment_that_ended_without_a_forecast_cannot_be_tested_any_more(
    book: sqlite3.Connection, tmp_path: Path
) -> None:
    conclude(book, 1, "exp_1", "unclear", "Nothing came of it.", T0)
    assert "TOO FEW CASES" in line(book, tmp_path)


def test_the_agent_sees_with_which_coins_and_horizons_it_was_tested(book: sqlite3.Connection, tmp_path: Path) -> None:
    for i in range(6):
        forecast(book, T0, market=f"C{i}/USD", versus="BTC/USD" if i == 0 else None, hours=4 + 20 * (i % 2))
    shown = "; tested with C0/USD versus BTC/USD, C1/USD, C2/USD, C3/USD, C4/USD and 1 more over 4, 24 h; "
    assert shown in line(book, tmp_path)


def test_what_was_learned_is_shown_in_full(book: sqlite3.Connection, tmp_path: Path) -> None:
    learned = "x" * 490 + " next: y"
    conclude(book, 1, "exp_1", "unclear", learned, T0)
    assert learned in line(book, tmp_path)


def test_a_text_is_given_to_the_model_only_once(book: sqlite3.Connection, tmp_path: Path) -> None:
    given: list[Sequence[str]] = []

    def counting(texts: Sequence[str]) -> tuple[str, list[list[float]]]:
        given.append(texts)
        return by_words(texts)

    for _ in range(2):
        ask(book, tmp_path, "What if?", embed=counting)
    assert given == [("What if?",), ["What if? It rises."], ("What if?",), []]
    ask(book, tmp_path, "What if?", embed=lambda texts: ("another model", by_words(texts)[1]))
    with closing(sqlite3.connect(tmp_path / "vectors.db")) as conn:
        assert [row[0] for row in conn.execute("select model from vector order by model")] == ["another model", "words"]


def test_another_text_with_the_same_id_gets_its_own_vector(book: sqlite3.Connection, tmp_path: Path) -> None:
    note_research(book, 1, "Is funding a signal?", "No.", ["https://a.example"], T0)
    assert ask(book, tmp_path, "Is funding a signal?")[1].startswith("1. research_1, ")
    book.execute("update research set question = 'Something else entirely'")
    start_experiment(book, 1, "Is a signal there?", "no", "unusual", None, T0)
    assert not ask(book, tmp_path, "Is funding a signal?")[1].startswith("1. research_1, ")


def test_in_a_new_book_every_question_is_new(book: sqlite3.Connection, tmp_path: Path) -> None:
    book.execute("delete from experiment")
    assert ask(book, tmp_path, "What if?") == ["Nothing was tried yet: every question is new."]
