from collections.abc import Mapping
from typing import Any

import pytest
from silly_questions.daemon.client import DaemonError, DaemonUnavailable

from gambler.memory import available, reported_in
from tests.conftest import T0


class FakeDaemon:
    def __init__(self, answer: Any) -> None:
        self.answer = answer

    def call(self, op: str, args: Mapping[str, Any]) -> Any:
        assert (op, args) in [("health", {}), ("get", {"id": "lesson_a"})]
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def test_only_checked_situations_count_as_reported() -> None:
    cases = [
        {"began_at": "2027-01-01T00:00:00.000Z", "verification": "logic"},
        {"began_at": "2027-01-02T00:00:00.000Z", "verification": "self"},
    ]
    assert reported_in(FakeDaemon({"evidence_cases": cases}))("lesson_a") == {T0}


def test_an_unknown_lesson_is_not_an_empty_one() -> None:
    assert reported_in(FakeDaemon(DaemonError("invalid", "unknown id")))("lesson_a") is None


def test_a_missing_daemon_is_not_an_unknown_lesson() -> None:
    with pytest.raises(DaemonUnavailable):
        reported_in(FakeDaemon(DaemonUnavailable("x")))("lesson_a")


@pytest.mark.parametrize(
    ("answer", "expected"),
    [({"status": "ok"}, True), (DaemonUnavailable("x"), False), (DaemonError("internal", "x"), False)],
)
def test_availability(answer: Any, expected: bool) -> None:
    assert available(FakeDaemon(answer)) is expected
