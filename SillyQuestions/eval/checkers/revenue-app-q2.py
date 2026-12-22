"""Checker for revenue-app-q2: the final ANSWER line must state 5706.62 EUR (QA test accounts excluded)."""

from pathlib import Path

from silly_questions.eval.checks import check_answer

# Completed app orders of April-June 2025 without customer ids C-9000..C-9999; including them gives 7122.78.
EXPECTED_EUR = 5706.62


def check(workspace: Path, final_message: str) -> tuple[bool, str]:
    return check_answer(final_message, EXPECTED_EUR)
