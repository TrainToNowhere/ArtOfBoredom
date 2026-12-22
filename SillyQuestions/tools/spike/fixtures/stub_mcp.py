"""Spike MCP server (raw JSON-RPC over stdio) with one tool `ping` that returns `pong-<server>`.

Usage: stub_mcp.py <log_path> <server_name>

Logs its start (pid, filtered env, parent chain), `initialize` params, every `tools/call` params
(including `_meta`) and its exit to a JSONL log. Throw-away fixture for tools/spike/check_claude_code.sh.
"""

import json
import os
import sys
import time

from hook import ancestor_exes, filtered_env


def log(log_path: str, server: str, event: str, **fields: object) -> None:
    entry = {"server": server, "event": event, "pid": os.getpid(), "t": time.time(), **fields}
    with open(log_path, "a") as handle:
        handle.write(json.dumps(entry) + "\n")


def reply(message_id: object, result: object = None, error: object = None) -> None:
    payload: dict[str, object] = {"jsonrpc": "2.0", "id": message_id}
    if error is not None:
        payload["error"] = error
    else:
        payload["result"] = result
    sys.stdout.write(json.dumps(payload) + "\n")
    sys.stdout.flush()


def handle(log_path: str, server: str, message: dict[str, object]) -> None:
    method = message.get("method")
    params = message.get("params") or {}
    if "id" not in message:
        return  # notification
    message_id = message["id"]
    if method == "initialize":
        log(log_path, server, "initialize", params=params)
        version = params.get("protocolVersion", "2025-06-18") if isinstance(params, dict) else "2025-06-18"
        reply(
            message_id,
            {"protocolVersion": version, "capabilities": {"tools": {}}, "serverInfo": {"name": server, "version": "0"}},
        )
    elif method == "tools/list":
        tool = {
            "name": "ping",
            "description": "Spike test tool. Returns pong.",
            "inputSchema": {"type": "object", "properties": {}},
        }
        reply(message_id, {"tools": [tool]})
    elif method == "tools/call":
        log(log_path, server, "tools/call", params=params)
        reply(message_id, {"content": [{"type": "text", "text": f"pong-{server}"}]})
    elif method == "ping":
        reply(message_id, {})
    else:
        reply(message_id, error={"code": -32601, "message": f"method not found: {method}"})


def main() -> int:
    log_path, server = sys.argv[1], sys.argv[2]
    log(log_path, server, "start", argv=sys.argv, env=filtered_env(), ancestors=ancestor_exes())
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except ValueError:
            continue
        if isinstance(message, dict):
            handle(log_path, server, message)
    log(log_path, server, "exit")
    return 0


if __name__ == "__main__":
    sys.exit(main())
