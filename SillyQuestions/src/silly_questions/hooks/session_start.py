"""SessionStart hook: register the session with the Claude Code version."""

import os
import sys
from collections.abc import Mapping
from typing import Any

from silly_questions.hooks.common import claude_code_version, client, run_hook


def handle(payload: Mapping[str, Any]) -> None:
    client().call(
        "register_session",
        {
            "session_id": payload["session_id"],
            "cc_version": claude_code_version(os.environ),
            "agent_type": payload["agent_type"],
            "transcript_path": payload["transcript_path"],
        },
    )


def main() -> int:
    return run_hook("session_start", handle)


if __name__ == "__main__":
    sys.exit(main())
