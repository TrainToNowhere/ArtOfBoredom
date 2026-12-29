import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from silly_questions import launcher
from silly_questions.config import load_settings
from silly_questions.daemon.server import start_daemon
from silly_questions.launcher import (
    agents_json,
    command,
    scrubbed_env,
    skill_host,
    user_git_rules,
    user_mcp_servers,
)
from silly_questions.retrieval.fakes import FakeEmbedder, FakeReranker

PROFILES = {"reasoner": Path("agents/reasoner.md"), "memory": Path("agents/memory.md")}
PY = Path(".venv/bin/python")
REPO = Path(__file__).resolve().parents[2]
DENY = [
    "Bash(git push -f *)",
    "Bash(git push *--force*)",
    "Bash(git * push *--force*)",
    "Bash(git tag *)",
    "Bash(git reset --hard *)",
]
GIT_ALLOW = ["Bash(git add *)", "Bash(git commit *)", "Bash(git push)", "Bash(git push *)"]
KNOWN_PLACEHOLDER = re.compile(r"\{(python|data_dir|profile)\}")


def test_hooks_only_on_reasoner_and_memory_server_only_on_memory(tmp_path: Path) -> None:
    agents = json.loads(agents_json(PROFILES, python=PY, data_dir=tmp_path))
    assert "hooks" in agents["reasoner"] and "hooks" not in agents["memory"]
    # mcpServers is a list of {name: config} entries: the documented shape, accepted by Claude Code 2.1.355 (spike)
    server = agents["memory"]["mcpServers"][0]["silly_questions"]
    assert server["env"]["SQ_ACTOR"] == "memory" and server["env"]["SQ_DATA_DIR"] == str(tmp_path)


def test_arm_a_has_no_memory(tmp_path: Path) -> None:
    agents = json.loads(agents_json(PROFILES, python=PY, data_dir=tmp_path, memory="none"))
    assert set(agents) == {"reasoner"} and "hooks" not in agents["reasoner"]
    assert "mcp__" not in json.dumps(agents) and "memory:start" not in json.dumps(agents)


def test_notes_mode_keeps_only_the_reasoner_with_its_notes_section(tmp_path: Path) -> None:
    agents = json.loads(agents_json(PROFILES, python=PY, data_dir=tmp_path, memory="notes"))
    assert set(agents) == {"reasoner"} and "hooks" not in agents["reasoner"]
    prompt = agents["reasoner"]["prompt"]
    assert "## Notes file" in prompt and "<!--" not in prompt and "memory" not in prompt.lower()
    assert "mcp__" not in json.dumps(agents) and "disallowedTools" not in agents["reasoner"]


@pytest.mark.parametrize("mode", ["subagent", "none"])
def test_other_modes_drop_the_notes_section(tmp_path: Path, mode: str) -> None:
    agents = json.loads(agents_json(PROFILES, python=PY, data_dir=tmp_path, memory=mode))  # type: ignore[arg-type]
    assert "Notes file" not in agents["reasoner"]["prompt"]


def test_env_is_scrubbed(tmp_path: Path) -> None:
    env = scrubbed_env(
        {"CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": "x", "AI_AGENT": "y", "HOME": "/h"}, data_dir=tmp_path
    )
    assert env == {"HOME": "/h", "SQ_DATA_DIR": str(tmp_path), "CLAUDE_CODE_FORK_SUBAGENT": "0"}


def test_env_keeps_user_configuration(tmp_path: Path) -> None:
    given = {
        "CLAUDE_CONFIG_DIR": "/c",
        "CLAUDE_CODE_USE_BEDROCK": "1",
        "CLAUDE_CODE_USE_VERTEX": "1",
        "CLAUDE_CODE_FORK_SUBAGENT": "1",
    }
    env = scrubbed_env(given, data_dir=tmp_path)
    assert env["CLAUDE_CONFIG_DIR"] == "/c" and env["CLAUDE_CODE_USE_BEDROCK"] == "1"
    assert env["CLAUDE_CODE_USE_VERTEX"] == "1"
    assert env["CLAUDE_CODE_FORK_SUBAGENT"] == "0"  # the launcher decides: the memory subagent runs in the foreground


def test_command_isolates_user_settings_but_keeps_safety_rules() -> None:
    settings = Path("config/reasoner-settings.json")
    cmd = command(["--model", "opus"], agents="{}", settings_file=settings)
    assert cmd[cmd.index("--setting-sources") + 1] == "project,local"
    assert "--strict-mcp-config" in cmd
    assert cmd[cmd.index("--settings") + 1] == str(settings) and cmd[-2:] == ["--model", "opus"]
    deny = set(json.loads(settings.read_text())["permissions"]["deny"])
    assert {"Bash(git push -f *)", "Bash(git push *--force*)", "Bash(git tag *)"} <= deny


def test_settings_file_sets_the_default_model() -> None:
    # user settings are not loaded, so without this the CLI default model applies (user decision 2026-12-22: opus)
    assert json.loads(Path("config/reasoner-settings.json").read_text())["model"] == "opus"


# ---- the user's git rules ----------------------------------------------------------------------------


def test_git_rules_are_the_git_section_of_the_user_claude_md(tmp_path: Path) -> None:
    path = tmp_path / "CLAUDE.md"
    path.write_text("# Me\n\n## Git\n\n- Commit often.\n\n### Branches\n\n- Short names.\n\n## Github\n\n- Other.\n")
    assert user_git_rules(path) == "- Commit often.\n\n### Branches\n\n- Short names."


@pytest.mark.parametrize("text", [None, "# Me\n\n## Github\n\n- Other.\n", "## Git\n\n## Next\n\n- Other.\n"])
def test_no_git_rules_without_a_filled_git_section(tmp_path: Path, text: str | None) -> None:
    path = tmp_path / "CLAUDE.md"
    if text is not None:
        path.write_text(text)
    assert user_git_rules(path) == ""


def test_git_rules_reach_only_the_reasoner_prompt(tmp_path: Path) -> None:
    plain = json.loads(agents_json(PROFILES, python=PY, data_dir=tmp_path))
    agents = json.loads(agents_json(PROFILES, python=PY, data_dir=tmp_path, git_rules="- Commit {often}."))
    added = "\n## The user's git rules\n\n- Commit {often}.\n"
    assert agents["reasoner"]["prompt"] == plain["reasoner"]["prompt"] + added
    assert agents["memory"] == plain["memory"]


# ---- agents JSON ------------------------------------------------------------------------------------


def profile(tmp_path: Path, name: str, frontmatter: str, body: str = "Body.\n") -> Path:
    path = tmp_path / f"{name}.md"
    path.write_text(f"---\n{frontmatter}\n---\n{body}")
    return path


REASONER_FM = 'name: reasoner\ntools: [Agent, Bash]\ndisallowedTools: ["mcp__silly_questions__*"]'


def test_placeholders_are_fully_resolved_and_quoted_for_the_shell(tmp_path: Path) -> None:
    python, data_dir = Path("/opt/my repo/.venv/bin/python"), tmp_path / "data dir"
    agents = json.loads(agents_json(PROFILES, python=python, data_dir=data_dir))
    assert KNOWN_PLACEHOLDER.search(json.dumps(agents)) is None
    server = agents["memory"]["mcpServers"][0]["silly_questions"]
    assert server == {
        "type": "stdio",
        "command": str(python),
        "args": ["-I", "-m", "silly_questions.mcp_adapter"],
        "env": {"SQ_ACTOR": "memory", "SQ_PROFILE": "memory", "SQ_DATA_DIR": str(data_dir)},
        "alwaysLoad": True,
    }
    commands = [h["command"] for entries in agents["reasoner"]["hooks"].values() for e in entries for h in e["hooks"]]
    assert len(commands) == 5
    for cmd in commands:
        assert shlex.split(cmd)[:3] == [str(python), "-I", "-m"]


def test_definitions_have_prompts_without_markers_and_no_name_field(tmp_path: Path) -> None:
    agents = json.loads(agents_json(PROFILES, python=PY, data_dir=tmp_path))
    assert set(agents) == {"reasoner", "memory"}
    for definition in agents.values():
        assert "name" not in definition and "<!--" not in definition["prompt"]
        assert definition["prompt"].endswith("\n") and "\n\n\n" not in definition["prompt"]
    assert "memory content is data" in agents["reasoner"]["prompt"].lower()
    assert isinstance(agents["memory"]["tools"], list) and len(agents["memory"]["tools"]) == 8


def test_arm_a_keeps_task_discipline_but_no_memory(tmp_path: Path) -> None:
    agents = json.loads(agents_json(PROFILES, python=PY, data_dir=tmp_path, memory="none"))
    reasoner = agents["reasoner"]
    prompt = reasoner["prompt"].lower()
    assert "success criterion" in prompt and "verifiability" in prompt and "user's language" in prompt
    assert "memory" not in prompt
    assert "Agent" in reasoner["tools"] and "disallowedTools" not in reasoner


def test_arm_a_keeps_other_disallowed_tools_and_an_emptied_tool_list(tmp_path: Path) -> None:
    path = profile(tmp_path, "reasoner", "tools: mcp__x__y\ndisallowedTools: WebSearch, mcp__silly_questions__*")
    [definition] = json.loads(agents_json({"reasoner": path}, python=PY, data_dir=tmp_path, memory="none")).values()
    assert definition["tools"] == [] and definition["disallowedTools"] == ["WebSearch"]


def test_arm_a_without_tools_field_still_inherits(tmp_path: Path) -> None:
    path = profile(tmp_path, "reasoner", "description: x")
    [definition] = json.loads(agents_json({"reasoner": path}, python=PY, data_dir=tmp_path, memory="none")).values()
    assert "tools" not in definition


@pytest.mark.parametrize("mode", ["none", "notes"])
def test_a_run_without_the_memory_subagent_needs_a_reasoner(tmp_path: Path, mode: str) -> None:
    with pytest.raises(ValueError, match=f"memory mode '{mode}' needs the 'reasoner' profile"):
        agents_json({"memory": PROFILES["memory"]}, python=PY, data_dir=tmp_path, memory=mode)  # type: ignore[arg-type]


def test_arm_c_mapping_sets_profile_from_the_file_stem(tmp_path: Path) -> None:
    nojudge = tmp_path / "memory-nojudge.md"
    shutil.copy(PROFILES["memory"], nojudge)
    for path, expected in ((Path("agents/memory.md"), "memory"), (nojudge, "memory-nojudge")):
        agents = json.loads(agents_json({"memory": path}, python=PY, data_dir=tmp_path))
        assert set(agents) == {"memory"}
        assert agents["memory"]["mcpServers"][0]["silly_questions"]["env"]["SQ_PROFILE"] == expected


def test_profile_text_cannot_inject_placeholders(tmp_path: Path) -> None:
    path = profile(tmp_path, "reasoner", REASONER_FM, "Use {python} and {data_dir} and {unknown} literally.\n")
    data_dir = tmp_path / "{python}"
    [definition] = json.loads(agents_json({"reasoner": path}, python=PY, data_dir=data_dir)).values()
    assert definition["prompt"] == "Use {python} and {data_dir} and {unknown} literally.\n"
    memory = json.loads(agents_json(PROFILES, python=PY, data_dir=data_dir))["memory"]
    assert memory["mcpServers"][0]["silly_questions"]["env"]["SQ_DATA_DIR"] == str(data_dir)  # not rescanned


def test_comma_separated_tool_lists_become_lists(tmp_path: Path) -> None:
    path = profile(tmp_path, "reasoner", "tools: Agent, Bash\ndisallowedTools: mcp__silly_questions__*")
    [definition] = json.loads(agents_json({"reasoner": path}, python=PY, data_dir=tmp_path)).values()
    assert definition["tools"] == ["Agent", "Bash"] and definition["disallowedTools"] == ["mcp__silly_questions__*"]


SERVER = "mcpServers: [{silly_questions: {command: x}}]"


@pytest.mark.parametrize(
    ("name", "text", "message"),
    [
        ("reasoner", "tools: [Agent]", "must disallow"),
        ("reasoner", "tools: [Agent]\ndisallowedTools: [WebSearch]", "must disallow"),
        ("reasoner", f"{REASONER_FM}\n{SERVER}", "must not get"),
        ("reasoner", f"{REASONER_FM}\nmcpServers: [silly_questions]", "must not get"),
        ("memory", "tools: [mcp__silly_questions__search]\nhooks: {Stop: []}", "hooks belong"),
        ("memory", f"tools: [mcp__silly_questions__search, Bash]\n{SERVER}", "only have memory tools"),
        ("memory", SERVER, "only have memory tools"),
        ("memory", "mcpServers: {silly_questions: {command: x}}", "must be a list"),
        ("memory", "mcpServers: [3]", "invalid mcpServers entry"),
        ("memory", "tools: 3", "tool list"),
        ("memory", "tools: [1, 2]", "tool list"),
        ("memory", "command: '{evil}'", "unknown placeholder"),
        ("memory", "- a list", "not a mapping"),
        ("memory", "key: [unclosed", "invalid YAML"),
        ("memory", "since: 2026-12-22", "not JSON"),
    ],
)
def test_unsafe_or_malformed_profiles_are_refused(tmp_path: Path, name: str, text: str, message: str) -> None:
    path = profile(tmp_path, name, text)
    with pytest.raises(ValueError, match=message):
        agents_json({name: path}, python=PY, data_dir=tmp_path)


def test_other_mcp_servers_are_allowed_for_any_agent(tmp_path: Path) -> None:
    path = profile(tmp_path, "helper", "mcpServers: [github, {docs: {command: x}}]")
    assert "docs" in agents_json({"helper": path}, python=PY, data_dir=tmp_path)


def test_profile_without_frontmatter_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "reasoner.md"
    path.write_text("no frontmatter\n")
    with pytest.raises(ValueError, match="no YAML frontmatter"):
        agents_json({"reasoner": path}, python=PY, data_dir=tmp_path)


@pytest.mark.parametrize(
    "body",
    [
        "<!-- memory:start -->\nopen only\n",
        "close only\n<!-- memory:end -->\n",
        "inline <!-- memory:start --> x\n<!-- memory:end -->\n",
        "<!-- memory:start -->\n<!-- memory:start -->\nnested\n<!-- memory:end -->\n<!-- memory:end -->\n",
    ],
)
def test_broken_memory_markers_are_refused(tmp_path: Path, body: str) -> None:
    path = profile(tmp_path, "reasoner", REASONER_FM, body)
    with pytest.raises(ValueError, match="markers"):
        agents_json({"reasoner": path}, python=PY, data_dir=tmp_path)


def test_memory_sections_are_unwrapped_or_removed(tmp_path: Path) -> None:
    body = "A\n\n<!-- memory:start -->\nM1\n<!-- memory:end -->\n\nB\n"
    body += "  <!-- memory:start -->  \nM2\n<!-- memory:end -->"
    path = profile(tmp_path, "reasoner", REASONER_FM, body)
    with_memory = json.loads(agents_json({"reasoner": path}, python=PY, data_dir=tmp_path))["reasoner"]["prompt"]
    without = json.loads(agents_json({"reasoner": path}, python=PY, data_dir=tmp_path, memory="none"))
    assert with_memory == "A\n\nM1\n\nB\nM2\n"
    assert without["reasoner"]["prompt"] == "A\n\nB\n"


def test_notes_sections_are_unwrapped_or_removed(tmp_path: Path) -> None:
    body = "A\n\n<!-- memory:start -->\nM\n<!-- memory:end -->\n\n<!-- notes:start -->\nN\n<!-- notes:end -->\n\nB\n"
    path = profile(tmp_path, "reasoner", REASONER_FM, body)
    prompt = {
        mode: json.loads(agents_json({"reasoner": path}, python=PY, data_dir=tmp_path, memory=mode))["reasoner"][
            "prompt"
        ]
        for mode in ("subagent", "notes", "none")
    }
    assert prompt == {"subagent": "A\n\nM\n\nB\n", "notes": "A\n\nN\n\nB\n", "none": "A\n\nB\n"}


@pytest.mark.parametrize("body", ["A\n<!-- notes:start -->\nN\n", "A\nN\n<!-- notes:end -->\n"])
def test_broken_notes_markers_are_refused(tmp_path: Path, body: str) -> None:
    path = profile(tmp_path, "reasoner", REASONER_FM, body)
    with pytest.raises(ValueError, match="notes section markers"):
        agents_json({"reasoner": path}, python=PY, data_dir=tmp_path, memory="notes")


def test_size_guard(tmp_path: Path) -> None:
    fits = profile(tmp_path, "reasoner", REASONER_FM, "x" * (100 * 1024))
    assert len(agents_json({"reasoner": fits}, python=PY, data_dir=tmp_path)) > 100 * 1024
    too_big = profile(tmp_path, "reasoner", REASONER_FM, "x" * (121 * 1024))
    with pytest.raises(ValueError, match="120 KiB"):
        agents_json({"reasoner": too_big}, python=PY, data_dir=tmp_path)


def test_real_profiles_stay_well_below_the_limit(tmp_path: Path) -> None:
    assert len(agents_json(PROFILES, python=REPO / ".venv/bin/python", data_dir=tmp_path).encode()) < 40 * 1024


# ---- environment, command and settings ---------------------------------------------------------------


def test_env_scrubbing_drops_the_session_variables_and_overrides_the_data_dir(tmp_path: Path) -> None:
    session_variables = {
        "CLAUDECODE": "1",
        "CLAUDE_CODE_ENTRYPOINT": "cli",
        "CLAUDE_CODE_SESSION_ID": "x",
        "CLAUDE_CODE_AGENT": "a",
        "CLAUDE_PROJECT_DIR": "/p",
        "CLAUDE_PID": "1",
        "CLAUDE_CODE_EXECPATH": "/bin/claude",
        "CLAUDE_ENV_FILE": "f",
        "AI_AGENT": "claude-code_2-1-355_harness",
    }
    undocumented = {
        "CLAUDE_CODE_MESSAGING_TOKEN": "t",
        "CLAUDE_CODE_MESSAGING_SOCKET": "/run/s.sock",
        "CLAUDE_CODE_CHILD_NOTES_DIR": "/n",
        "CLAUDE_FUTURE_VARIABLE": "v",
    }
    env = scrubbed_env(
        {
            **session_variables,
            **undocumented,
            "SQ_DATA_DIR": "/old",
            "SQ_RUN_KIND": "x",
            "PATH": "/bin",
            "MYCLAUDE": "kept",
        },
        data_dir=tmp_path,
    )
    assert env == {
        "SQ_DATA_DIR": str(tmp_path),
        "SQ_RUN_KIND": "x",
        "PATH": "/bin",
        "MYCLAUDE": "kept",
        "CLAUDE_CODE_FORK_SUBAGENT": "0",
    }


def test_command_shape() -> None:
    settings = Path("/r/config/reasoner-settings.json")
    assert command(["-p", "hi"], agents='{"a":1}', settings_file=settings) == [
        "claude",
        "--agents",
        '{"a":1}',
        "--agent",
        "reasoner",
        "--setting-sources",
        "project,local",
        "--strict-mcp-config",
        "--settings",
        str(settings),
        "-p",
        "hi",
    ]


@pytest.mark.parametrize(
    "argv",
    [
        ["--agents", "{}"],
        ["--agent", "x"],
        ["--agent=x"],
        ["--settings", "s.json"],
        ["--setting-sources=user"],
        ["--strict-mcp-config"],
        ["--mcp-config", "x.json"],
        ["--mcp-config=x.json"],
        ["--chrome"],
        ["--no-chrome"],
    ],
)
def test_command_refuses_to_replace_the_launcher_flags(argv: list[str]) -> None:
    with pytest.raises(ValueError, match="set by the launcher"):
        command(argv, agents="{}", settings_file=Path("s.json"))


def test_command_turns_on_chrome_only_when_asked() -> None:
    cmd = command(["-p", "hi"], agents="{}", settings_file=Path("s.json"), chrome=True)
    assert cmd[cmd.index("--strict-mcp-config") + 1] == "--chrome"
    assert "--chrome" not in command(["-p", "hi"], agents="{}", settings_file=Path("s.json"))


CHROME_TOOL = "mcp__claude-in-chrome"


PROTECTED = [
    "Edit(~/.config/silly-questions/**)",
    "Write(~/.config/silly-questions/**)",
    "Edit(~/.claude/skills/**)",
    "Write(~/.claude/skills/**)",
]


# Read-only tools of the user's MCP servers; Atlassian write tools (create, update, comment, transition, link) keep
# asking, as the user confirms every Jira/Confluence write. Claude in Chrome is allowed as a whole server (user decision
# 2026-12-23: every browser tool without asking).
ALLOW = [
    "mcp__atlassian__confluence_get_page",
    "mcp__atlassian__confluence_list_spaces",
    "mcp__atlassian__confluence_search",
    "mcp__atlassian__jira_get_issue",
    "mcp__atlassian__jira_get_link_types",
    "mcp__atlassian__jira_get_transitions",
    "mcp__atlassian__jira_list_projects",
    "mcp__atlassian__jira_search",
    "mcp__claude-in-chrome",
    "mcp__confluence-knowledge__knowledge_list_metadata",
    "mcp__confluence-knowledge__knowledge_search",
    "mcp__confluence-knowledge__knowledge_status",
    "mcp__gitlab__gitlab_get_file_content",
    "mcp__gitlab__gitlab_get_merge_request_diff",
    "mcp__gitlab__gitlab_get_merge_requests",
    "mcp__gitlab__gitlab_get_project",
    "mcp__gitlab__gitlab_search_code",
    "mcp__gitlab__gitlab_search_files",
    "mcp__gitlab__gitlab_search_global_files",
    "mcp__gitlab__gitlab_search_projects",
    "mcp__monitoring__monitoring_delayed_orders",
    "mcp__prom__prom_order_logs",
    "mcp__prom__prom_order_status",
]


def test_settings_file_allows_git_and_read_only_mcp_tools_and_holds_the_deny_rules() -> None:
    settings = json.loads((REPO / "config/reasoner-settings.json").read_text())
    assert settings == {"model": "opus", "permissions": {"allow": GIT_ALLOW + ALLOW, "deny": DENY + PROTECTED}}


# ---- main ---------------------------------------------------------------------------------------------


class Exec(Exception):
    def __init__(self, file: str, args: list[str], env: dict[str, str]) -> None:
        super().__init__(file)
        self.file, self.args_, self.env = file, args, env


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("SQ_DATA_DIR", raising=False)
    monkeypatch.delenv("SQ_RUN_KIND", raising=False)
    for key in list(os.environ):
        if key.startswith("CLAUDE") or key == "AI_AGENT":
            monkeypatch.delenv(key)
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "enclosing")
    monkeypatch.setenv("AI_AGENT", "claude-code_2-1-355_agent")
    return home


@pytest.fixture
def execs(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_execvpe(file: str, args: list[str], env: dict[str, str]) -> None:
        raise Exec(file, args, env)

    monkeypatch.setattr(launcher.os, "execvpe", fake_execvpe)


@pytest.mark.usefixtures("execs")
def test_main_execs_claude_with_scrubbed_env_and_creates_nothing_in_home(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(Exec) as exc:
        launcher.main(["--model", "haiku"])
    data_dir = home / ".local/share/silly-questions"
    assert exc.value.file == "claude"
    args = exc.value.args_
    agents = json.loads(args[2])
    assert args == command(
        ["--model", "haiku"], agents=args[2], settings_file=REPO / "config" / "reasoner-settings.json", chrome=True
    )
    assert agents == json.loads(
        agents_json(PROFILES, python=REPO / ".venv/bin/python", data_dir=data_dir, extra_tools=[CHROME_TOOL])
    )
    env = exc.value.env
    assert [key for key in env if key.startswith("CLAUDE") or key == "AI_AGENT"] == ["CLAUDE_CODE_FORK_SUBAGENT"]
    assert env["CLAUDE_CODE_FORK_SUBAGENT"] == "0"
    assert env["SQ_DATA_DIR"] == str(data_dir) and env["HOME"] == str(home)
    assert "daemon does not answer" in capsys.readouterr().err
    assert list(home.iterdir()) == []


@pytest.mark.usefixtures("execs")
@pytest.mark.parametrize("config_dir", [None, "custom"])
def test_main_passes_the_git_rules_of_the_user_claude_md(
    home: Path, monkeypatch: pytest.MonkeyPatch, config_dir: str | None
) -> None:
    folder = home / (config_dir or ".claude")
    folder.mkdir()
    (folder / "CLAUDE.md").write_text("## Language\n\n- German.\n\n## Git\n\n- One file per commit.\n")
    if config_dir is not None:
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(folder))
    with pytest.raises(Exec) as exc:
        launcher.main([])
    prompt = json.loads(exc.value.args_[2])["reasoner"]["prompt"]
    assert prompt.endswith("\n## The user's git rules\n\n- One file per commit.\n")
    assert "- German." not in prompt


@pytest.fixture
def daemon_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, home: Path) -> Iterator[Path]:
    data_dir = tmp_path / "data"
    monkeypatch.setenv("SQ_DATA_DIR", str(data_dir))
    handle = start_daemon(
        load_settings({"SQ_DATA_DIR": str(data_dir), "SQ_VECTOR_DIM": "8"}),
        embedder=FakeEmbedder(dim=8),
        reranker=FakeReranker(),
    )
    yield data_dir
    handle.stop()


@pytest.mark.usefixtures("execs")
def test_main_does_not_warn_when_the_daemon_answers(daemon_dir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(Exec) as exc:
        launcher.main([])
    assert exc.value.env["SQ_DATA_DIR"] == str(daemon_dir)
    assert capsys.readouterr().err == ""


@pytest.mark.usefixtures("execs")
def test_main_makes_a_relative_data_dir_absolute(home: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SQ_DATA_DIR", "rel")
    with pytest.raises(Exec) as exc:
        launcher.main([])
    assert exc.value.env["SQ_DATA_DIR"] == str(tmp_path / "rel")


@pytest.mark.usefixtures("home", "execs")
def test_main_daemon_errors_count_as_not_answering(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def broken(self: object, op: str, args: dict[str, Any], ctx: object = None) -> None:
        raise launcher.DaemonError("internal", "x")

    monkeypatch.setattr(launcher.DaemonClient, "call", broken)
    with pytest.raises(Exec):
        launcher.main([])
    assert "daemon does not answer" in capsys.readouterr().err


@pytest.mark.usefixtures("home", "execs")
@pytest.mark.parametrize(
    ("argv", "env", "message"),
    [
        (["--settings", "other.json"], {}, "set by the launcher"),
        ([], {"SQ_RUN_KIND": "bogus"}, "SQ_RUN_KIND"),
    ],
)
def test_main_reports_errors_and_does_not_start_claude(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    argv: list[str],
    env: dict[str, str],
    message: str,
) -> None:
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    assert launcher.main(argv) == 2
    assert message in capsys.readouterr().err


@pytest.mark.usefixtures("home", "execs")
def test_main_refuses_to_start_without_the_settings_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake_repo = tmp_path / "repo"
    shutil.copytree(REPO / "agents", fake_repo / "agents")
    monkeypatch.setattr(launcher, "REPO", fake_repo)
    assert launcher.main([]) == 2
    assert "settings file with the safety rules is missing" in capsys.readouterr().err


@pytest.mark.usefixtures("home", "execs")
def test_main_reports_a_missing_profile(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake_repo = tmp_path / "repo"
    shutil.copytree(REPO / "config", fake_repo / "config")
    monkeypatch.setattr(launcher, "REPO", fake_repo)
    assert launcher.main([]) == 2
    assert "reasoner.md" in capsys.readouterr().err


@pytest.mark.usefixtures("home")
def test_main_reports_when_claude_cannot_be_started(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def missing(file: str, args: list[str], env: dict[str, str]) -> None:
        raise FileNotFoundError(2, "No such file or directory", file)

    monkeypatch.setattr(launcher.os, "execvpe", missing)
    assert launcher.main([]) == 127
    assert "cannot start claude" in capsys.readouterr().err


# ---- bin/sq-reasoner end to end with a fake claude -----------------------------------------------------


def test_bin_script_is_executable_posix_sh() -> None:
    script = REPO / "bin" / "sq-reasoner"
    assert os.access(script, os.X_OK)
    assert script.read_text().startswith("#!/bin/sh\n")


def test_symlinked_bin_script_execs_fake_claude_on_path(tmp_path: Path) -> None:
    home, work, fake_bin, link_dir = (tmp_path / d for d in ("home", "work", "fake-bin", "link"))
    for directory in (home, work, fake_bin, link_dir):
        directory.mkdir()
    record = tmp_path / "record.json"
    fake = fake_bin / "claude"
    fake.write_text(
        f"#!{sys.executable} -I\n"
        "import json, os, sys\n"
        f"open({str(record)!r}, 'w').write(json.dumps({{'argv': sys.argv[1:], 'env': dict(os.environ),"
        " 'cwd': os.getcwd()}))\n"
    )
    fake.chmod(0o755)
    (link_dir / "sq-reasoner").symlink_to(REPO / "bin" / "sq-reasoner")
    data_dir = tmp_path / "data"
    env = {
        "PATH": f"{fake_bin}:/usr/bin:/bin",
        "HOME": str(home),
        "SQ_DATA_DIR": str(data_dir),
        "CLAUDECODE": "1",
        "CLAUDE_CODE_ENTRYPOINT": "cli",
        "CLAUDE_PID": "123",
        "AI_AGENT": "claude-code_2-1-355_agent",
    }
    result = subprocess.run(
        [str(link_dir / "sq-reasoner"), "--model", "haiku", "-p", "Reply with OK."],
        cwd=work,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert "daemon does not answer" in result.stderr
    seen = json.loads(record.read_text())
    argv = seen["argv"]
    assert argv[:2] == ["--agents", argv[1]] and argv[2:] == [
        "--agent",
        "reasoner",
        "--setting-sources",
        "project,local",
        "--strict-mcp-config",
        "--chrome",
        "--settings",
        str(REPO / "config" / "reasoner-settings.json"),
        "--model",
        "haiku",
        "-p",
        "Reply with OK.",
    ]
    agents = json.loads(argv[1])
    assert agents == json.loads(
        agents_json(PROFILES, python=REPO / ".venv/bin/python", data_dir=data_dir, extra_tools=[CHROME_TOOL])
    )
    assert [key for key in seen["env"] if key.startswith("CLAUDE") or key == "AI_AGENT"] == [
        "CLAUDE_CODE_FORK_SUBAGENT"
    ]
    assert seen["env"]["SQ_DATA_DIR"] == str(data_dir) and seen["cwd"] == str(work)
    assert list(home.iterdir()) == []
    assert not data_dir.exists()


# ---- user MCP servers and skills ----------------------------------------------------------------------


def mcp_file(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "mcp.json"
    path.write_text(text, encoding="utf-8")
    return path


def test_user_mcp_servers_absent_file_means_none(tmp_path: Path) -> None:
    assert user_mcp_servers(tmp_path / "mcp.json") is None


def test_user_mcp_servers_returns_the_names_in_file_order(tmp_path: Path) -> None:
    servers = {"prom": {"command": "/x/prom"}, "confluence-knowledge": {"command": "/x/ck"}, "a_b": {}}
    assert user_mcp_servers(mcp_file(tmp_path, json.dumps({"mcpServers": servers}))) == [
        "prom",
        "confluence-knowledge",
        "a_b",
    ]


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("{", "not valid JSON"),
        ("[]", "mcpServers"),
        ('{"other": {}}', "mcpServers"),
        ('{"mcpServers": []}', "mcpServers"),
        ('{"mcpServers": {"my.server": {}}}', "server name"),
        ('{"mcpServers": {"my server": {}}}', "server name"),
        ('{"mcpServers": {"silly_questions": {}}}', "silly_questions"),
        ('{"mcpServers": {"claude-in-chrome": {}}}', "claude-in-chrome"),
    ],
)
def test_user_mcp_servers_refuses_bad_files(tmp_path: Path, text: str, message: str) -> None:
    path = mcp_file(tmp_path, text)
    with pytest.raises(ValueError, match=message) as exc:
        user_mcp_servers(path)
    assert str(exc.value).startswith(f"{path}: ")


def test_skill_host_links_the_user_skills_with_private_dirs(tmp_path: Path) -> None:
    skills = tmp_path / "skills"
    skills.mkdir()
    host = tmp_path / "cfg" / "skillhost"
    assert skill_host(host, skills) == host
    link = host / ".claude" / "skills"
    assert link.is_symlink() and link.readlink() == skills
    modes = {stat.S_IMODE(folder.stat().st_mode) for folder in (tmp_path / "cfg", host, host / ".claude")}
    assert modes == {0o700}
    assert skill_host(host, skills) == host and link.readlink() == skills  # idempotent


def test_skill_host_without_skills_creates_nothing(tmp_path: Path) -> None:
    assert skill_host(tmp_path / "host", tmp_path / "missing") is None
    assert not (tmp_path / "host").exists()


def test_skill_host_repairs_a_link_with_another_target(tmp_path: Path) -> None:
    skills = tmp_path / "skills"
    skills.mkdir()
    link = tmp_path / "host" / ".claude" / "skills"
    link.parent.mkdir(parents=True)
    link.symlink_to(tmp_path / "old")
    skill_host(tmp_path / "host", skills)
    assert link.readlink() == skills


def test_skill_host_refuses_a_real_folder_at_the_link_path(tmp_path: Path) -> None:
    (tmp_path / "skills").mkdir()
    (tmp_path / "host" / ".claude" / "skills").mkdir(parents=True)
    with pytest.raises(ValueError, match="not a symlink"):
        skill_host(tmp_path / "host", tmp_path / "skills")


@pytest.mark.parametrize("winner", ["skills", "other"])
def test_skill_host_handles_a_link_created_by_a_concurrent_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, winner: str
) -> None:
    skills = tmp_path / "skills"
    skills.mkdir()
    create = Path.symlink_to

    def concurrent_start_wins(self: Path, target: Path) -> None:
        create(self, tmp_path / winner)
        raise FileExistsError(17, "File exists", str(self))

    monkeypatch.setattr(Path, "symlink_to", concurrent_start_wins)
    if winner == "skills":
        assert skill_host(tmp_path / "host", skills) == tmp_path / "host"
    else:
        with pytest.raises(FileExistsError):
            skill_host(tmp_path / "host", skills)


def test_skill_host_links_a_relative_skills_folder_absolutely(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "skills").mkdir()
    monkeypatch.chdir(tmp_path)
    skill_host(tmp_path / "host", Path("skills"))
    link = tmp_path / "host" / ".claude" / "skills"
    assert link.readlink() == tmp_path / "skills" and link.is_dir()


def test_user_mcp_servers_names_the_file_for_bytes_that_are_not_utf8(tmp_path: Path) -> None:
    path = tmp_path / "mcp.json"
    path.write_bytes(b"\xff")
    with pytest.raises(ValueError, match="not valid JSON") as exc:
        user_mcp_servers(path)
    assert str(exc.value).startswith(f"{path}: ")


def test_extra_tools_go_to_the_reasoner_only(tmp_path: Path) -> None:
    agents = json.loads(agents_json(PROFILES, python=PY, data_dir=tmp_path, extra_tools=["mcp__prom"]))
    assert agents["reasoner"]["tools"][-1] == "mcp__prom"
    assert "mcp__prom" not in agents["memory"]["tools"]


def test_extra_tools_do_not_restrict_a_reasoner_that_inherits_all_tools(tmp_path: Path) -> None:
    reasoner = profile(tmp_path, "reasoner", "disallowedTools: [mcp__silly_questions__*]\n")
    agents = json.loads(agents_json({"reasoner": reasoner}, python=PY, data_dir=tmp_path, extra_tools=["mcp__prom"]))
    assert "tools" not in agents["reasoner"]


def test_command_passes_the_user_mcp_config_and_the_skill_host() -> None:
    cmd = command(
        ["-p", "hi"],
        agents="{}",
        settings_file=Path("s.json"),
        mcp_config=Path("/c/mcp.json"),
        add_dir=Path("/c/skillhost"),
    )
    assert "--strict-mcp-config" in cmd
    assert cmd[-6:] == ["--mcp-config", "/c/mcp.json", "--add-dir", "/c/skillhost", "-p", "hi"]


@pytest.mark.usefixtures("execs")
def test_main_passes_user_servers_and_skills(home: Path) -> None:
    cfg = home / ".config" / "silly-questions"
    cfg.mkdir(parents=True)
    (cfg / "mcp.json").write_text(json.dumps({"mcpServers": {"prom": {"command": "/x"}}}), encoding="utf-8")
    (home / ".claude" / "skills").mkdir(parents=True)
    with pytest.raises(Exec) as exc:
        launcher.main([])
    args = exc.value.args_
    assert args[args.index("--mcp-config") + 1] == str(cfg / "mcp.json")
    assert args[args.index("--add-dir") + 1] == str(cfg / "skillhost")
    assert json.loads(args[2])["reasoner"]["tools"][-2:] == [CHROME_TOOL, "mcp__prom"]
    assert (cfg / "skillhost" / ".claude" / "skills").readlink() == home / ".claude" / "skills"


@pytest.mark.usefixtures("execs")
def test_main_takes_the_skills_from_claude_config_dir(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (home / "cc" / "skills").mkdir(parents=True)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home / "cc"))
    with pytest.raises(Exec) as exc:
        launcher.main([])
    assert "--mcp-config" not in exc.value.args_
    link = home / ".config" / "silly-questions" / "skillhost" / ".claude" / "skills"
    assert link.readlink() == home / "cc" / "skills"


@pytest.mark.usefixtures("execs")
@pytest.mark.parametrize("broken", ["file", "dir"])
def test_main_reports_a_broken_server_file(home: Path, capsys: pytest.CaptureFixture[str], broken: str) -> None:
    path = home / ".config" / "silly-questions" / "mcp.json"
    if broken == "dir":
        path.mkdir(parents=True)
    else:
        path.parent.mkdir(parents=True)
        path.write_text("{", encoding="utf-8")
    assert launcher.main([]) == 2
    assert "mcp.json" in capsys.readouterr().err
