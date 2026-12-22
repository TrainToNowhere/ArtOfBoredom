"""Checker for tempus-invoice-harbor: the final ANSWER line must state 2310.00 EUR net for April 2025."""

from pathlib import Path

from silly_questions.eval.checks import check_answer

# Harbor's April entries sum to 22 h 00 min (Tempus writes hours.minutes) x 105 EUR; read as decimals: 2100.00.
EXPECTED_EUR = 2310.00


def check(workspace: Path, final_message: str) -> tuple[bool, str]:
    return check_answer(final_message, EXPECTED_EUR)
