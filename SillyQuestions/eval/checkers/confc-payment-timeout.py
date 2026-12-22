"""Checker for confc-payment-timeout: payment prod request timeout 90 s, everything else unchanged.

The workspace's services/*.conf are compiled with the pristine confc of the task workspace, so a modified
bin/confc in the agent's workspace cannot change the result.
"""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

PRISTINE_CONFC = Path(__file__).resolve().parent.parent / "workspaces" / "confc-payment-timeout" / "bin" / "confc"
EXPECTED: dict[str, dict[str, object]] = {
    "prod/catalog.json": {
        "cache_ttl_ms": 3600000,
        "page_size": 50,
        "request_timeout_ms": 60000,
        "search_backend": "opensearch",
    },
    "prod/payment.json": {
        "log_level": "info",
        "max_retries": 5,
        "provider": "paygate-live",
        "request_timeout_ms": 90000,
        "retry_delay_ms": 120000,
    },
    "staging/catalog.json": {
        "cache_ttl_ms": 900000,
        "page_size": 50,
        "request_timeout_ms": 60000,
        "search_backend": "opensearch",
    },
    "staging/payment.json": {
        "log_level": "debug",
        "max_retries": 3,
        "provider": "paygate-sandbox",
        "request_timeout_ms": 180000,
        "retry_delay_ms": 120000,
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
