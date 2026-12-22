"""Text normalisation helpers."""

import re
import string

_WHITESPACE = re.compile(r"\s+")
_EDGE = string.punctuation + string.whitespace


def normalize_phrasing(text: str) -> str:
    """Lower-case, collapse whitespace, strip leading and trailing punctuation and whitespace."""
    return _WHITESPACE.sub(" ", text.lower()).strip(_EDGE)
