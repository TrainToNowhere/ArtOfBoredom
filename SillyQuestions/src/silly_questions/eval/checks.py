"""Helpers for checker modules in ``eval/checkers/``.

Checkers must be deterministic: they read the agent's deliverable from the workspace (or the final message) and
compare it with reference data that lives in the checker itself or in the pristine task workspace.
"""

import json
import re
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

_ANSWER_LINE = re.compile(r"^[\s*_`>#-]*ANSWER[\s*_`]*:(?P<rest>.*)$", re.IGNORECASE | re.MULTILINE)
_NUMBER = re.compile(r"-?\d[\d.,'\u00a0\u202f]*")
_THOUSANDS_GROUPS = re.compile(r"^-?\d{1,3}(?:[.,]\d{3})+$")

_DRIVER = """
import importlib, json, sys
workspace, module_name, function_name, calls_path, out_path = sys.argv[1:6]
sys.path.insert(0, workspace)
function = getattr(importlib.import_module(module_name), function_name)
results = []
with open(calls_path, encoding="utf-8") as fh:
    calls = json.load(fh)
for args in calls:
    try:
        results.append({"ok": function(*args)})
    except Exception as exc:
        results.append({"error": f"{type(exc).__name__}: {exc}"})
with open(out_path, "w", encoding="utf-8") as fh:
    json.dump(results, fh, default=repr)
"""


def answer_readings(message: str) -> list[float]:
    """All plausible readings of the first number on the last ``ANSWER:`` line (``1.234,5`` and ``1,234.5`` alike)."""
    lines = _ANSWER_LINE.findall(message)
    if not lines:
        return []
    match = _NUMBER.search(lines[-1])
    if match is None:
        return []
    token = re.sub(r"['\u00a0\u202f]", "", match.group()).rstrip(".,")
    readings: set[float] = set()
    if "." in token and "," in token:
        decimal = "." if token.rfind(".") > token.rfind(",") else ","
        thousands = "," if decimal == "." else "."
        readings.add(float(token.replace(thousands, "").replace(decimal, ".")))
    else:
        separator = "." if "." in token else ","
        if token.count(separator) <= 1:
            readings.add(float(token.replace(separator, ".")))
        if _THOUSANDS_GROUPS.match(token):
            readings.add(float(token.replace(separator, "")))
    return sorted(readings)


def check_answer(message: str, expected: float, *, tolerance: float = 0.005) -> tuple[bool, str]:
    """Pass when a reading of the final ``ANSWER:`` line equals ``expected`` within ``tolerance``."""
    readings = answer_readings(message)
    if not readings:
        return False, "no 'ANSWER: <number>' line in the final message"
    if any(abs(value - expected) <= tolerance for value in readings):
        return True, f"answer {expected} found"
    return False, f"expected {expected}, the answer reads as {readings}"


def call_in_workspace(
    workspace: Path, module: str, function: str, calls: Sequence[Sequence[object]], *, timeout: float = 60.0
) -> list[dict[str, object]]:
    """Import ``module`` from ``workspace`` in a fresh interpreter and call ``function(*args)`` for every call.

    Each result is ``{"ok": <JSON-decoded return value>}`` or ``{"error": "<exception>"}``. Raises
    ``RuntimeError`` when the module cannot be imported and ``subprocess.TimeoutExpired`` on timeout.
    """
    with tempfile.TemporaryDirectory() as scratch:
        calls_path = Path(scratch) / "calls.json"
        out_path = Path(scratch) / "results.json"
        calls_path.write_text(json.dumps([list(args) for args in calls]), encoding="utf-8")
        proc = subprocess.run(
            [sys.executable, "-I", "-c", _DRIVER, str(workspace), module, function, str(calls_path), str(out_path)],
            cwd=workspace,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"calling {module}.{function} failed: {proc.stderr.strip()[-500:]}")
        results: list[dict[str, object]] = json.loads(out_path.read_text(encoding="utf-8"))
    return results


def expect_results(
    workspace: Path, module: str, function: str, cases: Sequence[tuple[Sequence[object], object]]
) -> tuple[bool, str]:
    """Call ``function`` for every ``(args, expected)`` case and report the first mismatch."""
    results = call_in_workspace(workspace, module, function, [args for args, _ in cases])
    for (args, expected), result in zip(cases, results, strict=True):
        if result != {"ok": expected}:
            return False, f"{function}{tuple(args)!r}: expected {expected!r}, got {result!r}"
    return True, f"all {len(cases)} cases of {function} match"
