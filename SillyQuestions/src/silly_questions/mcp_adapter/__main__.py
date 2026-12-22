"""``python -m silly_questions.mcp_adapter``: stdio MCP server for one agent; ``SQ_ACTOR`` names the agent."""

import os

from silly_questions.config import load_settings
from silly_questions.daemon.client import DaemonClient
from silly_questions.mcp_adapter.server import actor_from_env, build_server

CLIENT_TIMEOUT_S = 10.0


def main() -> None:
    settings = load_settings()
    server = build_server(lambda: DaemonClient(settings.socket_path, CLIENT_TIMEOUT_S), actor_from_env(os.environ))
    server.run("stdio")  # stdout carries the protocol: nothing else may print to it


if __name__ == "__main__":
    main()
