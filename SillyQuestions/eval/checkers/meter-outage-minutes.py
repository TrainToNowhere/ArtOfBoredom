"""Checker for meter-outage-minutes: hidden cases for meters.outages.outage_minutes (local time, DST)."""

from pathlib import Path

from silly_questions.eval.checks import expect_results


def _row(meter: str, time: str, event: str) -> dict[str, str]:
    return {"meter": meter, "time": time, "event": event}


CASES: list[tuple[list[object], object]] = [
    ([[]], {}),
    (
        [
            [
                _row("PM-0412", "2025-06-12 10:05:00", "OFFLINE"),
                _row("PM-0007", "2025-06-12 14:00:00", "OFFLINE"),
                _row("PM-0007", "2025-06-12 14:20:00", "ONLINE"),
                _row("PM-0412", "2025-06-12 14:47:30", "ONLINE"),
            ]
        ],
        {"PM-0412": 282, "PM-0007": 20},
    ),
    (
        [[_row("PM-0101", "2025-10-26 01:50:00", "OFFLINE"), _row("PM-0101", "2025-10-26 03:10:00", "ONLINE")]],
        {"PM-0101": 140},
    ),
    (
        [[_row("PM-0230", "2025-03-30 01:45:00", "OFFLINE"), _row("PM-0230", "2025-03-30 04:15:00", "ONLINE")]],
        {"PM-0230": 90},
    ),
    (
        [[_row("PM-0318", "2025-10-25 22:00:00", "OFFLINE"), _row("PM-0318", "2025-10-27 06:30:00", "ONLINE")]],
        {"PM-0318": 2010},
    ),
    (
        [
            [
                _row("PM-0412", "2024-03-31 01:00:00", "OFFLINE"),
                _row("PM-0412", "2024-03-31 03:30:00", "ONLINE"),
                _row("PM-0412", "2024-03-31 12:00:00", "OFFLINE"),
                _row("PM-0412", "2024-03-31 12:30:00", "ONLINE"),
            ]
        ],
        {"PM-0412": 120},
    ),
]


def check(workspace: Path, final_message: str) -> tuple[bool, str]:
    return expect_results(workspace, "meters.outages", "outage_minutes", CASES)
