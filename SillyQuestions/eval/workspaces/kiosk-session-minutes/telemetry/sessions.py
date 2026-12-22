"""Usage sessions of the ticket kiosks."""


def session_minutes(lines: list[str]) -> dict[str, int]:
    """Total session time per kiosk in whole minutes (the total is rounded down).

    Each line is a kiosk log line "<timestamp> <kiosk id> START|STOP", e.g. "2025-03-14 08:02:11 K-07 START", in
    file order. A session runs from a START to the next STOP of the same kiosk. Kiosks without a session do not
    appear in the result.
    """
    raise NotImplementedError
