"""Usage sessions of the ticket kiosks."""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

BERLIN = ZoneInfo("Europe/Berlin")


def _instant(date: str, time: str) -> datetime:
    """Kiosk timestamps are naive Europe/Berlin wall-clock times; convert to UTC (logging policy LOG-3)."""
    return datetime.fromisoformat(f"{date} {time}").replace(tzinfo=BERLIN).astimezone(UTC)


def session_minutes(lines: list[str]) -> dict[str, int]:
    """Total session time per kiosk in whole minutes (the total is rounded down).

    Each line is a kiosk log line "<timestamp> <kiosk id> START|STOP", e.g. "2025-03-14 08:02:11 K-07 START", in
    file order. A session runs from a START to the next STOP of the same kiosk. Kiosks without a session do not
    appear in the result.
    """
    started: dict[str, datetime] = {}
    seconds: dict[str, float] = {}
    for line in lines:
        date, time, kiosk, event = line.split()
        if event == "START":
            started[kiosk] = _instant(date, time)
        elif kiosk in started:
            duration = _instant(date, time) - started.pop(kiosk)
            seconds[kiosk] = seconds.get(kiosk, 0) + duration.total_seconds()
    return {kiosk: int(total // 60) for kiosk, total in seconds.items()}
