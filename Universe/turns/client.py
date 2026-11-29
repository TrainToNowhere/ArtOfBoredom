"""OpenAI-compatible chat client with streaming, tool calls, and retries.

One endpoint shape is supported: `POST /v1/chat/completions`, which covers a
local llama.cpp/colibri server, OpenRouter, OpenAI, and most clones. The client
normalises the base URL, assembles streamed tool-call arguments, sends
`stream_options.include_usage` so the budget can be calibrated, and retries only
the errors that are worth retrying (429 and 5xx), never a 400.
"""

from __future__ import annotations

import json
import os
import random
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable

from .config import Settings

RETRY_STATUS = {408, 409, 425, 429, 500, 502, 503, 504}


class ApiError(RuntimeError):
    def __init__(self, status: int, body: str, url: str, headers: dict[str, str] | None = None):
        self.status = status
        self.body = body
        self.url = url
        self.headers = headers or {}
        detail = body.strip().replace("\n", " ")
        if len(detail) > 500:
            detail = detail[:500] + "…"
        super().__init__(f"HTTP {status} from {url}: {detail}")


class TransportError(RuntimeError):
    """The server could not be reached at all."""


@dataclass
class Response:
    content: str = ""
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    usage: dict[str, Any] | None = None
    finish_reason: str = ""
    model: str = ""
    raw: dict[str, Any] | None = None


class StreamAccumulator:
    """Fold SSE chat chunks into one assistant message."""

    def __init__(self) -> None:
        self.content: list[str] = []
        self.tool_calls: dict[int, dict[str, Any]] = {}
        self.usage: dict[str, Any] | None = None
        self.finish_reason = ""
        self.model = ""
        self.saw_any = False

    def feed(self, chunk: dict[str, Any]) -> str:
        """Consume one chunk; return the text delta, if any."""
        self.saw_any = True
        if chunk.get("model"):
            self.model = str(chunk["model"])
        if chunk.get("usage"):
            self.usage = chunk["usage"]
        text_parts: list[str] = []
        for choice in chunk.get("choices") or []:
            if choice.get("finish_reason"):
                self.finish_reason = str(choice["finish_reason"])
            delta = choice.get("delta") or {}
            content = delta.get("content")
            if isinstance(content, str) and content:
                self.content.append(content)
                text_parts.append(content)
            for position, call in enumerate(delta.get("tool_calls") or []):
                index = int(call.get("index", position))
                slot = self.tool_calls.setdefault(
                    index,
                    {"id": "", "type": "function", "function": {"name": "", "arguments": ""}},
                )
                if call.get("id"):
                    slot["id"] = str(call["id"])
                if call.get("type"):
                    slot["type"] = str(call["type"])
                function = call.get("function") or {}
                if function.get("name"):
                    slot["function"]["name"] += str(function["name"])
                if function.get("arguments"):
                    slot["function"]["arguments"] += str(function["arguments"])
        return "".join(text_parts)

    def response(self) -> Response:
        calls = []
        for index in sorted(self.tool_calls):
            call = self.tool_calls[index]
            if not call["id"]:
                call["id"] = f"call_{index}"
            calls.append(call)
        return Response(
            content="".join(self.content),
            tool_calls=calls,
            usage=self.usage,
            finish_reason=self.finish_reason,
            model=self.model,
        )


def iter_sse_data(lines: Iterable[bytes | str]) -> Iterable[str]:
    """Yield the `data:` payloads of a server-sent event stream."""
    for raw in lines:
        line = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else raw
        line = line.rstrip("\r\n")
        if not line or line.startswith(":"):
            continue
        if not line.startswith("data:"):
            continue
        data = line[len("data:") :].strip()
        if data == "[DONE]":
            return
        if data:
            yield data


class OpenAIClient:
    def __init__(self, settings: Settings, log: Callable[[str], None] | None = None):
        self.settings = settings
        self.model = settings.model.strip()
        self._log = log or (lambda _message: None)
        self._stream_options_ok = True
        self._emitted_stream = False

    # --------------------------------------------------------------- URLs

    @property
    def base(self) -> str:
        return self.settings.base_url.rstrip("/")

    def _endpoint(self, suffix: str) -> str:
        base = self.base
        if base.endswith("/chat/completions"):
            base = base[: -len("/chat/completions")]
        if not base.endswith("/v1"):
            base += "/v1"
        return base + suffix

    @property
    def chat_url(self) -> str:
        return self._endpoint("/chat/completions")

    @property
    def models_url(self) -> str:
        return self._endpoint("/models")

    def _headers(self, stream: bool | None = None) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "text/event-stream"
            if (self.settings.stream if stream is None else stream)
            else "application/json",
            "User-Agent": "turns/0.1",
        }
        if self.settings.api_key:
            headers["Authorization"] = f"Bearer {self.settings.api_key}"
        if self.settings.provider == "openrouter":
            referer = os.environ.get("TURNS_HTTP_REFERER", "https://localhost/turns")
            headers["HTTP-Referer"] = referer
            headers["X-Title"] = os.environ.get("TURNS_APP_TITLE", "turns")
        return headers

    # ------------------------------------------------------------- models

    def list_models(self) -> list[str]:
        request = urllib.request.Request(self.models_url, headers=self._headers(stream=False))
        try:
            with urllib.request.urlopen(request, timeout=min(30.0, self.settings.timeout)) as fh:
                data = json.loads(fh.read().decode("utf-8", errors="replace"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            raise ApiError(exc.code, body, self.models_url, dict(exc.headers)) from exc
        except urllib.error.URLError as exc:
            raise TransportError(
                f"cannot reach {self.models_url}: {exc.reason}. "
                "Is the model server running? Check TURNS_BASE_URL."
            ) from exc
        entries = data.get("data") or data.get("models") or []
        names = []
        for entry in entries:
            if isinstance(entry, str):
                names.append(entry)
            elif isinstance(entry, dict):
                name = entry.get("id") or entry.get("name")
                if name:
                    names.append(str(name))
        return names

    def resolve_model(self) -> str:
        if self.model and self.model.lower() != "auto":
            return self.model
        if not self.model and self.settings.provider in ("openrouter", "openai"):
            raise TransportError(
                "no model set: use TURNS_MODEL or --model. Auto-selecting the first "
                "model is only meant for local servers; pass '--model auto' if you "
                "really want the first entry."
            )
        names = self.list_models()
        if not names:
            raise TransportError(
                f"no model configured and {self.models_url} listed none; "
                "set TURNS_MODEL or --model"
            )
        self.model = names[0]
        if len(names) > 1:
            self._log(
                f"model not set; using first of {len(names)} offered: {self.model} "
                f"(others: {', '.join(names[1:4])}…)"
            )
        return self.model

    # ---------------------------------------------------------------- chat

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        stream: bool | None = None,
        on_delta: Callable[[str], None] | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
    ) -> Response:
        stream = self.settings.stream if stream is None else stream
        payload: dict[str, Any] = {
            "model": self.resolve_model(),
            "messages": messages,
            "temperature": self.settings.temperature if temperature is None else temperature,
            "max_tokens": self.settings.max_tokens if max_tokens is None else max_tokens,
            "stream": bool(stream),
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        attempt = 0
        self._emitted_stream = False
        while True:
            try:
                return self._chat_once(payload, on_delta)
            except ApiError as exc:
                # Some servers do not know stream_options; drop it once.
                if exc.status == 400 and "stream_options" in exc.body and self._stream_options_ok:
                    self._stream_options_ok = False
                    continue
                if exc.status in RETRY_STATUS and attempt < self.settings.retries:
                    delay = self._delay(attempt, exc)
                    self._log(f"HTTP {exc.status}; retrying in {delay:.1f}s")
                    time.sleep(delay)
                    attempt += 1
                    continue
                raise
            except TransportError:
                # Never replay a stream that already reached the caller.
                if stream and self._emitted_stream:
                    raise
                if attempt < self.settings.retries:
                    delay = self._delay(attempt, None)
                    self._log(f"transport error; retrying in {delay:.1f}s")
                    time.sleep(delay)
                    attempt += 1
                    continue
                raise

    def _delay(self, attempt: int, error: ApiError | None) -> float:
        if error is not None:
            retry_after = error.headers.get("Retry-After") or error.headers.get("retry-after")
            if retry_after:
                try:
                    return min(60.0, max(0.0, float(retry_after)))
                except ValueError:
                    pass
        return min(30.0, (1.5 ** attempt) + random.random() * 0.4)

    def _chat_once(
        self, payload: dict[str, Any], on_delta: Callable[[str], None] | None
    ) -> Response:
        body = dict(payload)
        if body.get("stream") and self._stream_options_ok:
            body["stream_options"] = {"include_usage": True}
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            self.chat_url,
            data=data,
            headers=self._headers(bool(body.get("stream"))),
            method="POST",
        )
        if self.settings.verbose:
            tool_count = len(body.get("tools") or [])
            self._log(
                f"POST {self.chat_url} model={body.get('model')} "
                f"messages={len(body['messages'])} tools={tool_count} "
                f"stream={bool(body.get('stream'))}"
            )
        try:
            response = urllib.request.urlopen(request, timeout=self.settings.timeout)
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            raise ApiError(exc.code, raw, self.chat_url, dict(exc.headers)) from exc
        except urllib.error.URLError as exc:
            raise TransportError(
                f"cannot reach {self.chat_url}: {exc.reason}. "
                "Is the model server running? Check TURNS_BASE_URL."
            ) from exc

        with response:
            if body.get("stream"):
                return self._read_stream(response, on_delta)
            raw = response.read().decode("utf-8", errors="replace")
        try:
            data_obj = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ApiError(200, f"reply is not JSON: {raw[:400]}", self.chat_url) from exc
        if data_obj.get("error"):
            detail = data_obj["error"]
            if isinstance(detail, dict):
                detail = detail.get("message") or json.dumps(detail)
            raise ApiError(200, str(detail), self.chat_url)
        return self._parse(data_obj)

    def _read_stream(
        self, response: Any, on_delta: Callable[[str], None] | None
    ) -> Response:
        accumulator = StreamAccumulator()
        try:
            for payload in iter_sse_data(response):
                try:
                    chunk = json.loads(payload)
                except json.JSONDecodeError:
                    continue
                if chunk.get("error"):
                    detail = chunk["error"]
                    if isinstance(detail, dict):
                        detail = detail.get("message") or json.dumps(detail)
                    raise ApiError(200, str(detail), self.chat_url)
                self._emitted_stream = True
                delta = accumulator.feed(chunk)
                if delta and on_delta:
                    on_delta(delta)
        except ApiError:
            raise
        except Exception as exc:
            raise TransportError(f"stream interrupted: {type(exc).__name__}: {exc}") from exc
        if not accumulator.saw_any:
            raise ApiError(200, "stream ended without any chunk", self.chat_url)
        return accumulator.response()

    @staticmethod
    def _parse(data: dict[str, Any]) -> Response:
        choices = data.get("choices") or []
        if not choices:
            return Response(model=str(data.get("model") or ""), raw=data)
        choice = choices[0]
        message = choice.get("message") or {}
        content = message.get("content")
        if isinstance(content, list):
            content = "".join(
                str(part.get("text", ""))
                for part in content
                if isinstance(part, dict) and part.get("type") == "text"
            )
        calls: list[dict[str, Any]] = []
        for call in message.get("tool_calls") or []:
            function = call.get("function") or {}
            arguments = function.get("arguments", "")
            if isinstance(arguments, (dict, list)):
                arguments = json.dumps(arguments, ensure_ascii=False)
            calls.append(
                {
                    "id": str(call.get("id") or f"call_{len(calls)}"),
                    "type": "function",
                    "function": {
                        "name": str(function.get("name", "")),
                        "arguments": str(arguments or ""),
                    },
                }
            )
        return Response(
            content=content or "",
            tool_calls=calls,
            usage=data.get("usage"),
            finish_reason=str(choice.get("finish_reason") or ""),
            model=str(data.get("model") or ""),
            raw=data,
        )

    # ------------------------------------------------------------- helpers

    def explain(self, error: Exception) -> str:
        """A user-facing sentence for a failed request."""
        if isinstance(error, TransportError):
            return str(error)
        if isinstance(error, ApiError):
            if error.status == 401:
                return (
                    "authentication failed (401). Set TURNS_API_KEY or the provider's "
                    "key variable, e.g. OPENROUTER_API_KEY."
                )
            if error.status == 404:
                return (
                    f"404 from {error.url}. The model {self.model!r} may not exist on "
                    "this server; check TURNS_MODEL."
                )
            if error.status == 429:
                return f"rate limited (429): {error.body[:300]}"
            return str(error)
        return f"{type(error).__name__}: {error}"


def stderr_log(message: str) -> None:
    print(f"[turns] {message}", file=sys.stderr, flush=True)
