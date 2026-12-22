"""Generate the throw-away Claude Code configuration for one spike scenario.

Usage: make_config.py <scenario> <run_dir>

<run_dir> contains `work/` (cwd of the claude run), `cfg/` (files passed by CLI flag) and `logs/`.
Scenarios:
  project-agent  agent file in work/.claude/agents/ with frontmatter hooks + inline MCP server
  agents         --agents JSON (reasoner + memory subagent), --mcp-config server, --settings hooks
  agents-toolsearch  same, but the memory subagent's tools also list ToolSearch (no Stop block)
  switch-off     project .mcp.json + project settings hooks, plus a plain --agents file (arm A shape)
  plain          nothing (plain session)
Only writes below <run_dir>; never touches ~/.claude.
"""

import json
import sys
from pathlib import Path

FIXTURES = Path(__file__).resolve().parent
HOOK_EVENTS_ALL = [
    "SessionStart",
    "UserPromptSubmit",
    "PreToolUse",
    "PostToolUse",
    "Stop",
    "SubagentStart",
    "SubagentStop",
]
TOOL_EVENTS = {"PreToolUse", "PostToolUse"}


def hook_command(logs: Path, tag: str, block_stop: bool = False) -> str:
    command = f"python3 {FIXTURES / 'hook.py'} {logs / 'hooks.jsonl'} {tag}"
    if block_stop:
        command += f" --block-stop-once {logs / 'stop-blocked.marker'}"
    return command


def hooks(logs: Path, tag: str, events: list[str], block_stop: bool = False) -> dict[str, object]:
    config: dict[str, object] = {}
    for event in events:
        entry: dict[str, object] = {"hooks": [{"type": "command", "command": hook_command(logs, tag, block_stop)}]}
        if event in TOOL_EVENTS:
            entry["matcher"] = "*"
        config[event] = [entry]
    return config


def stub_server(logs: Path, name: str, env: dict[str, str] | None = None, always_load: bool | None = None) -> dict:
    server: dict[str, object] = {
        "type": "stdio",
        "command": "python3",
        "args": [str(FIXTURES / "stub_mcp.py"), str(logs / "mcp.jsonl"), name],
    }
    if env:
        server["env"] = env
    if always_load is not None:
        server["alwaysLoad"] = always_load
    return server


def write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n")


def project_agent(work: Path, logs: Path) -> None:
    frontmatter = {
        "hooks": hooks(logs, "fm-file", ["SessionStart", "UserPromptSubmit", "Stop"]),
        "mcpServers": [{"sqfile": stub_server(logs, "sqfile", {"SQ_ACTOR": "reasoner-file"})}],
    }
    text = (
        "---\n"
        "name: sq-reasoner\n"
        "description: Spike main agent defined as a project file\n"
        "model: haiku\n"
        f"hooks: {json.dumps(frontmatter['hooks'])}\n"
        f"mcpServers: {json.dumps(frontmatter['mcpServers'])}\n"
        "---\n"
        "You are a spike test agent. Reply with exactly OK and do not call any tool.\n"
    )
    path = work / ".claude" / "agents" / "sq-reasoner.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def agents(cfg: Path, logs: Path, tool_search: bool = False) -> None:
    reasoner = {
        "description": "Spike main agent",
        "model": "haiku",
        "prompt": (
            "You are a spike test agent. Do exactly this and nothing else:\n"
            '1. Call the Agent tool once with subagent_type "sq-memory", description "spike" and prompt '
            '"Run your procedure." Wait for its result.\n'
            "2. Reply with exactly the subagent's final text.\n"
            "Do not call any other tool."
        ),
        "disallowedTools": ["mcp__sqshared__*"],
        "mcpServers": [{"sqmain": stub_server(logs, "sqmain", {"SQ_ACTOR": "reasoner"})}],
        "hooks": hooks(
            logs,
            "fm-reasoner",
            ["SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "Stop", "SubagentStop"],
            block_stop=not tool_search,
        ),
    }
    memory = {
        "description": "Spike memory subagent. Use it when told to.",
        "model": "haiku",
        "prompt": (
            "You are a spike test agent. Do exactly this and nothing else:\n"
            "1. Call the tool mcp__sqmem__ping once.\n"
            "2. Call the tool mcp__sqshared__ping once.\n"
            "3. Reply with exactly: MEMORY-DONE followed by the two tool results, separated by spaces."
        ),
        "tools": (["ToolSearch"] if tool_search else []) + ["mcp__sqmem__ping", "mcp__sqshared__ping"],
        "mcpServers": [{"sqmem": stub_server(logs, "sqmem", {"SQ_ACTOR": "memory"}, always_load=True)}],
        "hooks": hooks(logs, "fm-memory", ["PreToolUse", "PostToolUse", "Stop"]),
    }
    write_json(cfg / "agents.json", {"sq-reasoner": reasoner, "sq-memory": memory})
    write_json(cfg / "mcp-shared.json", {"mcpServers": {"sqshared": stub_server(logs, "sqshared")}})
    write_json(cfg / "settings.json", {"hooks": hooks(logs, "settings", HOOK_EVENTS_ALL)})


def switch_off(work: Path, cfg: Path, logs: Path) -> None:
    write_json(work / ".mcp.json", {"mcpServers": {"sqproj": stub_server(logs, "sqproj")}})
    write_json(work / ".claude" / "settings.json", {"hooks": hooks(logs, "projsettings", HOOK_EVENTS_ALL)})
    plain = {"description": "Spike arm A agent", "model": "haiku", "prompt": "Reply with exactly OK."}
    write_json(cfg / "agents-plain.json", {"sq-plain": plain})


def main() -> int:
    scenario, run_dir = sys.argv[1], Path(sys.argv[2])
    work, cfg, logs = run_dir / "work", run_dir / "cfg", run_dir / "logs"
    for directory in (work, cfg, logs):
        directory.mkdir(parents=True, exist_ok=True)
    if scenario == "project-agent":
        project_agent(work, logs)
    elif scenario == "agents":
        agents(cfg, logs)
    elif scenario == "agents-toolsearch":
        agents(cfg, logs, tool_search=True)
    elif scenario == "switch-off":
        switch_off(work, cfg, logs)
    elif scenario != "plain":
        print(f"unknown scenario: {scenario}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
