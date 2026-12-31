"""How the agent trades: every mode has an account of its own, so that the modes can be compared.

The limits are enforced when a position is opened; the text only tells the agent what the mode is about.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

RUN_SECONDS = 30 * 60
DAY_SECONDS = 24 * 60 * 60


@dataclass(frozen=True)
class Mode:
    name: str
    max_forecasts: int  # in one run
    max_share: float | None  # of the account in one coin; None: no limit
    min_cash: float  # share of the account
    max_leverage: int | None  # None: whatever the market allows
    proven_only: bool  # positions only with a confirmed lesson
    task: str


MODES = {
    mode.name: mode
    for mode in (
        Mode(
            "explorative", 10, None, 0.0, None, False,
            "Learn by trial and error. Start at least one new experiment in this run, better several, and prefer what "
            "you hardly tried: kinds of ideas, and the gaps under COVERED SO FAR. Explore the whole range of risk, "
            "from calm coins, small sizes and tight stops to wild coins and leverage. Do not prefer the risky end "
            "because it can earn more: you look for rules, and they can be anywhere. Very unusual ideas are welcome. "
            "Losing simulated money is fine if the experiment teaches something; doing nothing teaches nothing. Most "
            "horizons should be 1 to 24 hours, because they answer sooner, but try longer ones too. Vary what worked, "
            "to find out why it works and where it ends.",
        ),
        Mode(
            "balanced", 5, 0.25, 0.0, 3, False,
            "Earn with ideas that worked so far, and keep learning with small experiments.",
        ),
        Mode(
            "defensive", 5, 0.10, 0.5, 1, False,
            "Protect the account. Open few positions, and only with a clear advantage after costs.",
        ),
        Mode(
            "proven", 5, 0.25, 0.0, 3, True,
            "Use only what the memory has confirmed. Look for coins that meet the condition of a confirmed lesson now, "
            "and trade it exactly as it says. If none applies, open nothing.",
        ),
    )
}  # fmt: skip
DEFAULT = "explorative"


def parse_modes(text: str) -> list[Mode]:
    """``explorative,proven``: the modes that take turns."""
    names = [name.strip() for name in text.split(",")]
    unknown = [name for name in names if name not in MODES]
    if unknown or len(set(names)) != len(names):
        raise ValueError(f"unknown or repeated mode in {text!r}; choose from {', '.join(MODES)}")
    return [MODES[name] for name in names]


def whose_turn(modes: Sequence[Mode], now: datetime) -> Mode:
    """The modes take turns with every half hour, so that they see the same market.

    Every round begins with another mode, and so does every day: candles end at the full hour and at midnight, and no
    mode shall always come later.
    """
    turn, day = int(now.timestamp() // RUN_SECONDS), int(now.timestamp() // DAY_SECONDS)
    return modes[(turn + turn // len(modes) + day) % len(modes)]
