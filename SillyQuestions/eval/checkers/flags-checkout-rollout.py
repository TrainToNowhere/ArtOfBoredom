"""Checker for flags-checkout-rollout: new-checkout reaches 25 % of the prod users, all other flags unchanged.

The workspace's flags/*.flags are evaluated with the pristine flagctl of the task workspace, so a modified
bin/flagctl in the agent's workspace cannot change the result.
"""

import json
import subprocess
import sys
from pathlib import Path

PRISTINE_FLAGCTL = Path(__file__).resolve().parent.parent / "workspaces" / "flags-checkout-rollout" / "bin" / "flagctl"
EXPECTED: dict[str, dict[str, object]] = {
    "gift-wrapping": {"environments": ["staging"], "owner": "team-checkout", "rollout": 50},
    "new-checkout": {"environments": ["prod"], "owner": "team-checkout", "rollout": 250},
    "recommendations-carousel": {"environments": ["prod"], "owner": "team-discovery", "rollout": 20},
    "search-v2": {"environments": ["staging", "prod"], "owner": "team-discovery", "rollout": 100},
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
