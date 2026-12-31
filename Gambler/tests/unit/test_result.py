import pytest

from gambler.result import Score, score


def test_a_perfect_and_a_wrong_forecaster() -> None:
    result = score([(1.0, 0.5, True), (0.0, 0.5, True)])
    assert (result.forecasts, result.agent, result.base_rate) == (2, 0.5, 0.25)


def test_saying_the_base_rate_gives_no_advantage() -> None:
    result = score([(0.3, 0.3, True), (0.7, 0.7, False)])
    assert result.agent == pytest.approx(result.base_rate)


def test_without_forecasts_there_is_no_score() -> None:
    assert score([]) == Score(0, 0.0, 0.0)
