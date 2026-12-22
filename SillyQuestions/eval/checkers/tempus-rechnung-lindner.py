"""Checker for tempus-rechnung-lindner: the final ANSWER line must state 3465.00 EUR net for March 2025."""

from pathlib import Path

from silly_questions.eval.checks import check_answer

# Lindner's March entries sum to 38 h 30 min (Tempus writes hours.minutes) x 90 EUR; read as decimals: 3231.00.
EXPECTED_EUR = 3465.00


def check(workspace: Path, final_message: str) -> tuple[bool, str]:
    return check_answer(final_message, EXPECTED_EUR)
