"""UserPromptSubmit hook: catch up the capture, then inject the hint (reasoner only).

A subagent's final report reaches the reasoner as a queued input starting with ``<agent-message `` and fires this hook
too: it is captured, but gets no hint, since it is not a user prompt.

The hint request carries ``deadline``, the wall-clock time (epoch seconds) at which this hook stops waiting for the
answer. The daemon drops a hint it finishes later, so that it never records a hint as shown that did not arrive.
"""

import sys
import time
from collections.abc import Mapping
from typing import Any

from silly_questions.hooks.common import client, client_timeout_s, run_hook

SUBAGENT_HAND_BACK = "<agent-message "  # how Claude Code queues a subagent's final report as the next input


def handle(payload: Mapping[str, Any]) -> dict[str, Any] | None:
    if payload["agent_type"] != "reasoner":
        return None  # the memory subagent never gets hints
    deadline = time.monotonic() + client_timeout_s()  # the whole hook is bounded, not each call
    session_id = payload["session_id"]
    client(max(deadline - time.monotonic(), 0.05)).call(
        "capture", {"session_id": session_id, "transcript_path": payload["transcript_path"]}
    )
    if payload["prompt"].startswith(SUBAGENT_HAND_BACK):
        return None  # a subagent's final report, queued as input: not a user prompt, so no hint
    budget = max(deadline - time.monotonic(), 0.05)
    hint_args = {"session_id": session_id, "prompt": payload["prompt"], "deadline": time.time() + budget}
    result = client(budget).call("hint", hint_args)
    if result["text"] is None:
        return None
    return {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": result["text"]}}


def main() -> int:
    return run_hook("user_prompt_submit", handle)


if __name__ == "__main__":
    sys.exit(main())
