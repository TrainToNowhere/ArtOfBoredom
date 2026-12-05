"""Append-only session records: the transcript, and enough state to resume.

A session file is JSONL. Every line is one event:

    header    once, at the top: id, created, system prompt, model, window
    message   one chat message, in order
    compact   a snapshot after compaction: new summary + the messages kept
    system    the base system prompt was replaced
    event     usage, compaction, tool calls, warnings — audit material

Replay applies events in order, so a resumed session reconstructs exactly the
conversation the runtime had after its last compaction, not the one it had
before. Files live outside the repository by default (`~/.local/state/turns`),
which keeps transcripts out of git but still readable.
"""

from __future__ import annotations

import json
import secrets
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from .context import Conversation


class SessionError(RuntimeError):
    """A session that cannot be found, read, or written."""


def _stamp() -> str:
    return datetime.now().astimezone().strftime("%Y%m%d-%H%M%S")


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _json_line(value: dict[str, Any]) -> str:
    return json.dumps(value, ensure_ascii=False) + "\n"


class Session:
    def __init__(self, path: Path, header: dict[str, Any], conversation: Conversation):
        self.path = path
        self.header = header
        self.conversation = conversation
        self._events = 0

    # -------------------------------------------------------------- create

    @classmethod
    def create(
        cls,
        directory: Path,
        system: str,
        **meta: Any,
    ) -> "Session":
        directory = Path(directory).expanduser()
        directory.mkdir(parents=True, exist_ok=True)
        session_id = f"{_stamp()}-{secrets.token_hex(2)}"
        path = directory / f"{session_id}.jsonl"
        header = {
            "type": "header",
            "version": 1,
            "id": session_id,
            "created": _now_iso(),
            "system": system,
            **meta,
        }
        path.write_text(_json_line(header), encoding="utf-8")
        return cls(path, header, Conversation(system=system))

    # ---------------------------------------------------------------- load

    @classmethod
    def load(cls, directory: Path, session_id: str = "latest") -> "Session":
        directory = Path(directory).expanduser()
        path = resolve_session_path(directory, session_id)
        header: dict[str, Any] = {}
        system = ""
        summary = ""
        messages: list[dict[str, Any]] = []
        events = 0
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError as exc:
            raise SessionError(f"cannot read {path}: {exc}") from exc
        for line in lines:
            if not line.strip():
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            kind = entry.get("type")
            if kind == "header":
                header = entry
                system = entry.get("system", "")
            elif kind == "message" and isinstance(entry.get("message"), dict):
                messages.append(entry["message"])
            elif kind == "compact":
                summary = str(entry.get("summary") or "")
                messages = list(entry.get("messages") or [])
            elif kind == "system":
                system = str(entry.get("system") or "")
            elif kind == "event":
                events += 1
        header.setdefault("id", path.stem)
        session = cls(path, header, Conversation(system=system, summary=summary, messages=messages))
        session._events = events
        return session

    # --------------------------------------------------------------- write

    @property
    def id(self) -> str:
        return str(self.header.get("id") or self.path.stem)

    @property
    def event_count(self) -> int:
        return self._events

    def _write(self, entry: dict[str, Any]) -> None:
        try:
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(_json_line(entry))
        except OSError as exc:
            raise SessionError(f"cannot write {self.path}: {exc}") from exc

    def append(self, message: dict[str, Any]) -> None:
        self.conversation.append(message)
        self._write(
            {"type": "message", "ts": _now_iso(), "message": message}
        )

    def record_compact(self) -> None:
        self._write(
            {
                "type": "compact",
                "ts": _now_iso(),
                "summary": self.conversation.summary,
                "messages": list(self.conversation.messages),
            }
        )

    def record_system(self, system: str) -> None:
        self.conversation.system = system
        self._write({"type": "system", "ts": _now_iso(), "system": system})

    def record_event(self, event: str, **data: Any) -> None:
        self._events += 1
        self._write(
            {
                "type": "event",
                "ts": _now_iso(),
                "event": event,
                "data": data,
            }
        )

    def touch_header(self, **fields: Any) -> None:
        """Remember resolved facts (model, provider) in memory; header stays first."""
        for key, value in fields.items():
            if value is not None and not self.header.get(key):
                self.header[key] = value

    def describe(self) -> str:
        conversation = self.conversation
        created = self.header.get("created", "?")
        model = self.header.get("model") or "?"
        window = self.header.get("context_window")
        window_text = f"{window:,}" if isinstance(window, int) else "?"
        return (
            f"session   {self.id}\n"
            f"file      {self.path}\n"
            f"created   {created}\n"
            f"model     {model}\n"
            f"window    {window_text} tokens\n"
            f"messages  {len(conversation.messages)}\n"
            f"summary   {'yes' if conversation.summary else 'no'}"
        )


# --------------------------------------------------------------- discovery


def resolve_session_path(directory: Path, session_id: str) -> Path:
    directory = Path(directory).expanduser()
    key = (session_id or "latest").strip()
    if key in ("latest", "last", "newest"):
        latest = latest_session(directory)
        if latest is None:
            raise SessionError(f"no sessions in {directory} yet")
        return latest
    candidate = Path(key).expanduser()
    if candidate.is_file():
        return candidate
    if not key.endswith(".jsonl"):
        key += ".jsonl"
    candidate = directory / key
    if not candidate.is_file():
        available = [path.stem for path in list_session_files(directory)[:5]]
        hint = f"available: {', '.join(available)}" if available else "none yet"
        raise SessionError(f"no session {session_id!r} in {directory} ({hint})")
    return candidate


def list_session_files(directory: Path) -> list[Path]:
    directory = Path(directory).expanduser()
    if not directory.is_dir():
        return []
    files = [path for path in directory.glob("*.jsonl") if path.is_file()]
    return sorted(files, key=lambda path: path.stat().st_mtime, reverse=True)


def latest_session(directory: Path) -> Path | None:
    files = list_session_files(directory)
    return files[0] if files else None


def peek(path: Path) -> dict[str, Any]:
    """Header plus cheap counts, for `turns sessions`."""
    info: dict[str, Any] = {
        "id": path.stem,
        "path": str(path),
        "size": path.stat().st_size,
        "mtime": path.stat().st_mtime,
        "created": "",
        "model": "",
        "messages": 0,
        "first_user": "",
    }
    try:
        with path.open("r", encoding="utf-8") as handle:
            for line in handle:
                if not line.strip():
                    continue
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError:
                    continue
                kind = entry.get("type")
                if kind == "header":
                    info["created"] = entry.get("created", "")
                    info["model"] = entry.get("model", "")
                    info["id"] = entry.get("id", info["id"])
                elif kind == "message":
                    message = entry.get("message") or {}
                    info["messages"] += 1
                    if not info["first_user"] and message.get("role") == "user":
                        text = message.get("content")
                        info["first_user"] = (text if isinstance(text, str) else "").strip()
    except OSError:
        pass
    return info


def newest_first(directory: Path) -> list[Path]:
    return list_session_files(directory)


def age_text(mtime: float) -> str:
    seconds = max(0, int(time.time() - mtime))
    if seconds < 3600:
        return f"{seconds // 60}m"
    if seconds < 86400:
        return f"{seconds // 3600}h"
    return f"{seconds // 86400}d"


def human_bytes(size: int) -> str:
    value = float(size)
    for unit in ("B", "K", "M", "G"):
        if value < 1024 or unit == "G":
            return f"{value:.0f}{unit}" if value >= 10 else f"{value:.1f}{unit}"
        value /= 1024
    return f"{value:.1f}G"
