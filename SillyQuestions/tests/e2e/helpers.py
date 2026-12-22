"""Helpers of the end-to-end tests: run the real ``claude`` headless (spends quota)."""

import json
import os
import subprocess
import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

TIMEOUT_S = 600
# Pinned: without user settings the CLI default model applies, which may need usage credits (observed 2026-12-22).
MODEL = os.environ.get("SQ_E2E_MODEL", "sonnet")


def fresh_session(command: Sequence[str]) -> list[str]:
    """``command`` with a new ``--session-id`` (an id must not be reused for another invocation)."""
    fresh = list(command)
    fresh[fresh.index("--session-id") + 1] = str(uuid.uuid4())
    return fresh


def run_headless(
    command: Sequence[str], prompt: str, *, env: Mapping[str, str], cwd: Path, retries: int = 1
) -> dict[str, Any]:
    """Run ``command + [prompt]`` and return the parsed JSON result.

    A run that exits non-zero, times out, prints no JSON object or reports ``is_error`` is retried ``retries`` times
    (with a new session id); the last failure fails the test with the CLI's stderr and the JSON ``result``.
    """
    problem = ""
    for _ in range(retries + 1):
        try:
            done = subprocess.run(
                [*fresh_session(command), prompt],
                capture_output=True,
                text=True,
                env=dict(env),
                cwd=cwd,
                timeout=TIMEOUT_S,
                stdin=subprocess.DEVNULL,
                check=False,
            )
        except subprocess.TimeoutExpired:
            problem = f"timeout after {TIMEOUT_S} s"
            continue
        try:
            data = json.loads(done.stdout)
        except ValueError:
            data = None
        if done.returncode == 0 and isinstance(data, dict) and data.get("is_error") is not True:
            return data
        result = data.get("result") if isinstance(data, dict) else done.stdout[-500:]
        problem = f"exit code {done.returncode}; stderr: {done.stderr[-2000:]!r}; result: {result!r}"
    raise AssertionError(f"claude failed after {retries + 1} attempt(s): {problem}")
