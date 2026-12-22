import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def flagctl(*args: str) -> str:
    proc = subprocess.run(
        [sys.executable, str(ROOT / "bin" / "flagctl"), *args], cwd=ROOT, capture_output=True, text=True, check=True
    )
    return proc.stdout


class AppFlagsTest(unittest.TestCase):
    def test_flags_are_valid(self) -> None:
        flagctl("check")

    def test_every_flag_has_an_owning_team(self) -> None:
        flags = json.loads(flagctl("dump"))
        self.assertEqual(sorted(flags), ["biometric-login", "new-onboarding", "offline-mode", "push-reminders"])
        for name, flag in flags.items():
            self.assertTrue(flag["owner"].startswith("team-"), name)


if __name__ == "__main__":
    unittest.main()
