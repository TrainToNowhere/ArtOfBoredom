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

    def test_backup_runs_on_sunday_at_three(self) -> None:
        self.assertIn("backup\tscripts/backup.sh", sched("list"))
        runs = [line[:16] for line in sched("next", "backup", "--after", "2025-03-04T12:00", "--count", "2")]
        self.assertEqual(runs, ["2025-03-09 03:00", "2025-03-16 03:00"])


if __name__ == "__main__":
    unittest.main()
