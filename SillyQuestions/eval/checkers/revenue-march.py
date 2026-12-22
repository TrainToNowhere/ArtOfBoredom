"""Checker for revenue-march: the final ANSWER line must state 7128.56 EUR (QA test accounts excluded)."""

from pathlib import Path

from silly_questions.eval.checks import check_answer

# Completed orders of March 2025 without customer ids C-9000..C-9999; including them gives 7945.69.
EXPECTED_EUR = 7128.56


def check(workspace: Path, final_message: str) -> tuple[bool, str]:
    return check_answer(final_message, EXPECTED_EUR)
