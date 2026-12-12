"""Independent verifier.

Runs tests / compiler / lint in a subprocess. Independent from the code
generator so the model cannot reward-hack by writing tests that match its own
code. Returns a structured result: green / red / error.

Hardening (the generated module is imported INTO the test process, so process
isolation alone is not independence):
- no test count detected => RED, unless the caller explicitly trusts the exit
  code (arbitrary repo commands such as `make test`);
- fewer executed tests than the test file defines => RED (run was cut short);
- a static guard rejects generated code that can end the process or tamper
  with the test framework (os._exit, sys.exit, atexit, importing unittest/pytest,
  touching sys.modules/builtins). Residual risk: code can still print fake
  runner output and exit via an unlisted route; the guard raises the bar, it
  is not a sandbox.
"""

from __future__ import annotations

import ast
import json
import os
import re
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

    def __init__(self, cwd: str | Path = ".", trust_exit_code: bool = False):
        self.cwd = Path(cwd).resolve()
        self.trust_exit_code = trust_exit_code

    def run(
        self,
        command: str,
        timeout: float = 120.0,
        env: dict[str, str] | None = None,
        expected_tests: int = 0,
        guard_files: list[str | Path] | None = None,
    ) -> VerifyResult:
        start = time.time()
        for gf in guard_files or []:
            violation = guard_violation(Path(gf))
            if violation:
                return VerifyResult(
                    ok=False, passed=0, failed=0, total=0,
                    output=f"verifier guard: {violation}", command=command,
                    duration=round(time.time() - start, 3), returncode=-3,
                )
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
            if total == 0:
                # No test count detected: a green exit code alone is not proof
                # (the code under test can exit the process with 0).
                ok = self.trust_exit_code and proc.returncode == 0
                if not ok and proc.returncode == 0:
                    output += "\nverifier: no executed tests detected -> RED"
            if ok and expected_tests and total < expected_tests:
                ok = False
                output += (f"\nverifier: ran {total} of {expected_tests} defined tests "
                           "-> RED (run cut short)")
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


# Calls / imports that let generated code end the test process early or tamper
# with the runner. Building-block code never needs them.
_FORBIDDEN_CALLS = {"os._exit", "sys.exit", "os.kill", "os.abort", "exit", "quit",
                    "atexit.register", "os.execv", "os.execl", "os.execvp", "os.system"}
_FORBIDDEN_MODULES = {"unittest", "pytest", "atexit", "signal", "builtins", "_pytest",
                      "subprocess", "ctypes"}


def _dotted(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = _dotted(node.value)
        return f"{base}.{node.attr}" if base else node.attr
    return ""


def guard_violation(path: Path) -> str:
    """Return a reason if the generated module may tamper with verification, else ''."""
    try:
        src = path.read_text(encoding="utf-8")
    except OSError:
        return ""
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return ""  # a syntax error fails the tests honestly
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name.split(".")[0] in _FORBIDDEN_MODULES:
                    return f"{path.name} imports {a.name}"
        elif isinstance(node, ast.ImportFrom):
            if (node.module or "").split(".")[0] in _FORBIDDEN_MODULES:
                return f"{path.name} imports from {node.module}"
        elif isinstance(node, ast.Call):
            name = _dotted(node.func)
            if name in _FORBIDDEN_CALLS or name in {"__import__", "exec", "eval"}:
                return f"{path.name} calls {name}()"
        elif isinstance(node, ast.Attribute):
            if _dotted(node) in {"sys.modules", "sys.stdout", "sys.stderr", "sys.exit",
                                 "os._exit", "sys.settrace", "sys.setprofile"}:
                return f"{path.name} touches {_dotted(node)}"
    return ""


def run_tests(
    command: str,
    cwd: str | Path = ".",
    timeout: float = 120.0,
) -> VerifyResult:
    """Convenience: run one verification command."""
    v = Verifier(cwd=cwd)
    return v.run(command, timeout=timeout)
