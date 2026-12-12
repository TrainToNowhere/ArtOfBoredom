"""Per-call telemetry (ROADMAP M3): every LLM / decision-endpoint call is one JSONL line.

Cost per task must be reproducible from the log: role/purpose, model, tokens,
latency, success, plus whatever context the driver set (task, arm, order, ...).

Path: $FRAGMENTS_CALL_LOG, default <repo>/logs/calls.jsonl; set it to an empty
string to disable logging. Logging never raises.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

_DEFAULT = Path(__file__).resolve().parent.parent / "logs" / "calls.jsonl"
_context: dict[str, Any] = {}


def set_context(**fields: Any) -> None:
    """Replace the context attached to every following call record."""
    _context.clear()
    _context.update(fields)


def get_context() -> dict[str, Any]:
    return dict(_context)


def log_path() -> Path | None:
    raw = os.environ.get("FRAGMENTS_CALL_LOG")
    if raw is None:
        return _DEFAULT
    return Path(raw) if raw else None


def log_call(**record: Any) -> None:
    path = log_path()
    if path is None:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        line = {"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), **_context, **record}
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(line, ensure_ascii=False) + "\n")
    except Exception:  # noqa: BLE001  (telemetry must never break the loop)
        pass


def read_calls(path: str | Path) -> list[dict[str, Any]]:
    p = Path(path)
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return out
