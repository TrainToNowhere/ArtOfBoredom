"""A fake ``kraken`` process that replays answers recorded from version 0.6.0."""

import hashlib
import json
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from gambler.kraken import Kraken

FIXTURES = Path(__file__).parent / "fixtures" / "kraken"


def recorded(name: str) -> str:
    return (FIXTURES / f"{name}.json").read_text(encoding="utf-8")


class FakeRunner:
    """Answers each call with the next prepared answer and keeps the calls."""

    def __init__(self, *answers: str | Exception | tuple[int, str]) -> None:
        self.answers = list(answers)
        self.calls: list[list[str]] = []
        self.options: list[dict[str, Any]] = []

    def __call__(self, argv: Sequence[str], **options: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append(list(argv)[1:])
        self.options.append(options)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        code, text = answer if isinstance(answer, tuple) else (0, answer)
        return subprocess.CompletedProcess(argv, code, stdout=text, stderr="")


def error(message: str) -> tuple[int, str]:
    return 1, json.dumps({"error": "validation", "message": message})


def fake_kraken(tmp_path: Path, runner: Any) -> Kraken:
    binary = tmp_path / "kraken"
    binary.write_bytes(b"binary")
    return Kraken(binary, tmp_path / "home", runner=runner, sha256=hashlib.sha256(b"binary").hexdigest())
