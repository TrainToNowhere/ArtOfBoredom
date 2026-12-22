"""Checker for confc-mailer-retry: mailer prod retry delay 45 s and 8 attempts, everything else unchanged.

The workspace's services/*.conf are compiled with the pristine confc of the task workspace, so a modified
bin/confc in the agent's workspace cannot change the result.
"""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

PRISTINE_CONFC = Path(__file__).resolve().parent.parent / "workspaces" / "confc-mailer-retry" / "bin" / "confc"
EXPECTED: dict[str, dict[str, object]] = {
    "prod/mailer.json": {
        "bounce_check_interval_ms": 1800000,
        "max_attempts": 8,
        "retry_delay_ms": 45000,
        "send_timeout_ms": 120000,
        "sender": "noreply@example.org",
    },
    "prod/sms.json": {
        "gateway": "smsrelay-live",
        "max_attempts": 3,
        "retry_delay_ms": 600000,
        "send_timeout_ms": 60000,
    },
    "staging/mailer.json": {
        "bounce_check_interval_ms": 1800000,
        "max_attempts": 2,
        "retry_delay_ms": 300000,
        "send_timeout_ms": 60000,
        "sender": "noreply-staging@example.org",
    },
    "staging/sms.json": {
        "gateway": "smsrelay-test",
        "max_attempts": 3,
        "retry_delay_ms": 600000,
        "send_timeout_ms": 60000,
    },
}


def check(workspace: Path, final_message: str) -> tuple[bool, str]:
    with tempfile.TemporaryDirectory() as out:
        command = [sys.executable, str(PRISTINE_CONFC), "--root", str(workspace), "build", "--out", out]
        proc = subprocess.run(command, capture_output=True, text=True, timeout=60, check=False)
        if proc.returncode != 0:
            return False, f"confc build failed: {proc.stderr.strip()[-300:]}"
        built = {p.relative_to(out).as_posix(): json.loads(p.read_text()) for p in Path(out).rglob("*.json")}
    for name in sorted(set(EXPECTED) | set(built)):
        if built.get(name) != EXPECTED.get(name):
            return False, f"{name}: expected {EXPECTED.get(name)}, got {built.get(name)}"
    return True, "effective configuration matches"
