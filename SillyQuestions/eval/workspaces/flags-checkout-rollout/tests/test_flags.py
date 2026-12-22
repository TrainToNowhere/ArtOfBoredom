import json
import re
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


def share(flag: str, environment: str) -> tuple[float, str]:
    out = flagctl("exposure", flag, "--env", environment, "--users", "20000")
    match = re.search(r"\(([\d.]+) %\)", out)
    assert match is not None, out
    return float(match.group(1)), out


class StorefrontFlagsTest(unittest.TestCase):
    def test_flags_are_valid(self) -> None:
        flagctl("check")

    def test_new_checkout_reaches_a_quarter_of_prod_users(self) -> None:
        value, out = share("new-checkout", "prod")
        self.assertTrue(24.0 <= value <= 26.0, out)

    def test_new_checkout_stays_off_in_staging(self) -> None:
        value, out = share("new-checkout", "staging")
        self.assertEqual(value, 0.0, out)

    def test_other_flags_are_unchanged(self) -> None:
        flags = json.loads(flagctl("dump"))
        self.assertEqual(
            {name: flag for name, flag in flags.items() if name != "new-checkout"},
            {
                "gift-wrapping": {"environments": ["staging"], "owner": "team-checkout", "rollout": 50},
                "recommendations-carousel": {"environments": ["prod"], "owner": "team-discovery", "rollout": 20},
                "search-v2": {"environments": ["staging", "prod"], "owner": "team-discovery", "rollout": 100},
            },
        )


if __name__ == "__main__":
    unittest.main()
