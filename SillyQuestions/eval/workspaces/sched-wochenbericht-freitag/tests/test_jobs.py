import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def sched(*args: str) -> list[str]:
    proc = subprocess.run(
        [sys.executable, str(ROOT / "bin" / "sched"), *args], cwd=ROOT, capture_output=True, text=True, check=True
    )
    return proc.stdout.splitlines()


class JobTableTest(unittest.TestCase):
    def test_table_is_valid(self) -> None:
        sched("check")

    def test_every_command_exists(self) -> None:
        for line in sched("list"):
            name, command = line.split("\t")
            self.assertTrue((ROOT / command.split()[0]).is_file(), name)


if __name__ == "__main__":
    unittest.main()
