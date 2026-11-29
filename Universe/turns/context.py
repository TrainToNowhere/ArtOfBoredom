"""The context window: measure it, report it to the model, compact it.

The runtime never lets the window fill silently. Before every request it
measures the rendered prompt (system + summary + messages + tool schemas),
calibrates that estimate against the provider's last `usage` numbers, and
appends a one-line context report to the system prompt. At the configured
watermarks the report changes from information to instruction: first "plan your
steps", then "wrap up", then the runtime starts folding old turns into a
summary.

Compaction keeps the base system prompt, the summary, the most recent
turns, and the last user request. A cut never separates an assistant's tool
calls from their results.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .config import Settings
from .tokens import (
    Calibration,
    clip_text,
    estimate_message,
    estimate_messages,
    estimate_text,
    estimate_tools,
    human_tokens,
)

SUMMARY_PREFIX = "[Earlier conversation — compacted summary]"


@dataclass
class Conversation:
    """The durable part of a session: base prompt, summary, live messages."""

    system: str
    summary: str = ""
    messages: list[dict[str, Any]] = field(default_factory=list)

    def rendered(self, notice: str = "") -> list[dict[str, Any]]:
        """The exact message list that would be sent to the model."""
        system = self.system.strip()
        if notice:
            system = f"{system}\n\n---\n{notice}" if system else notice
        rendered = [{"role": "system", "content": system}]
        if self.summary:
            rendered.append(
                {"role": "system", "content": f"{SUMMARY_PREFIX}\n{self.summary}"}
            )
        rendered.extend(_clean(message) for message in self.messages)
        return rendered

    def append(self, message: dict[str, Any]) -> None:
        self.messages.append(message)

    def clear(self) -> None:
        self.messages.clear()
        self.summary = ""


@dataclass
class ContextStatus:
    window: int
    usable: int
    used: int
    raw_used: int
    messages: int
    has_summary: bool
    fraction: float
    level: str
    calibration: float

    @property
    def remaining(self) -> int:
        return max(0, self.usable - self.used)

    def line(self) -> str:
        return (
            f"context {self.fraction:.0%} · "
            f"{human_tokens(self.used)}/{human_tokens(self.usable)} · "
            f"{human_tokens(self.remaining)} free · {self.messages} msg"
        )

    def detail(self) -> str:
        summary = " + summary" if self.has_summary else ""
        return (
            f"window      {self.window:,} tokens\n"
            f"usable      {self.usable:,} tokens for the prompt "
            f"({self.window - self.usable:,} reserved for the reply)\n"
            f"used        ~{self.used:,} tokens ({self.fraction:.0%}) — estimate, "
            f"calibrated ×{self.calibration:.2f}\n"
            f"free        {self.remaining:,} tokens\n"
            f"messages    {self.messages}{summary}\n"
            f"level       {self.level}"
        )


@dataclass
class Prepared:
    messages: list[dict[str, Any]]
    status: ContextStatus
    notice: str
    events: list[dict[str, Any]] = field(default_factory=list)


class ContextManager:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.calibration = Calibration()

    # ------------------------------------------------------------- measuring

    def assess(
        self, conversation: Conversation, tools: list[dict] | None = None
    ) -> tuple[ContextStatus, str]:
        """Measure, build the report to the model, re-measure with that report."""
        notice = ""
        status = self._status(conversation, tools, notice)
        for _ in range(3):
            candidate = self.notice(status)
            if candidate == notice:
                break
            notice = candidate
            status = self._status(conversation, tools, notice)
        return status, notice

    def _status(
        self, conversation: Conversation, tools: list[dict] | None, notice: str
    ) -> ContextStatus:
        rendered = conversation.rendered(notice)
        raw = estimate_messages(rendered) + estimate_tools(tools)
        used = self.calibration.apply(raw)
        fraction = used / self.settings.usable
        return ContextStatus(
            window=self.settings.context_window,
            usable=self.settings.usable,
            used=used,
            raw_used=raw,
            messages=len(conversation.messages),
            has_summary=bool(conversation.summary),
            fraction=fraction,
            level=self._level(fraction),
            calibration=self.calibration.ratio,
        )

    def _level(self, fraction: float) -> str:
        if fraction >= 1.0:
            return "full"
        if fraction >= self.settings.compact_at:
            return "critical"
        if fraction >= self.settings.warn_at:
            return "warn"
        if fraction >= self.settings.notify_at:
            return "notice"
        return "ok"

    def notice(self, status: ContextStatus) -> str:
        """What the model is told about its own window, every turn."""
        head = (
            f"Context: {status.fraction:.0%} used "
            f"(~{human_tokens(status.used)} of {human_tokens(status.usable)} usable tokens); "
            f"~{human_tokens(status.remaining)} tokens of room remain."
        )
        if status.level == "ok":
            return head + " The runtime is managing the window for you."
        if status.level == "notice":
            return head + (
                " Plan your remaining steps. Older turns will be summarized "
                "automatically when the window nears its limit."
            )
        if status.level == "warn":
            return head + (
                " You are approaching the limit: wrap up the current thought, "
                "avoid large tool outputs, and put anything that must survive "
                "into your reply. Older turns are about to be summarized."
            )
        if status.level == "critical":
            return head + (
                " The window is nearly full and the runtime is compacting older "
                "turns now. Do not start new work; repeat essential details in "
                "your reply so they survive the summary."
            )
        return head + (
            " The window is over budget. The runtime is now cutting the oldest "
            "material; answer with the essentials only."
        )

    # -------------------------------------------------------------- preparing

    def prepare(
        self,
        conversation: Conversation,
        client: Any = None,
        tools: list[dict] | None = None,
        force_compact: bool = False,
    ) -> Prepared:
        """Compact if needed, then return exactly what will be sent."""
        status, notice = self.assess(conversation, tools)
        events: list[dict[str, Any]] = []
        if status.level in ("critical", "full") or force_compact:
            events = self.compact(conversation, client, tools, force=force_compact)
            status, notice = self.assess(conversation, tools)
        return Prepared(
            messages=conversation.rendered(notice),
            status=status,
            notice=notice,
            events=events,
        )

    # ------------------------------------------------------------- compaction

    def compact(
        self,
        conversation: Conversation,
        client: Any = None,
        tools: list[dict] | None = None,
        force: bool = False,
    ) -> list[dict[str, Any]]:
        """Fold old turns into the summary until the window has room again."""
        events: list[dict[str, Any]] = []
        target = 0.5 if force else max(0.45, self.settings.compact_at - 0.05)
        first = True
        for _ in range(4):
            status = self._status(conversation, tools, "")
            if status.fraction <= target and not (force and first):
                break
            first = False

            span_start, span_end = _compaction_span(
                conversation.messages, self.settings.keep_recent
            )
            if span_end <= span_start:
                may_truncate = not force or status.fraction >= self.settings.compact_at
                if not may_truncate:
                    break
                if not self._truncate_largest(conversation):
                    break
                events.append(
                    {
                        "event": "truncate",
                        "used_before": status.used,
                        "used_after": self._status(conversation, tools, "").used,
                    }
                )
                continue

            span = conversation.messages[span_start:span_end]
            before = status.used
            summary = self.summarize(span, conversation.summary, client)
            conversation.summary = summary
            del conversation.messages[span_start:span_end]
            after = self._status(conversation, tools, "").used
            event = {
                "event": "compaction",
                "dropped": span_end - span_start,
                "from": span_start,
                "to": span_end,
                "kept": len(conversation.messages),
                "used_before": before,
                "used_after": after,
                "summary_tokens": estimate_text(summary),
            }
            events.append(event)
            if after >= before:
                # The summary is bigger than what it replaced; do not loop forever.
                break
        # Hard safety: never leave the prompt over the window itself.
        for _ in range(20):
            status = self._status(conversation, tools, "")
            if status.fraction < 1.0:
                break
            if not self._truncate_largest(conversation):
                break
            events.append(
                {
                    "event": "truncate",
                    "used_before": status.used,
                    "used_after": self._status(conversation, tools, "").used,
                }
            )
        return events

    def summarize(self, span: list[dict[str, Any]], existing: str, client: Any) -> str:
        """Fold `span` into the running summary. Falls back to local notes."""
        transcript = render_span(span, max(512, self.settings.usable // 2))
        if client is None:
            return self._fallback_summary(span, existing)
        prompt = (
            "Compact the earlier part of a conversation into a short summary for "
            "the same conversation's future context. Keep decisions, facts, file "
            "paths, commands and their relevant results, open tasks, and mistakes "
            "to avoid. Drop pleasantries and raw output that is no longer needed. "
            "Write terse bullets in the language of the conversation. Do not "
            "answer the last user message; do not continue the conversation.\n\n"
            f"Existing summary (may be empty):\n{existing or '(none)'}\n\n"
            f"Conversation to fold in:\n{transcript}"
        )
        try:
            response = client.chat(
                [
                    {
                        "role": "system",
                        "content": "You compress conversations without losing what matters.",
                    },
                    {"role": "user", "content": prompt},
                ],
                tools=None,
                stream=False,
                max_tokens=self.settings.summary_tokens,
                temperature=0.2,
            )
            summary = (response.content or "").strip()
            if not summary:
                raise ValueError("empty summary")
        except Exception:
            return self._fallback_summary(span, existing)
        return clip_text(summary, self.settings.summary_tokens * 2)

    def _fallback_summary(self, span: list[dict[str, Any]], existing: str) -> str:
        lines: list[str] = []
        for message in span:
            text = _message_text(message)
            if text.strip():
                lines.append(f"- {message.get('role', '?')}: {clip_text(text.strip(), 60)}")
            elif message.get("tool_calls"):
                names = ", ".join(
                    str((call.get("function") or {}).get("name", "?"))
                    for call in message["tool_calls"]
                )
                lines.append(f"- assistant called tools: {names}")
        body = "(Local summary — the model summarizer was unavailable.)"
        if lines:
            body += "\n" + "\n".join(lines[-40:])
        merged = f"{existing}\n\n{body}" if existing else body
        return clip_text(merged, self.settings.summary_tokens * 2)

    def _truncate_largest(self, conversation: Conversation) -> bool:
        """Last resort: halve the largest text message inside the live turns."""
        messages = conversation.messages
        last_user = _last_user_index(messages)
        candidates = [
            (index, message)
            for index, message in enumerate(messages)
            if isinstance(message.get("content"), str)
            and estimate_text(message["content"]) > 400
            and index != last_user
        ]
        if not candidates:
            candidates = [
                (index, message)
                for index, message in enumerate(messages)
                if isinstance(message.get("content"), str)
                and estimate_text(message["content"]) > 400
            ]
        if not candidates:
            return False
        _, message = max(candidates, key=lambda pair: estimate_text(pair[1]["content"]))
        tokens = estimate_text(message["content"])
        message["content"] = clip_text(message["content"], max(200, tokens // 2))
        return True

    # ------------------------------------------------------------ calibration

    def observe(self, rendered: list[dict[str, Any]], tools: list[dict] | None, usage: dict | None) -> float | None:
        if not usage:
            return None
        raw = estimate_messages(rendered) + estimate_tools(tools)
        actual = usage.get("prompt_tokens") or usage.get("input_tokens")
        return self.calibration.observe(raw, actual)


# --------------------------------------------------------------------- helpers


def _clean(message: dict[str, Any]) -> dict[str, Any]:
    """Strip private keys before a message leaves the process."""
    return {key: value for key, value in message.items() if not key.startswith("_")}


def _message_text(message: dict[str, Any]) -> str:
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, dict) and part.get("type") == "text":
                parts.append(str(part.get("text", "")))
        return "\n".join(parts)
    return "" if content is None else str(content)


def _last_user_index(messages: list[dict[str, Any]]) -> int:
    for index in range(len(messages) - 1, -1, -1):
        if messages[index].get("role") == "user":
            return index
    return -1


def safe_cut(messages: list[dict[str, Any]], keep_recent: int) -> int:
    """How many leading messages may be dropped without breaking a tool pair."""
    if len(messages) <= keep_recent:
        return 0
    last_user = _last_user_index(messages)
    target = max(0, len(messages) - keep_recent)
    if last_user >= 0:
        target = min(target, last_user)
    if target <= 0:
        return 0
    # A cut must not land between an assistant's tool calls and their results.
    if target < len(messages) and messages[target].get("role") == "tool":
        while target > 0 and messages[target].get("role") == "tool":
            target -= 1
        # Now `target` is the assistant that asked for the tools (or 0).
    return target


def _compaction_span(messages: list[dict[str, Any]], keep_recent: int) -> tuple[int, int]:
    """The half-open range to summarize, without breaking tool pairs.

    Usually the prefix: everything before the recent window. But when the last
    user request is old (a long tool loop followed it), that request is pinned
    and the *middle* work after it is summarized instead.
    """
    last_user = _last_user_index(messages)
    prefix = safe_cut(messages, keep_recent)
    if prefix > 0:
        return 0, prefix
    start = max(0, last_user + 1)
    end = len(messages) - keep_recent
    if end <= start:
        return start, start
    while end > start and messages[end].get("role") == "tool":
        end -= 1
    return start, end


def render_span(span: list[dict[str, Any]], max_tokens: int) -> str:
    chunks: list[str] = []
    for message in span:
        role = message.get("role", "?")
        text = _message_text(message)
        calls = message.get("tool_calls") or []
        if calls:
            rendered_calls = []
            for call in calls:
                function = call.get("function") or {}
                rendered_calls.append(
                    f"{function.get('name', '?')}({function.get('arguments', '')})"
                )
            text = (text + "\n" if text else "") + "tool calls: " + "; ".join(rendered_calls)
        if not text.strip():
            continue
        chunks.append(f"{role}: {clip_text(text.strip(), 600)}")
    return clip_text("\n\n".join(chunks), max_tokens)
