"""PostToolUse hook: report memory tool calls (never blocks a tool, never prints)."""

import sys
from collections.abc import Mapping
from typing import Any

from silly_questions.hooks.common import run_hook
from silly_questions.hooks.tool_report import report


def handle(payload: Mapping[str, Any]) -> None:
    report(payload, "post")


def main() -> int:
    return run_hook("post_tool_use", handle)


if __name__ == "__main__":
    sys.exit(main())
