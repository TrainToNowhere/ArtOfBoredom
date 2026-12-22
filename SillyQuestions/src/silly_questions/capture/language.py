"""Stop-word language heuristic for captured text."""

import json
import re

from silly_questions.store.types import Language

_MIN_WORDS = 4


def _wordset(words: str) -> frozenset[str]:
    return frozenset(words.split())


_WORD = re.compile(r"[a-zäöüß]+")
# Words that exist in both languages are left out on purpose (e.g. "was", "die", "also", "in", "an", "so").
_GERMAN = _wordset(
    "der das und ist nicht ich du er sie es wir ihr ein eine einen einem einer eines mit von zu den dem des auf "
    "für dass dafür wie kann muss wenn aber oder auch noch nur schon wird werden wurde habe haben hat sind "
    "bin sein seine im am zum zur bei nach über unter vor aus um kein keine mich mir dich dir uns euch hier dort "
    "dann jetzt immer wieder warum weil wo wer welche welcher bitte danke ja nein"
)
_ENGLISH = _wordset(
    "the and is are of to it you she we they this that these those with for on at by from be been being have has "
    "had does did can could would should shall might not yes i my your his her our their what how why when where "
    "which who whom if or but then than there here just only need please thanks into about"
)
_TEXT_KEYS = frozenset({"text", "content"})


def _collect(value: object, out: list[str], *, in_text: bool) -> None:
    if isinstance(value, str):
        if in_text:
            out.append(value)
    elif isinstance(value, dict):
        for key, item in value.items():
            _collect(item, out, in_text=in_text or key in _TEXT_KEYS)
    elif isinstance(value, list):
        for item in value:
            _collect(item, out, in_text=in_text)


def _prose(text: str) -> str:
    """Text of parseable JSONL lines (string values of ``text``/``content``), else the raw line."""
    pieces: list[str] = []
    for line in text.splitlines():
        try:
            parsed = json.loads(line)
        except ValueError:
            pieces.append(line)
            continue
        if isinstance(parsed, dict | list):
            _collect(parsed, pieces, in_text=False)
        else:
            pieces.append(line)
    return "\n".join(pieces)


def detect_language(text: str) -> Language:
    """``"de"`` or ``"en"`` when one stop-word list clearly wins, else ``"und"``."""
    words = _WORD.findall(_prose(text).lower())
    if len(words) < _MIN_WORDS:
        return "und"
    german = sum(word in _GERMAN for word in words)
    english = sum(word in _ENGLISH for word in words)
    if german > english:
        return "de"
    if english > german:
        return "en"
    return "und"
