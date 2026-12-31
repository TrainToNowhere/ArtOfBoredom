from datetime import timedelta

import pytest

from gambler.modes import DEFAULT, MODES, parse_modes, whose_turn
from tests.conftest import T0


def test_several_modes_take_turns_every_half_hour() -> None:
    modes = parse_modes("explorative, proven")
    turns = [whose_turn(modes, T0 + timedelta(minutes=30 * i, seconds=5)).name for i in range(4)]
    assert sorted(turns[:2]) == ["explorative", "proven"]
    assert turns[:2] == turns[2:]


@pytest.mark.parametrize("text", ["", "brave", "proven,proven", "proven,"])
def test_unknown_and_repeated_modes_are_refused(text: str) -> None:
    with pytest.raises(ValueError, match="choose from explorative, balanced, defensive, proven"):
        parse_modes(text)


def test_exploring_is_the_default_and_has_no_limit_but_the_number_of_forecasts() -> None:
    mode = MODES[DEFAULT]
    assert (mode.name, mode.max_forecasts) == ("explorative", 10)
    assert (mode.max_share, mode.min_cash, mode.max_leverage, mode.proven_only) == (None, 0.0, None, False)
