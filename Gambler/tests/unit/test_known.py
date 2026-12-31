import sqlite3
from collections.abc import Sequence
from datetime import timedelta
from pathlib import Path

from silly_questions.daemon.client import DaemonUnavailable
from silly_questions.retrieval.lessons import MIN_CASES

from gambler.experiments import conclude, note_research, start_experiment
from gambler.known import Embed, known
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
        'exp_1 [trend] TOO FEW CASES: "What if?"; 1 of 1 forecasts came true, base rate 25%; holds: "Once."'
    )
    for i in range(1, MIN_CASES):
        settle(book, forecast(book, T0 + timedelta(days=i)), 0)
    assert "ANSWERED: " in line(book, tmp_path) and "1 of 20 forecasts came true" in line(book, tmp_path)


def test_a_watched_rule_is_answered_when_the_memory_says_so(book: sqlite3.Connection, tmp_path: Path) -> None:
    book.execute("insert into pattern values ('pat_1', 1, '{}', 30, 0.7, 0.4, 1, 'x')")
    book.execute("insert into watch values ('pat_1', 'exp_1', 'lesson_a', 'x', null)")
    for state, shown in (
        ("open", "RUNNING, the script tests lesson_a"), ("confirmed", "ANSWERED, lesson_a is confirmed"),
    ):  # fmt: skip
        assert shown in line(book, tmp_path, state=state)

    def silent(lesson_id: str) -> None:
        raise DaemonUnavailable("x")

    assert "RUNNING, the script tests lesson_a" in known(book, tmp_path / "vectors.db", by_words, silent, ["What if?"])
    book.execute("update watch set ended = 'refuted'")
    assert "ANSWERED, lesson_a is refuted" in line(book, tmp_path)
    book.execute("update watch set ended = 'replaced or unknown'")
    assert "NEVER TESTED" in line(book, tmp_path)


def test_a_text_is_given_to_the_model_only_once(book: sqlite3.Connection, tmp_path: Path) -> None:
    given: list[Sequence[str]] = []

    def counting(texts: Sequence[str]) -> tuple[str, list[list[float]]]:
        given.append(texts)
        return by_words(texts)

    for _ in range(2):
        ask(book, tmp_path, "What if?", embed=counting)
    assert given == [("What if?",), ["What if? It rises."], ("What if?",), []]
    ask(book, tmp_path, "What if?", embed=lambda texts: ("another model", by_words(texts)[1]))
    with sqlite3.connect(tmp_path / "vectors.db") as conn:
        assert conn.execute("select id, model from vector order by model").fetchall() == [
            ("exp_1", "another model"), ("exp_1", "words"),
        ]  # fmt: skip
    conn.close()


def test_in_a_new_book_every_question_is_new(book: sqlite3.Connection, tmp_path: Path) -> None:
    book.execute("delete from experiment")
    assert ask(book, tmp_path, "What if?") == ["Nothing was tried yet: every question is new."]
