"""Text normalisation helpers."""

import re
import string

_WHITESPACE = re.compile(r"\s+")
_EDGE = string.punctuation + string.whitespace


def excerpt(text: str, max_chars: int) -> str:
    """``text`` on one line, cut after a whole word (if there is one) to at most ``max_chars`` and marked with ``…``."""
    line = _WHITESPACE.sub(" ", text).strip()
    if len(line) <= max_chars:
        return line
    cut = line[: max_chars - 1]
    if line[len(cut)] != " " and " " in cut:
        cut = cut[: cut.rindex(" ")]
    return f"{cut.rstrip()}…"


def normalize_phrasing(text: str) -> str:
    """Lower-case, collapse whitespace, strip leading and trailing punctuation and whitespace."""
    return _WHITESPACE.sub(" ", text.lower()).strip(_EDGE)
