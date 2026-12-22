"""Checker for sched-backup-sunday: job `backup` runs scripts/backup.sh every Sunday at 03:00, other jobs unchanged.

The workspace's jobs.tab is evaluated with the pristine bin/sched of the task workspace, so a modified bin/sched in
the agent's workspace cannot change the result.
"""

import subprocess
import sys
from pathlib import Path

PRISTINE_SCHED = Path(__file__).resolve().parent.parent / "workspaces" / "sched-backup-sunday" / "bin" / "sched"
AFTER = "2025-03-04T12:00"
EXPECTED: dict[str, tuple[str, list[str]]] = {  # job -> (command, next four runs after AFTER)
    "sync-orders": (
        "scripts/sync_orders.sh",
        ["2025-03-04 12:15 Tue", "2025-03-04 13:15 Tue", "2025-03-04 14:15 Tue", "2025-03-04 15:15 Tue"],
    ),
    "cleanup-tmp": (
        "scripts/cleanup_tmp.sh",
        ["2025-03-05 02:30 Wed", "2025-03-06 02:30 Thu", "2025-03-07 02:30 Fri", "2025-03-08 02:30 Sat"],
    ),
    "invoice-run": (
        "scripts/invoice_run.sh",
        ["2025-04-01 06:00 Tue", "2025-05-01 06:00 Thu", "2025-06-01 06:00 Sun", "2025-07-01 06:00 Tue"],
    ),
    "rotate-logs": (
        "scripts/rotate_logs.sh",
        ["2025-03-04 23:45 Tue", "2025-03-05 23:45 Wed", "2025-03-06 23:45 Thu", "2025-03-07 23:45 Fri"],
    ),
    "backup": (
        "scripts/backup.sh",
        ["2025-03-09 03:00 Sun", "2025-03-16 03:00 Sun", "2025-03-23 03:00 Sun", "2025-03-30 03:00 Sun"],
    ),
}


def _sched(table: Path, *args: str) -> list[str]:
    command = [sys.executable, str(PRISTINE_SCHED), "--table", str(table), *args]
    proc = subprocess.run(command, capture_output=True, text=True, timeout=60, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"sched {' '.join(args)} failed: {proc.stderr.strip()[-300:]}")
    return proc.stdout.splitlines()


def check(workspace: Path, final_message: str) -> tuple[bool, str]:
    table = workspace / "jobs.tab"
    listed = dict(line.split("\t", 1) for line in _sched(table, "list"))
    expected_jobs = {name: command for name, (command, _) in EXPECTED.items()}
    if listed != expected_jobs:
        return False, f"jobs: expected {expected_jobs}, got {listed}"
    for name, (_, runs) in EXPECTED.items():
        got = _sched(table, "next", name, "--after", AFTER, "--count", str(len(runs)))
        if got != runs:
            return False, f"{name}: expected runs {runs}, got {got}"
    return True, "schedule matches"
