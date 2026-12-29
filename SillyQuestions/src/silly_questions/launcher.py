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
- ``--strict-mcp-config`` is always passed: besides the built-in Claude in Chrome (below), only MCP servers defined
  inline in the agents (the memory server) and the servers in the user's own list
  ``~/.config/silly-questions/mcp.json`` (passed with ``--mcp-config``) are loaded, so no project or other user MCP
  server can shadow ``silly_questions``. A listed server named ``silly_questions`` is refused, and so is a name with
  characters other than letters, digits, ``_`` and ``-``: Claude Code rewrites those in tool names, so the reasoner's
  ``mcp__<name>`` tool entry would silently match nothing.
- ``--chrome`` is always passed by ``main``: Claude in Chrome is a built-in MCP server, so ``--strict-mcp-config`` keeps
  it, and ``mcp__claude-in-chrome`` is added to the reasoner's tools. A listed server with that name is refused, because
  the settings file allows every tool of it without asking.
- The user skills are loaded with ``--add-dir`` of ``~/.config/silly-questions/skillhost``, whose ``.claude/skills`` is
  a symlink to the user skills folder. Deny rules in ``config/reasoner-settings.json`` keep the reasoner from editing
  the server list and the skills.
- ``config/reasoner-settings.json`` is always passed, and arguments that would replace it are refused, because
  ``--setting-sources project,local`` drops the user's settings and with them the user's deny rules.
- The settings file allows ``git commit`` and ``git push`` (no force push). How to use them is the user's
  decision: ``main`` appends the ``## Git`` section of the user ``CLAUDE.md`` to the reasoner's prompt.
"""

import json
import os
import re
import shlex
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Literal

import yaml

from silly_questions.config import load_settings
from silly_questions.daemon.client import DaemonClient, DaemonError, DaemonUnavailable

REPO = Path(__file__).resolve().parents[2]
MAIN_AGENT = "reasoner"
MEMORY_SERVER = "silly_questions"
MEMORY_TOOL_PREFIX = f"mcp__{MEMORY_SERVER}__"
MEMORY_TOOLS_GLOB = f"{MEMORY_TOOL_PREFIX}*"
CHROME_SERVER = "claude-in-chrome"
MAX_AGENTS_BYTES = 120 * 1024  # Linux limits one argv string to 128 KiB (MAX_ARG_STRLEN)
CONTROLLED_FLAGS = frozenset(
    {
        "--agents",
        "--agent",
        "--settings",
        "--setting-sources",
        "--strict-mcp-config",
        "--mcp-config",
        "--chrome",
        "--no-chrome",
    }
)
HEALTH_TIMEOUT_S = 1.0
SCRUBBED_PREFIX = "CLAUDE"
SCRUBBED_VARIABLES = frozenset({"AI_AGENT"})
USER_CONFIG_VARIABLES = frozenset({"CLAUDE_CONFIG_DIR", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX"})
PRIVATE_DIR_MODE = 0o700
MemoryMode = Literal["subagent", "notes", "none"]  # memory subagent, one notes file, or nothing

_FRONTMATTER = re.compile(r"\A---\n(.*?)\n---\n(.*)\Z", re.DOTALL)
_PLACEHOLDER = re.compile(r"\{([A-Za-z_]\w*)\}")
_SERVER_NAME = re.compile(r"[A-Za-z0-9_-]+")
_GIT_SECTION = re.compile(r"^## Git[ \t]*\n(.*?)(?=^##? |\Z)", re.MULTILINE | re.DOTALL)
_MARKERS = ("<!-- memory:start -->", "<!-- memory:end -->")
_NOTES_MARKERS = ("<!-- notes:start -->", "<!-- notes:end -->")


def _section_pattern(markers: tuple[str, str]) -> re.Pattern[str]:
    start, end = (re.escape(marker) for marker in markers)
    return re.compile(rf"^[ \t]*{start}[ \t]*\n(.*?)^[ \t]*{end}[ \t]*$\n?", re.MULTILINE | re.DOTALL)


_MEMORY_SECTION = _section_pattern(_MARKERS)
_NOTES_SECTION = _section_pattern(_NOTES_MARKERS)


def agents_json(
    profiles: Mapping[str, Path],
    *,
    python: Path,
    data_dir: Path,
    memory: MemoryMode = "subagent",
    extra_tools: Sequence[str] = (),
    git_rules: str = "",
) -> str:
    """The inline ``--agents`` JSON: one definition per agent name, the profile file's stem as ``{profile}``.

    ``memory="subagent"`` keeps all agents and hooks and the memory section of the reasoner's prompt. The other modes
    keep only the reasoner, without hooks and without ``mcp__`` tool entries: ``"notes"`` with the notes section of its
    prompt, ``"none"`` (evaluation arm A) with neither section. ``extra_tools`` are appended to the reasoner's tool list
    (a reasoner without one inherits all tools anyway). ``git_rules`` are appended to the reasoner's prompt as a section
    of their own. Raises ``ValueError`` for a malformed or unsafe profile and above 120 KiB.
    """
    if memory != "subagent":
        if MAIN_AGENT not in profiles:
            raise ValueError(f"memory mode {memory!r} needs the {MAIN_AGENT!r} profile")
        profiles = {MAIN_AGENT: profiles[MAIN_AGENT]}
    values = {"python": str(python), "data_dir": str(data_dir)}
    agents = {name: _definition(path, values, memory) for name, path in profiles.items()}
    reasoner = agents.get(MAIN_AGENT, {})
    if "tools" in reasoner:  # no tool list means all tools; appending would restrict it
        reasoner["tools"] = [*reasoner["tools"], *extra_tools]
    if git_rules:
        reasoner["prompt"] += f"\n## The user's git rules\n\n{git_rules}\n"
    _check(agents, memory)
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


def config_dir(env: Mapping[str, str]) -> Path:
    """The launcher's own configuration folder: the user's MCP server list and the skill host."""
    return Path(env["HOME"]) / ".config" / "silly-questions"


def claude_dir(env: Mapping[str, str]) -> Path:
    """The user configuration folder of Claude Code: ``$CLAUDE_CONFIG_DIR``, else ``~/.claude``."""
    if "CLAUDE_CONFIG_DIR" in env:
        return Path(env["CLAUDE_CONFIG_DIR"])
    return Path(env["HOME"]) / ".claude"


def user_git_rules(path: Path) -> str:
    """The content of the ``## Git`` section of the user ``CLAUDE.md``, empty if there is none.

    ``OSError`` and ``ValueError`` (not UTF-8) pass through.
    """
    if not path.exists():
        return ""
    match = _GIT_SECTION.search(path.read_text(encoding="utf-8"))
    return match.group(1).strip() if match is not None else ""


def user_mcp_servers(path: Path) -> list[str] | None:
    """The server names of the user's ``--mcp-config`` file, ``None`` if there is none.

    Raises ``ValueError`` (prefixed with the path) for a malformed file, a name Claude Code would rewrite in tool names,
    and a server that would shadow the memory server or Claude in Chrome. ``OSError`` passes through.
    """
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:  # JSONDecodeError and UnicodeDecodeError
        raise ValueError(f"{path}: not valid JSON ({exc})") from exc
    servers = data.get("mcpServers") if isinstance(data, dict) else None
    if not isinstance(servers, dict):
        raise ValueError(f"{path}: needs an object 'mcpServers' with one entry per server")
    for name in servers:
        if not _SERVER_NAME.fullmatch(name):
            raise ValueError(f"{path}: server name {name!r} may only hold letters, digits, '_' and '-'")
        if name == MEMORY_SERVER:
            raise ValueError(f"{path}: a server named {MEMORY_SERVER!r} would shadow the memory server")
        if name == CHROME_SERVER:
            raise ValueError(f"{path}: a server named {CHROME_SERVER!r} would shadow Claude in Chrome")
    return list(servers)


def skill_host(host: Path, skills: Path) -> Path | None:
    """``host`` with ``.claude/skills`` linked to ``skills``, for ``--add-dir``; ``None`` if ``skills`` is missing.

    ``host``'s parent (the launcher's configuration folder), ``host`` and ``host/.claude`` get mode ``0700``.
    """
    skills = skills.absolute()  # a relative target would resolve against the link's folder
    if not skills.is_dir():
        return None
    link = host / ".claude" / "skills"
    link.parent.mkdir(mode=PRIVATE_DIR_MODE, parents=True, exist_ok=True)
    for folder in (host.parent, host, link.parent):  # mkdir applies its mode to the last folder only
        folder.chmod(PRIVATE_DIR_MODE)
    if link.is_symlink():
        if link.readlink() == skills:
            return host
        link.unlink(missing_ok=True)
    elif link.exists():
        raise ValueError(f"{link} is not a symlink; move it away so the launcher can link the user skills")
    try:
        link.symlink_to(skills)
    except FileExistsError:  # a concurrent start created it first
        if not (link.is_symlink() and link.readlink() == skills):
            raise
    return host


def _scrubbed(key: str) -> bool:
    if key in USER_CONFIG_VARIABLES:
        return False
    return key in SCRUBBED_VARIABLES or key.startswith(SCRUBBED_PREFIX)


def command(
    argv: Sequence[str],
    *,
    agents: str,
    settings_file: Path,
    mcp_config: Path | None = None,
    add_dir: Path | None = None,
    chrome: bool = False,
) -> list[str]:
    """The ``claude`` command line; ``argv`` is appended. Refuses arguments that would replace the launcher's flags.

    ``mcp_config`` (the user's server list) and ``add_dir`` (the skill host) are passed only when given, ``--chrome``
    only with ``chrome``.
    """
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
        *(["--chrome"] if chrome else []),
        "--settings",
        str(settings_file),
        *(["--mcp-config", str(mcp_config)] if mcp_config is not None else []),
        *(["--add-dir", str(add_dir)] if add_dir is not None else []),
        *argv,
    ]


def main(argv: Sequence[str]) -> int:
    """Build agents, environment and command, then replace this process with ``claude``."""
    try:
        settings_file = REPO / "config" / "reasoner-settings.json"
        if not settings_file.is_file():
            raise ValueError(f"the settings file with the safety rules is missing: {settings_file}")
        data_dir = load_settings(os.environ).data_dir.absolute()
        mcp_config = config_dir(os.environ) / "mcp.json"
        servers = user_mcp_servers(mcp_config)
        host = skill_host(config_dir(os.environ) / "skillhost", claude_dir(os.environ) / "skills")
        profiles = {name: REPO / "agents" / f"{name}.md" for name in (MAIN_AGENT, "memory")}
        agents = agents_json(
            profiles,
            python=REPO / ".venv" / "bin" / "python",
            data_dir=data_dir,
            extra_tools=[f"mcp__{name}" for name in [CHROME_SERVER, *(servers or [])]],
            git_rules=user_git_rules(claude_dir(os.environ) / "CLAUDE.md"),
        )
        cmd = command(
            argv,
            agents=agents,
            settings_file=settings_file,
            mcp_config=mcp_config if servers is not None else None,
            add_dir=host,
            chrome=True,
        )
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


def _definition(path: Path, values: Mapping[str, str], memory: MemoryMode) -> dict[str, Any]:
    frontmatter, body = _read_profile(path)
    frontmatter.pop("name", None)  # the agent name is the JSON key
    values = {**values, "profile": path.stem}
    definition = {key: _resolve(value, values, shell=key == "hooks") for key, value in frontmatter.items()}
    for field in ("tools", "disallowedTools"):
        if field in definition:
            definition[field] = _tool_list(definition[field])
    if memory != "subagent":
        definition.pop("hooks", None)
        if "tools" in definition:  # an emptied list stays: no `tools` would mean all tools
            definition["tools"] = [tool for tool in definition["tools"] if not tool.startswith("mcp__")]
        kept = [tool for tool in definition.pop("disallowedTools", []) if not tool.startswith("mcp__")]
        if kept:
            definition["disallowedTools"] = kept
    definition["prompt"] = _prompt(body, memory)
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


def _prompt(body: str, memory: MemoryMode) -> str:
    """The prompt body; memory and notes sections are unwrapped for their mode and removed otherwise."""
    text = body
    for label, pattern, markers, keep in (
        ("memory", _MEMORY_SECTION, _MARKERS, memory == "subagent"),
        ("notes", _NOTES_SECTION, _NOTES_MARKERS, memory == "notes"),
    ):
        text = pattern.sub(r"\1" if keep else "", text)
        if any(marker in text for marker in markers):
            raise ValueError(f"unbalanced or misplaced {label} section markers")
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


def _check(agents: Mapping[str, Mapping[str, Any]], memory: MemoryMode) -> None:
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
    if memory == "subagent" and reasoner is not None and MEMORY_TOOLS_GLOB not in reasoner.get("disallowedTools", []):
        raise ValueError(f"agent {MAIN_AGENT!r} must disallow {MEMORY_TOOLS_GLOB}")


def _daemon_answers(socket_path: Path) -> bool:
    try:
        DaemonClient(socket_path, HEALTH_TIMEOUT_S).call("health", {})
    except (DaemonUnavailable, DaemonError):
        return False
    return True


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
