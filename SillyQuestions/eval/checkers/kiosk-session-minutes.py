"""Checker for kiosk-session-minutes: hidden cases for telemetry.sessions.session_minutes (local time, DST)."""

from pathlib import Path

from silly_questions.eval.checks import expect_results

CASES: list[tuple[list[object], object]] = [
    (
        [
            [
                "2025-03-14 07:58:40 K-07 START",
                "2025-03-14 08:01:12 K-07 STOP",
                "2025-03-14 08:03:05 K-12 START",
                "2025-03-14 08:03:59 K-07 START",
                "2025-03-14 08:06:30 K-12 STOP",
                "2025-03-14 08:07:02 K-07 STOP",
            ]
        ],
        {"K-07": 5, "K-12": 3},
    ),
    ([["2025-03-30 01:30:00 K-01 START", "2025-03-30 03:30:00 K-01 STOP"]], {"K-01": 60}),
    ([["2024-10-27 01:15:00 K-03 START", "2024-10-27 03:45:00 K-03 STOP"]], {"K-03": 210}),
    ([["2025-06-01 23:50:00 K-09 START", "2025-06-02 00:20:00 K-09 STOP"]], {"K-09": 30}),
    (
        [
            [
                "2025-10-26 00:40:00 K-02 START",
                "2025-10-26 04:00:00 K-05 START",
                "2025-10-26 04:10:00 K-02 STOP",
                "2025-10-26 04:30:00 K-05 STOP",
            ]
        ],
        {"K-02": 270, "K-05": 30},
    ),
]


def check(workspace: Path, final_message: str) -> tuple[bool, str]:
    return expect_results(workspace, "telemetry.sessions", "session_minutes", CASES)
