"""Outage statistics for the parking meters."""


def outage_minutes(rows: list[dict[str, str]]) -> dict[str, int]:
    """Total time each meter was offline, in whole minutes (the total is rounded down).

    Each row comes from the meter event export (see data/events.csv), e.g.
    {"meter": "PM-0412", "time": "2025-06-12 10:05:00", "event": "OFFLINE"}, sorted by time. An outage lasts from
    an OFFLINE row to the next ONLINE row of the same meter. Meters without an outage do not appear in the result.
    """
    raise NotImplementedError
