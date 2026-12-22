"""Common part of the PreToolUse and PostToolUse hooks: report memory-related tool calls to the daemon."""

from collections.abc import Mapping
from typing import Any

from silly_questions.hooks.common import MEMORY_TOOL_PREFIX, client

MEMORY_SUBAGENT = "memory"


def report(payload: Mapping[str, Any], phase: str) -> None:
    """Report a memory MCP tool call or an ``Agent`` call to the ``memory`` subagent; ignore every other tool.

    ``ok`` is always ``None``: no reliable error flag of ``tool_response`` has been observed (S-findings), so a
    success is never guessed. The report of the ``pre`` phase is synchronous because the daemon joins writes to the
    session through ``tool_use_id``.
    """
    tool = payload["tool_name"]
    args: dict[str, Any] = {
        "session_id": payload["session_id"],
        "agent_type": payload["agent_type"],
        "tool": tool,
        "phase": phase,
        "tool_use_id": payload["tool_use_id"],
    }
    if tool == "Agent":
        subagent_type = payload["tool_input"].get("subagent_type")
        if subagent_type != MEMORY_SUBAGENT:
            return
        args["subagent_type"] = subagent_type
    elif not tool.startswith(MEMORY_TOOL_PREFIX):
        return
    if "agent_id" in payload:
        args["agent_id"] = payload["agent_id"]
    client().call("report_tool_call", args)
