"""Stop hook: capture the transcript and, once per due report, ask the reasoner to brief the memory subagent.

While a ``memory`` subagent is still running (``background_tasks`` of the hook input), the reasoner is not reminded: the
subagent is the report being handled. The status strings of background tasks are not documented, so only clearly
finished ones (``completed``, ``failed``, ``stopped``, ``killed``, ``cancelled``) count as not running; every other
status, including a missing one, counts as running. A missing or malformed ``background_tasks`` changes nothing.
"""

import sys
from collections.abc import Mapping
from typing import Any

from silly_questions.hooks.common import client, run_hook

FINISHED_STATUSES = frozenset({"completed", "failed", "stopped", "killed", "cancelled"})
REMINDER = (
    "Before finishing, give the memory subagent a short report of this task: the task itself, the outcome, how the "
    "outcome was verified, and which memory items helped or misled."
)


def memory_is_running(payload: Mapping[str, Any]) -> bool:
    tasks = payload.get("background_tasks")
    if not isinstance(tasks, list):
        return False
    return any(
        isinstance(task, dict)
        and task.get("type") == "subagent"
        and task.get("agent_type") == "memory"
        and str(task.get("status")).lower() not in FINISHED_STATUSES
        for task in tasks
    )


def handle(payload: Mapping[str, Any]) -> dict[str, Any] | None:
    session_id = payload["session_id"]
    daemon = client()
    capture_args = {"session_id": session_id, "transcript_path": payload["transcript_path"]}
    if "last_assistant_message" in payload:
        capture_args["last_assistant_message"] = payload["last_assistant_message"]
    daemon.call("capture", capture_args)
    if payload.get("stop_hook_active") is True or memory_is_running(payload):
        return None  # after a block: never block twice; while the memory subagent runs: it is the report
    if daemon.call("report_due", {"session_id": session_id})["due"] is True:
        return {"decision": "block", "reason": REMINDER}
    return None


def main() -> int:
    return run_hook("stop", handle)


if __name__ == "__main__":
    sys.exit(main())
