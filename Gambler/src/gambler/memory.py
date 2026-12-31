"""Read-only questions to the memory daemon of SillyQuestions."""

from collections.abc import Mapping
from datetime import datetime
from typing import Any, Protocol

from silly_questions.daemon.client import DaemonError, DaemonUnavailable

from gambler.book import parse
from gambler.forecasts import Reported

TIMEOUT_S = 10.0
_CHECKED = frozenset({"logic", "human"})  # the memory counts nothing else


class Client(Protocol):
    def call(self, op: str, args: Mapping[str, Any]) -> Any: ...


def available(client: Client) -> bool:
    try:
        client.call("health", {})
    except DaemonUnavailable, DaemonError:
        return False
    return True


def reported_in(client: Client) -> Reported:
    """Which situations the memory already has as checked evidence of a lesson."""

    def reported(lesson_id: str) -> set[datetime] | None:
        try:
            lesson = client.call("get", {"id": lesson_id})
        except DaemonError:
            return None  # no such lesson
        return {
            parse(case["began_at"]).replace(microsecond=0)
            for case in lesson["evidence_cases"]
            if case["verification"] in _CHECKED
        }

    return reported
