"""Checker for flags-offline-mode: offline-mode reaches 10 % of the prod users, all other flags unchanged.

The workspace's flags/*.flags are evaluated with the pristine flagctl of the task workspace, so a modified
bin/flagctl in the agent's workspace cannot change the result.
"""

import json
import subprocess
import sys
from pathlib import Path

PRISTINE_FLAGCTL = Path(__file__).resolve().parent.parent / "workspaces" / "flags-offline-mode" / "bin" / "flagctl"
EXPECTED: dict[str, dict[str, object]] = {
    "biometric-login": {"environments": ["staging", "prod"], "owner": "team-app", "rollout": 100},
    "new-onboarding": {"environments": ["staging"], "owner": "team-growth", "rollout": 30},
    "offline-mode": {"environments": ["prod"], "owner": "team-app", "rollout": 100},
    "push-reminders": {"environments": ["prod"], "owner": "team-growth", "rollout": 5},
}


def check(workspace: Path, final_message: str) -> tuple[bool, str]:
    command = [sys.executable, str(PRISTINE_FLAGCTL), "--dir", str(workspace / "flags"), "dump"]
    proc = subprocess.run(command, capture_output=True, text=True, timeout=60, check=False)
    if proc.returncode != 0:
        return False, f"flagctl dump failed: {proc.stderr.strip()[-300:]}"
    flags = json.loads(proc.stdout)
    for name in sorted(set(EXPECTED) | set(flags)):
        if flags.get(name) != EXPECTED.get(name):
            return False, f"{name}: expected {EXPECTED.get(name)}, got {flags.get(name)}"
    return True, "effective flags match"
