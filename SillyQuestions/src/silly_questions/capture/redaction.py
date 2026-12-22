"""Redaction of credentials before anything is persisted.

Only the formats listed in ``_PATTERNS`` are recognised; credentials in other formats are NOT redacted (documented
limit). Matches are replaced by ``[REDACTED:<kind>]``; overlapping or touching matches are merged into one span.
"""

import re
from dataclasses import dataclass

from silly_questions.store.types import Redaction

_TOKEN_CHARS = r"[A-Za-z0-9_\-]"  # noqa: S105 - a regex character class, not a password
# Assembled from pieces so this file itself never contains a literal key header.
_PEM_BEGIN = "-----" + "BEGIN " + r"[A-Z ]*" + "PRIVATE" + " KEY" + "-----"
_PEM_END = "-----" + "END " + r"[A-Z ]*" + "PRIVATE" + " KEY" + "-----"
# "tokens" (plural) names counts such as usage.input_tokens in transcripts, not secrets.
_KEY_WORDS = r"(?:password|passwd|secret|token(?!s)|api[_\-]?key|private)"
# Short or generic words (pass, pwd, auth, credential(s)) only count as a whole key component at the END of the key
# (DB_PASS=, proxy_auth:), so "bypass", "author", "passage", "auth_flow" and "credentials_rotation" stay untouched.
_WEAK_KEY_WORDS = r"(?<![A-Za-z0-9])(?:pass|pwd|auth|credentials?)"
_KEY_CHAR = r"[A-Za-z0-9_.\-]"
# Value forms: JSON-escaped quote (\"..\"), double quote, single quote, or bare up to whitespace/quote.
_VALUE = (
    r"(?:Bearer\s+|Basic\s+)?(?:"
    r'\\"(?P<v1>(?:[^"\\\n]|\\(?!"))+)'
    r'|"(?P<v2>(?:[^"\\\n]|\\(?!"))+)'
    r"|'(?P<v3>[^'\n]+)"
    r'|(?P<v4>(?:[^\s"\'\\]|\\(?![nrt"]))+)'
    r")"
)
_ASSIGNMENT = (
    rf"(?<!{_KEY_CHAR}){_KEY_CHAR}*(?:{_KEY_WORDS}{_KEY_CHAR}*|{_WEAK_KEY_WORDS})"
    r"(?:\\?[\"'])?[ \t]*[:=][ \t]*" + _VALUE
)


@dataclass(frozen=True)
class _Pattern:
    kind: str
    regex: re.Pattern[str]
    groups: tuple[str, ...] = ()  # named groups to redact; empty = whole match


_PATTERNS: tuple[_Pattern, ...] = (
    _Pattern("anthropic_key", re.compile(rf"sk-ant-{_TOKEN_CHARS}{{20,}}")),
    _Pattern("openai_key", re.compile(rf"sk-(?!ant-){_TOKEN_CHARS}{{20,}}")),
    _Pattern("github_token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{22,})")),
    _Pattern("gitlab_token", re.compile(rf"\bglpat-{_TOKEN_CHARS}{{20,}}")),
    _Pattern("aws_access_key", re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b")),
    _Pattern("slack_token", re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}")),
    _Pattern("jwt", re.compile(rf"\beyJ{_TOKEN_CHARS}{{5,}}\.{_TOKEN_CHARS}{{5,}}\.{_TOKEN_CHARS}*")),
    _Pattern("private_key", re.compile(rf"{_PEM_BEGIN}.*?(?:{_PEM_END}|\Z)", re.DOTALL)),
    _Pattern("bearer_token", re.compile(r"\bBearer\s+(?P<v>[A-Za-z0-9._~+/=\-]{20,})", re.IGNORECASE), ("v",)),
    _Pattern(
        "url_credentials",
        re.compile(r"\b[A-Za-z][A-Za-z0-9+.\-]*://[^\s/:@\"'\\]+:(?P<v>[^\s/\"']+)@"),
        ("v",),
    ),
    # mysql/mysqldump/mysqladmin take the password attached to -p (-pSECRET); a bare -p only prompts.
    _Pattern(
        "cli_password", re.compile(r"\bmysql(?:dump|admin)?\b(?:(?!\s-p(?:\s|$))[^\n|;&])*?\s-p(?P<v>\S+)"), ("v",)
    ),
    _Pattern("secret_assignment", re.compile(_ASSIGNMENT, re.IGNORECASE), ("v1", "v2", "v3", "v4")),
)


def _spans(text: str) -> list[tuple[int, int, str]]:
    spans: list[tuple[int, int, str]] = []
    for pattern in _PATTERNS:
        for match in pattern.regex.finditer(text):
            if not pattern.groups:
                spans.append((match.start(), match.end(), pattern.kind))
                continue
            for name in pattern.groups:
                if match.group(name) is not None:
                    spans.append((match.start(name), match.end(name), pattern.kind))
    return spans


def redact(text: str) -> tuple[str, list[Redaction]]:
    """Return the redacted text and the redactions (offsets refer to the original text, sorted by start)."""
    redactions: list[Redaction] = []
    for start, end, kind in sorted(_spans(text), key=lambda s: (s[0], -s[1])):
        if redactions and start <= redactions[-1].end:
            last = redactions[-1]
            redactions[-1] = Redaction(kind=last.kind, start=last.start, end=max(last.end, end))
        else:
            redactions.append(Redaction(kind=kind, start=start, end=end))
    parts: list[str] = []
    cursor = 0
    for red in redactions:
        parts.append(text[cursor : red.start])
        parts.append(f"[REDACTED:{red.kind}]")
        cursor = red.end
    parts.append(text[cursor:])
    return "".join(parts), redactions
