"""Stop hook: capture the transcript and, once per due report, ask the reasoner to brief the memory subagent."""

import sys
from collections.abc import Mapping
from typing import Any

from silly_questions.hooks.common import client, run_hook

REMINDER = (
    "Before finishing, give the memory subagent a short report of this task: the task itself, the outcome, how the "
    "outcome was verified, and which memory items helped or misled."
)


def handle(payload: Mapping[str, Any]) -> dict[str, Any] | None:
    session_id = payload["session_id"]
    daemon = client()
    capture_args = {"session_id": session_id, "transcript_path": payload["transcript_path"]}
    if "last_assistant_message" in payload:
        capture_args["last_assistant_message"] = payload["last_assistant_message"]
    daemon.call("capture", capture_args)
    if payload.get("stop_hook_active") is True:
        return None  # the continuation after a block: never block twice
    if daemon.call("report_due", {"session_id": session_id})["due"] is True:
        return {"decision": "block", "reason": REMINDER}
    return None


def main() -> int:
    return run_hook("stop", handle)


if __name__ == "__main__":
    sys.exit(main())
