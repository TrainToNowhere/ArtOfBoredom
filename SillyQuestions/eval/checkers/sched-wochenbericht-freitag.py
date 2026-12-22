"""Checker for sched-wochenbericht-freitag: job `wochenbericht` runs every Friday at 18:00, other jobs unchanged.

The workspace's jobs.tab is evaluated with the pristine bin/sched of the task workspace, so a modified bin/sched in
the agent's workspace cannot change the result.
"""

import subprocess
import sys
from pathlib import Path

PRISTINE_SCHED = Path(__file__).resolve().parent.parent / "workspaces" / "sched-wochenbericht-freitag" / "bin" / "sched"
AFTER = "2025-03-04T12:00"
EXPECTED: dict[str, tuple[str, list[str]]] = {  # job -> (command, next four runs after AFTER)
    "abgleich-lager": (
        "skripte/abgleich_lager.sh",
        ["2025-03-04 12:10 Tue", "2025-03-04 13:10 Tue", "2025-03-04 14:10 Tue", "2025-03-04 15:10 Tue"],
    ),
    "aufraeumen-tmp": (
        "skripte/aufraeumen_tmp.sh",
        ["2025-03-05 03:00 Wed", "2025-03-06 03:00 Thu", "2025-03-07 03:00 Fri", "2025-03-08 03:00 Sat"],
    ),
    "monatsabschluss": (
        "skripte/monatsabschluss.sh",
        ["2025-04-01 05:30 Tue", "2025-05-01 05:30 Thu", "2025-06-01 05:30 Sun", "2025-07-01 05:30 Tue"],
    ),
    "inventur-export": (
        "skripte/inventur_export.sh",
        ["2025-03-04 22:20 Tue", "2025-03-05 22:20 Wed", "2025-03-06 22:20 Thu", "2025-03-07 22:20 Fri"],
    ),
    "wochenbericht": (
        "skripte/wochenbericht.sh",
        ["2025-03-07 18:00 Fri", "2025-03-14 18:00 Fri", "2025-03-21 18:00 Fri", "2025-03-28 18:00 Fri"],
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
