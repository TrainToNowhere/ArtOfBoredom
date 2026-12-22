"""UserPromptSubmit hook: catch up the capture, then inject the hint (reasoner only)."""

import sys
import time
from collections.abc import Mapping
from typing import Any

from silly_questions.hooks.common import client, client_timeout_s, run_hook


def handle(payload: Mapping[str, Any]) -> dict[str, Any] | None:
    if payload["agent_type"] != "reasoner":
        return None  # the memory subagent never gets hints
    deadline = time.monotonic() + client_timeout_s()  # the whole hook is bounded, not each call
    session_id = payload["session_id"]
    client(max(deadline - time.monotonic(), 0.05)).call(
        "capture", {"session_id": session_id, "transcript_path": payload["transcript_path"]}
    )
    result = client(max(deadline - time.monotonic(), 0.05)).call(
        "hint", {"session_id": session_id, "prompt": payload["prompt"]}
    )
    if result["text"] is None:
        return None
    return {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": result["text"]}}


def main() -> int:
    return run_hook("user_prompt_submit", handle)


if __name__ == "__main__":
    sys.exit(main())
