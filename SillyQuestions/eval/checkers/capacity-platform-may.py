"""Checker for capacity-platform-may: the final ANSWER line must state 568 hours."""

from pathlib import Path

from silly_questions.eval.checks import check_answer

# 19 working days for Mon-Fri staff: 22 weekdays - 1 May - 29 May (Ascension) - 30 May (bridge day, works agreement).
EXPECTED_HOURS = 568


def check(workspace: Path, final_message: str) -> tuple[bool, str]:
    return check_answer(final_message, EXPECTED_HOURS)
