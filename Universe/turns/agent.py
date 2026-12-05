"""One turn: measure, report, request, run tools, record.

The agent is the only place that mutates the conversation. Before every model
request it asks the context manager to make room and to say, in the system
prompt, how full the window is. After the request it feeds the provider's
`usage` back into the calibration. Tool calls are executed between requests and
appended as `role=tool` messages, so the model sees its own actions and their
results on the next round.
"""

from __future__ import annotations

import sys
from typing import Any, Callable

from .client import OpenAIClient, Response
from .config import Settings
from .context import ContextManager, ContextStatus, Conversation
from .session import Session
from .tokens import clip_text, estimate_text
from .tools import ToolRegistry


class Agent:
    def __init__(
        self,
        settings: Settings,
        client: OpenAIClient,
        registry: ToolRegistry,
        session: Session,
        manager: ContextManager | None = None,
    ):
        self.settings = settings
        self.client = client
        self.registry = registry
        self.session = session
        self.conversation: Conversation = session.conversation
        self.manager = manager or ContextManager(settings)
        self.last_response = Response()
        self.last_status: ContextStatus | None = None
        self._last_level = "ok"
        self._err = sys.stderr

    # ------------------------------------------------------------- helpers

    @property
    def tools(self) -> list[dict[str, Any]] | None:
        return self.registry.specs() if self.settings.use_tools and self.registry.names() else None

    def _say(self, message: str) -> None:
        if not self.settings.quiet:
            print(message, file=self._err, flush=True)

    def _status_line(self, status: ContextStatus) -> None:
        if self.settings.quiet:
            return
        line = status.line()
        if self._err.isatty():
            line = f"\033[2m{line}\033[0m"
        print(line, file=self._err, flush=True)
        self._warn_level(status)

    def _warn_level(self, status: ContextStatus) -> None:
        if self.settings.quiet:
            return
        if status.level != self._last_level and status.level in ("warn", "critical", "full"):
            print(
                f"[turns] window {status.level}: {status.fraction:.0%} used — "
                f"{status.remaining:,} tokens of prompt room left",
                file=self._err,
                flush=True,
            )
        self._last_level = status.level

    def report_status(self, status: ContextStatus | None = None) -> None:
        status = status or self.last_status
        if status is None:
            return
        if self.settings.verbose and self.last_response.usage:
            usage = self.last_response.usage
            prompt = usage.get("prompt_tokens") or usage.get("input_tokens") or "?"
            completion = usage.get("completion_tokens") or usage.get("output_tokens") or "?"
            self._say(f"[turns] usage: {prompt} prompt / {completion} completion tokens")
        self._status_line(status)

    def _record_prepared(self, prepared) -> None:
        if not prepared.events:
            return
        self.session.record_compact()
        for event in prepared.events:
            kind = str(event.get("event", "event"))
            fields = {key: value for key, value in event.items() if key != "event"}
            self.session.record_event(kind, **fields)
            if kind == "compaction":
                self._say(
                    f"[turns] compacted {fields.get('dropped')} older messages into the "
                    f"summary ({fields.get('used_before', 0):,} → "
                    f"{fields.get('used_after', 0):,} tokens)"
                )
            elif kind == "truncate":
                self._say(
                    "[turns] window still over budget: truncated the largest message "
                    f"({fields.get('used_before', 0):,} → "
                    f"{fields.get('used_after', 0):,} tokens)"
                )

    # ----------------------------------------------------------------- turn

    def ask(
        self, text: str, on_delta: Callable[[str], None] | None = None
    ) -> str:
        text = text.strip()
        if not text:
            return ""
        self.session.append({"role": "user", "content": text})
        tools = self.tools
        usage_total: dict[str, int] = {}

        for round_index in range(self.settings.tool_rounds + 1):
            prepared = self.manager.prepare(self.conversation, self.client, tools)
            self._record_prepared(prepared)
            self._warn_level(prepared.status)

            stream = self.settings.stream and on_delta is not None
            response = self.client.chat(
                prepared.messages,
                tools=tools,
                stream=stream,
                on_delta=on_delta if stream else None,
            )
            self.last_response = response
            self.manager.observe(prepared.messages, tools, response.usage)
            for key, value in (response.usage or {}).items():
                if isinstance(value, (int, float)):
                    usage_total[key] = int(usage_total.get(key, 0) + value)

            assistant: dict[str, Any] = {"role": "assistant", "content": response.content or ""}
            ignored_tool_calls = response.tool_calls if not self.settings.use_tools else []
            if response.tool_calls and self.settings.use_tools:
                assistant["tool_calls"] = response.tool_calls
            self.session.append(assistant)
            if ignored_tool_calls:
                self.session.record_event("tool_calls_ignored", count=len(ignored_tool_calls))

            if not assistant.get("tool_calls"):
                status, _notice = self.manager.assess(self.conversation, tools)
                self.session.record_event(
                    "turn",
                    usage=usage_total,
                    context_fraction=round(status.fraction, 3),
                    context_used=status.used,
                    messages=len(self.conversation.messages),
                    tool_rounds=round_index,
                    finish_reason=response.finish_reason,
                )
                self.session.touch_header(model=response.model or self.client.model)
                self.last_status = status
                return response.content or ""

            if round_index >= self.settings.tool_rounds:
                note = (
                    f"Stopped after {self.settings.tool_rounds} tool rounds; "
                    "the model still wanted more tools."
                )
                # Answer every pending call, or the history is invalid for the
                # next request (providers reject tool_calls without results).
                for call in response.tool_calls:
                    self.session.append(
                        {
                            "role": "tool",
                            "tool_call_id": str(call.get("id") or ""),
                            "content": "ERROR: tool round limit reached; this call was not executed.",
                        }
                    )
                self.session.record_event("tool_limit", rounds=round_index, pending=len(response.tool_calls))
                self._say(f"[turns] {note}")
                self.last_status = self.manager.assess(self.conversation, tools)[0]
                return (response.content or "") + ("\n" + note if note else "")

            for call in response.tool_calls:
                function = call.get("function") or {}
                name = str(function.get("name") or "")
                arguments = str(function.get("arguments") or "")
                result = self.registry.call(name, arguments)
                self.session.append(
                    {
                        "role": "tool",
                        "tool_call_id": str(call.get("id") or ""),
                        "content": result,
                    }
                )
                self.session.record_event(
                    "tool_call",
                    name=name,
                    arguments=clip_text(arguments, 120),
                    ok=not result.startswith("ERROR:"),
                    tokens=estimate_text(result),
                    preview=clip_text(result, 160),
                )
                if self.settings.verbose:
                    self._say(f"[turns] tool {name} → {len(result)} chars")

        return ""

    # ---------------------------------------------------------- maintenance

    def compact_now(self) -> list[dict[str, Any]]:
        prepared = self.manager.prepare(
            self.conversation, self.client, self.tools, force_compact=True
        )
        self._record_prepared(prepared)
        self._status_line(prepared.status)
        return prepared.events

    def reset(self) -> None:
        self.conversation.clear()
        self.session.record_compact()
        self.session.record_event("reset")
        self._last_level = "ok"

    def set_system(self, system: str) -> None:
        self.session.record_system(system)

    def context_status(self) -> ContextStatus:
        return self.manager.assess(self.conversation, self.tools)[0]
