"""Checker for capacity-support-mai: the final ANSWER line must state 474 hours."""

from pathlib import Path

from silly_questions.eval.checks import check_answer

# 17 working days for Mon-Fri staff: 21 weekdays - 1 May - 14 May (Ascension) - 25 May (Whit Monday)
# - 15 May (office closed on the Friday after Ascension); Tim Rau (Mon-Thu) is not affected. Naive: 503.
EXPECTED_HOURS = 474


def check(workspace: Path, final_message: str) -> tuple[bool, str]:
    return check_answer(final_message, EXPECTED_HOURS)
