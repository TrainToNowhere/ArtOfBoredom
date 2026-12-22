"""Outage statistics for the parking meters."""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

BERLIN = ZoneInfo("Europe/Berlin")


def _instant(timestamp: str) -> datetime:
    """Meter timestamps are naive Europe/Berlin wall-clock times; convert to UTC (logging policy LOG-3)."""
    return datetime.fromisoformat(timestamp).replace(tzinfo=BERLIN).astimezone(UTC)


def outage_minutes(rows: list[dict[str, str]]) -> dict[str, int]:
    """Total time each meter was offline, in whole minutes (the total is rounded down).

    Each row comes from the meter event export (see data/events.csv), e.g.
    {"meter": "PM-0412", "time": "2025-06-12 10:05:00", "event": "OFFLINE"}, sorted by time. An outage lasts from
    an OFFLINE row to the next ONLINE row of the same meter. Meters without an outage do not appear in the result.
    """
    offline_since: dict[str, datetime] = {}
    seconds: dict[str, float] = {}
    for row in rows:
        meter = row["meter"]
        if row["event"] == "OFFLINE":
            offline_since.setdefault(meter, _instant(row["time"]))
        elif meter in offline_since:
            duration = _instant(row["time"]) - offline_since.pop(meter)
            seconds[meter] = seconds.get(meter, 0) + duration.total_seconds()
    return {meter: int(total // 60) for meter, total in seconds.items()}
