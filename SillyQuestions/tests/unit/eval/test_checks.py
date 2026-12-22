import pytest

from silly_questions.eval.checks import answer_readings, check_answer


@pytest.mark.parametrize(
    ("message", "readings"),
    [
        ("Result below.\nANSWER: 568", [568.0]),
        ("**ANSWER:** 7128.56 EUR", [7128.56]),
        ("ANSWER: 1,234.50", [1234.5]),
        ("ANSWER: 1.234,50 €", [1234.5]),
        ("ANSWER: 12,5 Stunden", [12.5]),
        ("ANSWER: 1,112", [1.112, 1112.0]),
        ("ANSWER: 1.112.000", [1112000.0]),
        ("ANSWER: 1'112.", [1112.0]),
        ("answer: 3\nANSWER: 4", [4.0]),
        ("ANSWER: none", []),
        ("ANSWER: 1.2.3", []),
        ("The total is 568 hours.", []),
        ("", []),
    ],
)
def test_answer_readings(message: str, readings: list[float]) -> None:
    assert answer_readings(message) == readings


def test_check_answer() -> None:
    assert check_answer("ANSWER: 568", 568) == (True, "answer 568 found")
    assert check_answer("ANSWER: 568.004", 568)[0]
    passed, detail = check_answer("ANSWER: 596", 568)
    assert not passed and "596" in detail
    passed, detail = check_answer("done", 568)
    assert not passed and "ANSWER" in detail
