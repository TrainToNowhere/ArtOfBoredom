"""Launcher of reasoner sessions: ``bin/sq-reasoner [claude arguments]``.

Builds the inline ``--agents`` JSON from ``agents/*.md`` (YAML frontmatter + prompt body) and replaces itself with
``claude --agent reasoner``. Only sessions started this way get the memory hooks and the memory MCP server; nothing is
written to Claude Code's own configuration (``~/.claude``, ``~/.claude.json``, ``.mcp.json``, ``.claude/``).

Security:

- Placeholders (``{python}``, ``{data_dir}``, ``{profile}``) are replaced in the frontmatter only, in one pass, so an
  inserted value is never scanned again. The prompt body is never touched; an unknown placeholder is an error. Hook
  commands are shell strings, so values inserted there are shell-quoted.
- The JSON is built with ``json.dumps`` only. Before it is returned, the agent definitions are checked: hooks only on
  the reasoner, the memory server never on the reasoner, memory tools disallowed for the reasoner, and an agent that
  gets the memory server is limited to memory tools.
- Every ``CLAUDE*`` variable and ``AI_AGENT`` is dropped (fail closed), except the user configuration in
  ``USER_CONFIG_VARIABLES``. An enclosing Claude Code session sets more variables for its children than are documented
  (observed: a messaging socket and token), and none of them may reach the reasoner session.
- ``CLAUDE_CODE_FORK_SUBAGENT=0`` is set: otherwise custom subagents start in the background and the interactive
  session does not wait for the memory subagent's answer (https://code.claude.com/docs/en/sub-agents, "Let Claude
  wait for a subagent").
- ``--strict-mcp-config`` is always passed: only MCP servers defined inline in the agents (the memory server) are
  loaded, so no project or user MCP server can shadow ``silly_questions``.
- ``config/reasoner-settings.json`` is always passed, and arguments that would replace it are refused, because
  ``--setting-sources project,local`` drops the user's settings and with them the user's deny rules.
"""

import json
import os
import re
import shlex
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import yaml

from silly_questions.config import load_settings
from silly_questions.daemon.client import DaemonClient, DaemonError, DaemonUnavailable

REPO = Path(__file__).resolve().parents[2]
MAIN_AGENT = "reasoner"
MEMORY_SERVER = "silly_questions"
MEMORY_TOOL_PREFIX = f"mcp__{MEMORY_SERVER}__"
MEMORY_TOOLS_GLOB = f"{MEMORY_TOOL_PREFIX}*"
MAX_AGENTS_BYTES = 120 * 1024  # Linux limits one argv string to 128 KiB (MAX_ARG_STRLEN)
CONTROLLED_FLAGS = frozenset(
    {"--agents", "--agent", "--settings", "--setting-sources", "--strict-mcp-config", "--mcp-config"}
)
HEALTH_TIMEOUT_S = 1.0
SCRUBBED_PREFIX = "CLAUDE"
SCRUBBED_VARIABLES = frozenset({"AI_AGENT"})
USER_CONFIG_VARIABLES = frozenset({"CLAUDE_CONFIG_DIR", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX"})

_FRONTMATTER = re.compile(r"\A---\n(.*?)\n---\n(.*)\Z", re.DOTALL)
_PLACEHOLDER = re.compile(r"\{([A-Za-z_]\w*)\}")
_MARKERS = ("<!-- memory:start -->", "<!-- memory:end -->")
_MEMORY_SECTION = re.compile(
    rf"^[ \t]*{re.escape(_MARKERS[0])}[ \t]*\n(.*?)^[ \t]*{re.escape(_MARKERS[1])}[ \t]*$\n?", re.MULTILINE | re.DOTALL
)


def agents_json(profiles: Mapping[str, Path], *, python: Path, data_dir: Path, with_memory: bool = True) -> str:
    """The inline ``--agents`` JSON: one definition per agent name, the profile file's stem as ``{profile}``.

    ``with_memory=False`` (evaluation arm A) keeps only the reasoner, without hooks, without the memory section of its
    prompt and without ``mcp__`` tool entries. Raises ``ValueError`` for a malformed or unsafe profile and above
    120 KiB.
    """
    if not with_memory:
        if MAIN_AGENT not in profiles:
            raise ValueError(f"a run without memory needs the {MAIN_AGENT!r} profile")
        profiles = {MAIN_AGENT: profiles[MAIN_AGENT]}
    values = {"python": str(python), "data_dir": str(data_dir)}
    agents = {name: _definition(path, values, with_memory) for name, path in profiles.items()}
    _check(agents, with_memory)
    try:
        text = json.dumps(agents, separators=(",", ":"))
    except TypeError as exc:  # e.g. an unquoted date in the YAML frontmatter
        raise ValueError(f"a profile holds a value that is not JSON: {exc}") from exc
    size = len(text.encode("utf-8"))
    if size > MAX_AGENTS_BYTES:
        raise ValueError(f"the agents JSON has {size} bytes; the limit is 120 KiB (one argument may have 128 KiB)")
    return text


def scrubbed_env(env: Mapping[str, str], *, data_dir: Path) -> dict[str, str]:
    """``env`` without inherited Claude Code variables, with ``SQ_DATA_DIR`` set to ``data_dir`` and fork mode off."""
    kept = {key: value for key, value in env.items() if not _scrubbed(key)}
    kept["SQ_DATA_DIR"] = str(data_dir)
    kept["CLAUDE_CODE_FORK_SUBAGENT"] = "0"  # foreground subagents: the reasoner waits for the memory answer
    return kept


def _scrubbed(key: str) -> bool:
    if key in USER_CONFIG_VARIABLES:
        return False
    return key in SCRUBBED_VARIABLES or key.startswith(SCRUBBED_PREFIX)


def command(argv: Sequence[str], *, agents: str, settings_file: Path) -> list[str]:
    """The ``claude`` command line; ``argv`` is appended. Refuses arguments that would replace the launcher's flags."""
    for arg in argv:
        flag = arg.split("=", 1)[0]
        if flag in CONTROLLED_FLAGS:
            raise ValueError(f"{flag} is set by the launcher and cannot be passed")
    return [
        "claude",
        "--agents",
        agents,
        "--agent",
        MAIN_AGENT,
        "--setting-sources",
        "project,local",
        "--strict-mcp-config",
        "--settings",
        str(settings_file),
        *argv,
    ]


def main(argv: Sequence[str]) -> int:
    """Build agents, environment and command, then replace this process with ``claude``."""
    try:
        settings_file = REPO / "config" / "reasoner-settings.json"
        if not settings_file.is_file():
            raise ValueError(f"the settings file with the safety rules is missing: {settings_file}")
        data_dir = load_settings(os.environ).data_dir.absolute()
        profiles = {name: REPO / "agents" / f"{name}.md" for name in (MAIN_AGENT, "memory")}
        agents = agents_json(profiles, python=REPO / ".venv" / "bin" / "python", data_dir=data_dir)
        cmd = command(argv, agents=agents, settings_file=settings_file)
    except (ValueError, OSError) as exc:
        print(f"sq-reasoner: error: {exc}", file=sys.stderr)
        return 2
    env = scrubbed_env(os.environ, data_dir=data_dir)
    socket_path = load_settings(env).socket_path
    if not _daemon_answers(socket_path):
        print(
            f"sq-reasoner: warning: the memory daemon does not answer at {socket_path}. The session starts without "
            f"memory (hooks stay silent, memory tools fail). Start it with `make daemon-start` in {REPO}.",
            file=sys.stderr,
        )
    try:
        os.execvpe("claude", cmd, env)  # noqa: S606, S607 - fixed argv; `claude` is looked up on PATH on purpose
    except OSError as exc:
        print(f"sq-reasoner: error: cannot start claude: {exc}", file=sys.stderr)
        return 127


def _definition(path: Path, values: Mapping[str, str], with_memory: bool) -> dict[str, Any]:
    frontmatter, body = _read_profile(path)
    frontmatter.pop("name", None)  # the agent name is the JSON key
    values = {**values, "profile": path.stem}
    definition = {key: _resolve(value, values, shell=key == "hooks") for key, value in frontmatter.items()}
    for field in ("tools", "disallowedTools"):
        if field in definition:
            definition[field] = _tool_list(definition[field])
    if not with_memory:
        definition.pop("hooks", None)
        if "tools" in definition:  # an emptied list stays: no `tools` would mean all tools
            definition["tools"] = [tool for tool in definition["tools"] if not tool.startswith("mcp__")]
        kept = [tool for tool in definition.pop("disallowedTools", []) if not tool.startswith("mcp__")]
        if kept:
            definition["disallowedTools"] = kept
    definition["prompt"] = _prompt(body, with_memory)
    return definition


def _read_profile(path: Path) -> tuple[dict[str, Any], str]:
    match = _FRONTMATTER.match(path.read_text(encoding="utf-8"))
    if match is None:
        raise ValueError(f"{path}: no YAML frontmatter between '---' lines")
    try:
        frontmatter = yaml.safe_load(match.group(1))
    except yaml.YAMLError as exc:
        raise ValueError(f"{path}: invalid YAML frontmatter") from exc
    if not isinstance(frontmatter, dict):
        raise ValueError(f"{path}: the frontmatter is not a mapping")
    return frontmatter, match.group(2)


def _resolve(value: Any, values: Mapping[str, str], *, shell: bool) -> Any:
    """Replace known placeholders in every string of ``value``; values are shell-quoted if ``shell``."""
    if isinstance(value, str):

        def replace(match: re.Match[str]) -> str:
            name = match.group(1)
            if name not in values:
                raise ValueError(f"unknown placeholder {match.group(0)}")
            return shlex.quote(values[name]) if shell else values[name]

        return _PLACEHOLDER.sub(replace, value)
    if isinstance(value, list):
        return [_resolve(item, values, shell=shell) for item in value]
    if isinstance(value, dict):
        return {key: _resolve(item, values, shell=shell) for key, item in value.items()}
    return value


def _tool_list(value: Any) -> list[str]:
    """Tools as a list; Claude Code also accepts a comma-separated string."""
    if isinstance(value, str):
        return [tool.strip() for tool in value.split(",") if tool.strip()]
    if isinstance(value, list) and all(isinstance(tool, str) for tool in value):
        return list(value)
    raise ValueError(f"a tool list must be a string or a list of strings, got {value!r}")


def _prompt(body: str, with_memory: bool) -> str:
    """The prompt body; memory sections are unwrapped (``with_memory``) or removed."""
    text = _MEMORY_SECTION.sub(lambda match: match.group(1) if with_memory else "", body)
    if any(marker in text for marker in _MARKERS):
        raise ValueError("unbalanced or misplaced memory section markers")
    return re.sub(r"\n{3,}", "\n\n", text).strip() + "\n"


def _memory_server_names(definition: Mapping[str, Any]) -> set[str]:
    servers = definition.get("mcpServers", [])
    if not isinstance(servers, list):
        raise ValueError("mcpServers must be a list of server names or {name: config} entries")
    names: set[str] = set()
    for entry in servers:
        if isinstance(entry, str):
            names.add(entry)
        elif isinstance(entry, dict):
            names.update(entry)
        else:
            raise ValueError(f"invalid mcpServers entry {entry!r}")
    return names & {MEMORY_SERVER}


def _check(agents: Mapping[str, Mapping[str, Any]], with_memory: bool) -> None:
    """Refuse definitions that would let the reasoner reach the memory, or that fire hooks twice."""
    for name, definition in agents.items():
        if "hooks" in definition and name != MAIN_AGENT:
            raise ValueError(f"agent {name!r}: hooks belong to {MAIN_AGENT!r} only (they would fire twice)")
        if _memory_server_names(definition):
            if name == MAIN_AGENT:
                raise ValueError(f"agent {name!r} must not get the {MEMORY_SERVER} server")
            tools = definition.get("tools")
            if tools is None or not all(tool.startswith(MEMORY_TOOL_PREFIX) for tool in tools):
                raise ValueError(f"agent {name!r} gets the {MEMORY_SERVER} server, so it may only have memory tools")
    reasoner = agents.get(MAIN_AGENT)
    if with_memory and reasoner is not None and MEMORY_TOOLS_GLOB not in reasoner.get("disallowedTools", []):
        raise ValueError(f"agent {MAIN_AGENT!r} must disallow {MEMORY_TOOLS_GLOB}")


def _daemon_answers(socket_path: Path) -> bool:
    try:
        DaemonClient(socket_path, HEALTH_TIMEOUT_S).call("health", {})
    except (DaemonUnavailable, DaemonError):
        return False
    return True


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
