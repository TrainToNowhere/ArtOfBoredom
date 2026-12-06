"""Independent verifier.

Runs tests / compiler / lint in a subprocess. Independent from the code
generator so the model cannot reward-hack by writing tests that match its own
code. Returns a structured result: green / red / error.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class VerifyResult:
    ok: bool              # green = True
    passed: int           # tests passed
    failed: int           # tests failed
    total: int            # total tests
    output: str           # combined stdout/stderr
    command: str          # command that was run
    duration: float       # seconds
    returncode: int       # process exit code

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class Verifier:
    """Runs a verification command in a subprocess.

    `command` is a shell command (string). A working directory can be set.
    The verifier parses common test output formats (pytest, plain pass/fail
    lines) but falls back to the exit code.
    """

    def __init__(self, cwd: str | Path = "."):
        self.cwd = Path(cwd).resolve()

    def run(
        self,
        command: str,
        timeout: float = 120.0,
        env: dict[str, str] | None = None,
    ) -> VerifyResult:
        start = time.time()
        merged_env = dict(os.environ)
        merged_env.setdefault("PYTHONDONTWRITEBYTECODE", "1")
        if env:
            merged_env.update(env)

        try:
            proc = subprocess.run(
                command,
                shell=True,
                cwd=str(self.cwd),
                capture_output=True,
                text=True,
                timeout=timeout,
                env=merged_env,
            )
            output = proc.stdout + "\n" + proc.stderr
            duration = time.time() - start
            passed, failed, total = self._parse(output)
            ok = proc.returncode == 0 and failed == 0 and total > 0
            # If no tests were detected, fall back to exit code only.
            if total == 0:
                ok = proc.returncode == 0
            return VerifyResult(
                ok=ok,
                passed=passed,
                failed=failed,
                total=total,
                output=output,
                command=command,
                duration=round(duration, 3),
                returncode=proc.returncode,
            )
        except subprocess.TimeoutExpired as exc:
            duration = time.time() - start
            output = (exc.stdout or "") + "\n" + (exc.stderr or "") + "\nTIMEOUT"
            return VerifyResult(
                ok=False,
                passed=0,
                failed=0,
                total=0,
                output=output,
                command=command,
                duration=round(duration, 3),
                returncode=-1,
            )
        except Exception as exc:  # noqa: BLE001
            duration = time.time() - start
            return VerifyResult(
                ok=False,
                passed=0,
                failed=0,
                total=0,
                output=str(exc),
                command=command,
                duration=round(duration, 3),
                returncode=-2,
            )

    # ---------------------------------------------------------------- parse

    def _parse(self, output: str) -> tuple[int, int, int]:
        """Parse test output. Returns (passed, failed, total)."""
        # pytest-style: "N passed", "N failed", "N passed, M failed"
        import re

        passed = failed = total = 0

        m = re.search(r"(\d+) passed", output)
        if m:
            passed = int(m.group(1))
        m = re.search(r"(\d+) failed", output)
        if m:
            failed = int(m.group(1))
        m = re.search(r"(\d+) error", output)
        if m:
            failed += int(m.group(1))

        # "X passed, Y failed" in one line
        if passed == 0 and failed == 0:
            m = re.search(r"(\d+) passed", output)
            if m:
                passed = int(m.group(1))
            m = re.search(r"(\d+) failed", output)
            if m:
                failed = int(m.group(1))

        total = passed + failed

        # unittest-style: "Ran N test(s) in ..." + optional "FAILED (failures=X, errors=Y)"
        if total == 0:
            m = re.search(r"Ran (\d+) tests? in", output)
            if m:
                total = int(m.group(1))
                f_m = re.search(r"failures=(\d+)", output)
                e_m = re.search(r"errors=(\d+)", output)
                failed = (int(f_m.group(1)) if f_m else 0) + (int(e_m.group(1)) if e_m else 0)
                passed = max(0, total - failed)

        # Plain "PASS"/"FAIL" lines fallback
        if total == 0:
            pass_lines = re.findall(r"\bPASS\b", output)
            fail_lines = re.findall(r"\bFAIL\b", output)
            passed = len(pass_lines)
            failed = len(fail_lines)
            total = passed + failed

        return passed, failed, total


def run_tests(
    command: str,
    cwd: str | Path = ".",
    timeout: float = 120.0,
) -> VerifyResult:
    """Convenience: run one verification command."""
    v = Verifier(cwd=cwd)
    return v.run(command, timeout=timeout)
