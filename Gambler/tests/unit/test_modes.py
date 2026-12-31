from datetime import timedelta

import pytest

from gambler.modes import DEFAULT, MODES, parse_modes, whose_turn
from tests.conftest import T0


@pytest.mark.parametrize(
    "names",
    ["explorative", "explorative, proven", "proven,balanced,defensive", "explorative,balanced,defensive,proven"],
)
def test_modes_take_turns_and_each_sees_full_and_half_hours_and_midnight(names: str) -> None:
    modes = parse_modes(names)
    turns = [(whose_turn(modes, T0 + timedelta(minutes=30 * i, seconds=5)).name, i % 2) for i in range(48 * 12)]
    each = 48 * 12 // 2 // len(modes)
    assert {turn: turns.count(turn) for turn in turns} == {(mode.name, half): each for mode in modes for half in (0, 1)}
    midnight = [name for name, _ in turns[::48]]
    assert {name: midnight.count(name) for name in midnight} == {mode.name: 12 // len(modes) for mode in modes}


@pytest.mark.parametrize("text", ["", "brave", "proven,proven", "proven,"])
def test_unknown_and_repeated_modes_are_refused(text: str) -> None:
    with pytest.raises(ValueError, match="choose from explorative, balanced, defensive, proven"):
        parse_modes(text)


def test_exploring_is_the_default_and_has_no_limit_but_the_number_of_forecasts() -> None:
    mode = MODES[DEFAULT]
    assert (mode.name, mode.max_forecasts) == ("explorative", 10)
    assert (mode.max_share, mode.min_cash, mode.max_leverage, mode.proven_only) == (None, 0.0, None, False)
    assert "the whole range of risk" in mode.task and "nobody answered yet" in mode.task
