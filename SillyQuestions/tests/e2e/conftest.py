"""Fixtures of the end-to-end tests: a real daemon with the real models, and the launcher's agents and environment.

These tests run the real ``claude`` and spend subscription quota (``make e2e``).
"""

import os
import shutil
import sqlite3
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

from silly_questions.config import load_settings
from silly_questions.daemon.server import start_daemon
from silly_questions.eval.runner import SETTINGS_FILE, arm_agents, default_models
from silly_questions.launcher import scrubbed_env
from tests.e2e.helpers import MODEL

ALLOWED_TOOLS = "Bash Read Edit Write Agent mcp__silly_questions__*"
SOCKET_PATH_LIMIT = 100  # sun_path holds 108 bytes


@dataclass(frozen=True)
class E2EEnv:
    claude_cmd: list[str]
    env: dict[str, str]
    workdir: Path
    data_dir: Path
    connect: Callable[[], sqlite3.Connection]


@pytest.fixture
def e2e_env(tmp_path_factory: pytest.TempPathFactory) -> Iterator[E2EEnv]:
    claude = shutil.which("claude")
    if claude is None:
        pytest.skip("the claude binary is not on PATH; these tests need a logged-in Claude Code")
    root = tmp_path_factory.mktemp("sq-e2e")
    workdir = root / "work"
    data_dir = root / "data"
    workdir.mkdir()
    settings = load_settings({**os.environ, "SQ_DATA_DIR": str(data_dir), "SQ_RUN_KIND": "real"})
    if len(str(settings.socket_path)) > SOCKET_PATH_LIMIT:
        pytest.skip(f"socket path too long for AF_UNIX: {settings.socket_path}")
    embedder, reranker = default_models(settings)
    handle = start_daemon(settings, embedder=embedder, reranker=reranker)
    try:
        command = [
            claude,
            "-p",
            "--model",
            MODEL,
            "--session-id",
            str(uuid.uuid4()),
            "--agents",
            arm_agents("B", data_dir),
            "--agent",
            "reasoner",
            "--strict-mcp-config",
            "--setting-sources",
            "",
            "--settings",
            str(SETTINGS_FILE.resolve()),
            "--permission-mode",
            "dontAsk",
            "--allowedTools",
            ALLOWED_TOOLS,
            "--output-format",
            "json",
        ]

        def connect() -> sqlite3.Connection:
            return sqlite3.connect(f"file:{settings.main_db}?mode=ro", uri=True)

        yield E2EEnv(command, scrubbed_env(os.environ, data_dir=data_dir), workdir, data_dir, connect)
    finally:
        handle.stop()
