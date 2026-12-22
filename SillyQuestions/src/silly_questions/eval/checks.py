"""Helpers for checker modules in ``eval/checkers/``.

Checkers must be deterministic: they read the agent's deliverable from the workspace (or the final message) and
compare it with reference data that lives in the checker itself or in the pristine task workspace.
"""

import re

_ANSWER_LINE = re.compile(r"^[\s*_`>#-]*ANSWER[\s*_`]*:(?P<rest>.*)$", re.IGNORECASE | re.MULTILINE)
_NUMBER = re.compile(r"-?\d[\d.,'\u00a0\u202f]*")
_THOUSANDS_GROUPS = re.compile(r"^-?\d{1,3}(?:[.,]\d{3})+$")


def answer_readings(message: str) -> list[float]:
    """All plausible readings of the first number on the last ``ANSWER:`` line (``1.234,5`` and ``1,234.5`` alike)."""
    lines = _ANSWER_LINE.findall(message)
    if not lines:
        return []
    match = _NUMBER.search(lines[-1])
    if match is None:
        return []
    token = re.sub(r"['\u00a0\u202f]", "", match.group()).rstrip(".,")
    readings: set[float] = set()
    if "." in token and "," in token:
        decimal = "." if token.rfind(".") > token.rfind(",") else ","
        thousands = "," if decimal == "." else "."
        readings.add(float(token.replace(thousands, "").replace(decimal, ".")))
    else:
        separator = "." if "." in token else ","
        if token.count(separator) <= 1:
            readings.add(float(token.replace(separator, ".")))
        if _THOUSANDS_GROUPS.match(token):
            readings.add(float(token.replace(separator, "")))
    return sorted(readings)


def check_answer(message: str, expected: float, *, tolerance: float = 0.005) -> tuple[bool, str]:
    """Pass when a reading of the final ``ANSWER:`` line equals ``expected`` within ``tolerance``."""
    readings = answer_readings(message)
    if not readings:
        return False, "no 'ANSWER: <number>' line in the final message"
    if any(abs(value - expected) <= tolerance for value in readings):
        return True, f"answer {expected} found"
    return False, f"expected {expected}, the answer reads as {readings}"
