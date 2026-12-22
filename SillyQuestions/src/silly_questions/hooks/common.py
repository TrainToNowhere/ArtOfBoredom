"""Shared plumbing of the hook commands.

Hooks must never fail a Claude Code session: every hook runs through :func:`run_hook`, which swallows all errors,
always returns exit code 0 and writes diagnostics (event name, error class, timings; never prompt text, messages or
tool inputs) only to the log file. Only light modules are imported here so that a hook starts fast.
"""

import json
import re
import sys
import time
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Any

from silly_questions.config import Settings, load_settings
from silly_questions.daemon.client import DaemonClient

SCOPED_AGENTS = frozenset({"reasoner", "memory"})
MEMORY_TOOL_PREFIX = "mcp__silly_questions__"
_VERSION = re.compile(r"claude-code_(\d+)-(\d+)-(\d+)")
_CLIENT_SLACK_S = 0.5  # on top of the daemon's own hint timeout

Handler = Callable[[Mapping[str, Any]], Mapping[str, Any] | None]


def read_input() -> dict[str, Any]:
    """Parse the hook JSON from stdin; anything but a JSON object raises ``ValueError``."""
    payload = json.loads(sys.stdin.read())
    if not isinstance(payload, dict):
        raise ValueError("hook input is not a JSON object")
    return payload


def client_timeout_s(settings: Settings | None = None) -> float:
    """The budget of one hook's daemon traffic: the daemon's hint timeout plus a little slack."""
    return (settings or load_settings()).hint_timeout_s + _CLIENT_SLACK_S


def client(timeout_s: float | None = None) -> DaemonClient:
    settings = load_settings()
    return DaemonClient(settings.socket_path, client_timeout_s(settings) if timeout_s is None else timeout_s)


def in_scope(payload: Mapping[str, Any]) -> bool:
    """Only sessions of the ``reasoner`` agent and the ``memory`` subagent are observed."""
    return payload.get("agent_type") in SCOPED_AGENTS


def claude_code_version(env: Mapping[str, str]) -> str:
    """Parse ``claude-code_2-1-355_harness`` (env ``AI_AGENT``, undocumented format) to ``2.1.355``."""
    match = _VERSION.search(env.get("AI_AGENT", ""))
    return ".".join(match.groups()) if match else "unknown"


def log(event: str, started: float, error: BaseException | None = None) -> None:
    """Append a diagnostic line (event, error class, duration); failures are ignored."""
    try:
        path = load_settings().log_path
        path.parent.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(UTC).isoformat(timespec="seconds")
        error_class = type(error).__name__ if error else "-"
        line = f"{stamp} hook={event} error={error_class} ms={(time.monotonic() - started) * 1000:.0f}\n"
        with path.open("a", encoding="utf-8") as handle:
            handle.write(line)
    except Exception:  # noqa: BLE001 - diagnostics must never break a hook
        pass


def run_hook(event: str, handler: Handler, *, scoped: bool = True) -> int:
    """Run ``handler`` on the stdin payload and print its answer, if any. Always returns 0."""
    started = time.monotonic()
    try:
        payload = read_input()
        if scoped and not in_scope(payload):
            return 0
        answer = handler(payload)
        if answer is not None:
            sys.stdout.write(json.dumps(answer))
    except Exception as exc:  # noqa: BLE001 - a hook never fails the session
        log(event, started, exc)
    return 0
