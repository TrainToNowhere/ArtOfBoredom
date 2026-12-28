"""Compact rendering of a raw capture for reading as evidence. The stored capture itself is never changed.

About 70 % of a captured transcript's characters are no evidence: metadata of every line, ``toolUseResult`` (a second
copy of the tool result) and signatures of thinking blocks. The rendering keeps one JSON object per message part:

- ``{"role", "text"}``: text of the user or the assistant. For the user, ``origin`` says who wrote it as far as Claude
  Code tells (``human`` only for real user input; ``unknown`` otherwise), and ``meta`` marks injected text.
- ``{"tool_use", "input"}`` and ``{"tool_result", "tool", "is_error"}``: a call and its result (``tool`` only if the
  call is in the same capture, ``is_error`` only if true).
- ``{"system"}`` and ``{"summary"}``: text of such entries.

The output stays JSON on purpose: line breaks inside a text are escaped, so a tool result cannot imitate an entry of
the user. A line that is no JSON object, has no ``type`` or an unexpected shape becomes ``{"unparsed": <line>}``. A stop
snapshot (plain text, the last message of the assistant) becomes one ``{"role", "text"}`` line.
"""

import json
import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from silly_questions.capture.transcript import compact_json
from silly_questions.store.types import RawKind

CUT = " […] "  # marks what a search result leaves out
_NO_EVIDENCE = frozenset({"thinking", "redacted_thinking"})
_METADATA = frozenset({"role", "origin", "tool"})  # not searched: "human" would match every prompt
# Shortening of the strings in a search result.
_FULL_CHARS = 400  # up to this length a string stays as it is
_EDGE_CHARS = 150  # shown at the start and at the end
_CONTEXT_CHARS = 150  # shown before and after a match
_MATCHES_SHOWN = 3  # the last ones
_ENTRY_CHARS = 3000  # a longer entry loses its middle; its end shows how a check ended and whether it failed


@dataclass(frozen=True)
class _Line:
    fields: Mapping[str, Any]
    tool_use_id: str | None = None  # shared by a call and its result

    @property
    def text(self) -> str:
        return compact_json(self.fields) + "\n"

    @property
    def can_prove(self) -> bool:
        """Only results and what the user really wrote can prove something; all else is a claim or injected text.

        The result of another agent is a claim too: it reports on a check instead of being its output.
        """
        if "tool_result" in self.fields:
            return self.fields.get("tool") != "Agent"
        return self.fields.get("origin") == "human"

    @property
    def searchable(self) -> list[Any]:
        return [value for name, value in self.fields.items() if name not in _METADATA]


@dataclass(frozen=True)
class Hit:
    """One entry found by a search: a text, or a tool call with its result."""

    offset: int  # of the entry in the capture as ``render_evidence`` returns it
    content: str  # the entry's JSON lines; long strings are shortened to their start, the matches and their end
    strength: int  # 2: the text is in a result or typed by the user, 1: the entry has one of those, 0: only a claim


def render_evidence(kind: RawKind, content: str) -> str:
    """The capture as compact JSON lines."""
    return "".join(line.text for line in _lines(kind, content))


def find_evidence(kind: RawKind, content: str, texts: Sequence[str]) -> list[list[Hit]]:
    """For each text the entries that contain it (case-insensitive), in the order of the capture.

    A call and its result are one entry, since the command alone proves nothing. Long strings are shortened because a
    common word otherwise returns whole file listings, in which the match itself is hard to reach.
    """
    entries = _entries(_lines(kind, content))
    patterns = [re.compile(re.escape(text), re.IGNORECASE) for text in texts]
    return [[hit for offset, lines in entries if (hit := _hit(offset, lines, p)) is not None] for p in patterns]


def page_end(text: str, start: int, size: int) -> int:
    """Where a page of at most ``size`` characters ends: after a whole line, or inside a line longer than the page."""
    end = start + size
    if end >= len(text):
        return len(text)
    line_end = text.rfind("\n", start, end) + 1
    return line_end or end


def _lines(kind: RawKind, content: str) -> list[_Line]:
    if kind == "transcript":
        return list(_TranscriptRenderer().lines(content))
    return [_Line({"role": "assistant", "text": content})]


def _entries(lines: list[_Line]) -> list[tuple[int, list[_Line]]]:
    """The lines with the offset of the first one; a tool call and its result are together."""
    entries: list[tuple[int, list[_Line]]] = []
    calls: dict[str, list[_Line]] = {}
    offset = 0
    for line in lines:
        if line.tool_use_id is not None and line.tool_use_id in calls:
            calls[line.tool_use_id].append(line)
        else:
            entry = [line]
            entries.append((offset, entry))
            if line.tool_use_id is not None:
                calls[line.tool_use_id] = entry
        offset += len(line.text)
    return entries


def _hit(offset: int, lines: list[_Line], pattern: re.Pattern[str]) -> Hit | None:
    matching = [line for line in lines if any(pattern.search(text) for text in _strings(line.searchable))]
    if not matching:
        return None
    proving = [line for line in lines if line.can_prove]
    strength = 2 if any(line in matching for line in proving) else 1 if proving else 0
    content = "".join(compact_json(_shortened(line.fields, pattern)) + "\n" for line in lines)
    if len(content) > _ENTRY_CHARS:
        half = _ENTRY_CHARS // 2
        content = content[:half] + CUT + content[-half:]
    return Hit(offset, content, strength)


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, Mapping):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def _shortened(value: Any, pattern: re.Pattern[str]) -> Any:
    """The same structure with every long string cut down by ``_excerpt``."""
    if isinstance(value, str):
        return _excerpt(value, pattern)
    if isinstance(value, Mapping):
        return {key: _shortened(item, pattern) for key, item in value.items()}
    if isinstance(value, list):
        return [_shortened(item, pattern) for item in value]
    return value


def _excerpt(text: str, pattern: re.Pattern[str]) -> str:
    """Start, last matches and end of a long text (the end, because checks print their summary there)."""
    if len(text) <= _FULL_CHARS:
        return text
    matches = list(pattern.finditer(text))[-_MATCHES_SHOWN:]
    spans = [
        (0, _EDGE_CHARS),
        *((max(m.start() - _CONTEXT_CHARS, 0), m.end() + _CONTEXT_CHARS) for m in matches),
        (len(text) - _EDGE_CHARS, len(text)),
    ]
    parts: list[str] = []
    shown = 0  # everything before this position is shown or marked as cut
    for start, end in spans:
        if start > shown:
            parts.append(CUT)
        parts.append(text[max(start, shown) : end])
        shown = max(shown, end)
    return "".join(parts)


class _TranscriptRenderer:
    def __init__(self) -> None:
        self._tools: dict[str, str] = {}  # tool use id -> tool name

    def lines(self, content: str) -> Iterator[_Line]:
        for line in content.split("\n"):  # not splitlines(): JSON strings may hold other separators such as U+2028
            if not line.strip():
                continue
            try:
                rendered = self._entry(json.loads(line))
            except (ValueError, TypeError, KeyError, AttributeError):  # no JSON or an unexpected shape
                rendered = [_Line({"unparsed": line})]
            yield from rendered

    def _entry(self, entry: Mapping[str, Any]) -> list[_Line]:
        kind = entry["type"]
        if kind == "summary":
            return [_Line({"summary": entry["summary"]})]
        if kind == "system":
            return [_Line({"system": entry["content"]})] if entry.get("content") else []
        content = entry["message"]["content"]
        blocks = [{"type": "text", "text": content}] if isinstance(content, str) else content
        return [self._block(entry, block) for block in blocks if block["type"] not in _NO_EVIDENCE]

    def _block(self, entry: Mapping[str, Any], block: Mapping[str, Any]) -> _Line:
        kind = block["type"]
        if kind == "text":
            return _Line({**_author(entry), "text": block["text"]})
        if kind == "tool_use":
            self._tools[block["id"]] = block["name"]
            return _Line({"tool_use": block["name"], "input": block["input"]}, block["id"])
        if kind == "tool_result":
            return _Line(self._result(block), block["tool_use_id"])
        return _Line({**_author(entry), "omitted": kind})

    def _result(self, block: Mapping[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = {"tool_result": _result_text(block.get("content"))}
        if block["tool_use_id"] in self._tools:
            result["tool"] = self._tools[block["tool_use_id"]]
        if block.get("is_error") is True:
            result["is_error"] = True
        return result


def _author(entry: Mapping[str, Any]) -> dict[str, Any]:
    if entry["type"] != "user":
        return {"role": entry["type"]}
    author: dict[str, Any] = {"role": "user", "origin": (entry.get("origin") or {}).get("kind", "unknown")}
    if entry.get("isMeta") is True:
        author["meta"] = True
    return author


def _result_text(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    return "\n".join(part["text"] if part["type"] == "text" else f"[{part['type']}]" for part in content)
