import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def build() -> dict[str, dict[str, object]]:
    with tempfile.TemporaryDirectory() as out:
        subprocess.run(
            [sys.executable, str(ROOT / "bin" / "confc"), "build", "--out", out], check=True, capture_output=True
        )
        return {str(p.relative_to(out)): json.loads(p.read_text()) for p in Path(out).rglob("*.json")}


class BuildTest(unittest.TestCase):
    def test_every_service_builds_for_every_environment(self) -> None:
        self.assertEqual(
            sorted(build()),
            ["prod/mailer.json", "prod/sms.json", "staging/mailer.json", "staging/sms.json"],
        )

    def test_build_dir_is_up_to_date(self) -> None:
        for name, config in build().items():
            self.assertEqual(json.loads((ROOT / "build" / name).read_text()), config, name)


if __name__ == "__main__":
    unittest.main()
