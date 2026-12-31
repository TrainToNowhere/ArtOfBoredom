import json
import shlex
from datetime import timedelta
from pathlib import Path

from gambler.modes import MODES
from gambler.run import agent_command
from gambler.server import SERVER_NAME
from gambler.settings import load_settings
from tests.conftest import T0
from tests.unit.test_server import TOOLS

CONFIG = Path(__file__).parents[2] / "config" / "trader-settings.json"
DOMAINS = {
    "kraken.com", "coindesk.com", "cointelegraph.com", "federalreserve.gov", "wikipedia.org", "investopedia.com",
    "quantpedia.com",
}  # fmt: skip


def options(tmp_path: Path, model: str | None = None) -> dict[str, str]:
    settings = load_settings({"HOME": "/h", "GAMBLER_DATA_DIR": str(tmp_path), "SQ_DATA_DIR": "/memory"})
    argv = agent_command(
        settings, 7, MODES["proven"], T0, T0 + timedelta(minutes=20), "the-session", "/bin/claude", model
    )
    assert argv[0] == "/bin/claude"
    assert "--strict-mcp-config" in argv
    assert "--chrome" not in argv
    return {flag: value for flag, value in zip(argv, argv[1:], strict=False) if flag.startswith("-")}


def test_the_agent_has_its_tools_the_memory_and_the_web_but_no_files_and_no_shell(tmp_path: Path) -> None:
    agents = json.loads(options(tmp_path)["--agents"])
    assert set(agents) == {"reasoner", "memory"}
    assert agents["reasoner"]["tools"] == ["Agent(memory)", "WebSearch", "WebFetch", "mcp__gambler"]
    assert agents["reasoner"]["disallowedTools"] == ["mcp__silly_questions__*"]
    assert all(tool.startswith("mcp__silly_questions__") for tool in agents["memory"]["tools"])


def test_everything_that_is_not_listed_is_refused(tmp_path: Path) -> None:
    given = options(tmp_path)
    assert given["--permission-mode"] == "dontAsk"
    assert given["--settings"] == str(CONFIG)
    rules = json.loads(CONFIG.read_text(encoding="utf-8"))
    web = {f"WebFetch(domain:{prefix}{domain})" for domain in DOMAINS for prefix in ("", "*.")}
    assert set(rules["permissions"]["allow"]) == {"mcp__gambler", "Agent", "mcp__silly_questions__*", "WebSearch"} | web
    assert {"Bash", "Read", "Edit", "Write", "NotebookEdit"} <= set(rules["permissions"]["deny"])


def test_the_agent_is_told_its_mode(tmp_path: Path) -> None:
    prompt = options(tmp_path)["-p"]
    assert "mode proven" in prompt and "at 2027-01-01T00:20:00Z you are stopped" in prompt
    assert "experiment" not in prompt  # not every mode wants new ones


def test_opus_is_the_default_model(tmp_path: Path) -> None:
    assert json.loads(CONFIG.read_text(encoding="utf-8"))["model"] == "opus"
    assert "--model" not in options(tmp_path)
    assert options(tmp_path, "sonnet")["--model"] == "sonnet"


def test_the_tool_server_knows_its_run(tmp_path: Path) -> None:
    config = json.loads(Path(options(tmp_path)["--mcp-config"]).read_text(encoding="utf-8"))
    assert set(config["mcpServers"]) == {SERVER_NAME}
    assert config["mcpServers"][SERVER_NAME]["env"] == {
        "GAMBLER_RUN": "7", "GAMBLER_DEADLINE": "2027-01-01T00:20:00Z",
        "GAMBLER_DATA_DIR": str(tmp_path), "SQ_DATA_DIR": "/memory",
    }  # fmt: skip


def test_the_profile_names_every_tool_it_talks_about(tmp_path: Path) -> None:
    prompt = json.loads(options(tmp_path)["--agents"])["reasoner"]["prompt"]
    missing = {name for name in TOOLS if f"`{name}`" not in prompt}
    assert missing == {
        "history",
        "experiments",
        "open_forecasts",
    }  # to look something up; their descriptions are enough
    assert "EVIDENCE TO REPORT" in prompt
    assert "exactly `trading` and `gambler`" in prompt  # `make stats` of SillyQuestions counts the second one apart


def test_a_run_without_news_is_not_reminded_of_a_report(tmp_path: Path) -> None:
    profile = json.loads(options(tmp_path)["--agents"])["reasoner"]
    [stop] = profile["hooks"]["Stop"][0]["hooks"]
    *_, option, said = shlex.split(stop["command"])
    assert option == "--unless-said"
    assert f"`{said}`" in profile["prompt"]


def test_the_agent_knows_which_pages_it_can_open(tmp_path: Path) -> None:
    prompt = json.loads(options(tmp_path)["--agents"])["reasoner"]["prompt"]
    assert {domain for domain in DOMAINS if f"`{domain}`" not in prompt} == set()


def test_personal_notes_and_the_git_history_stay_out_of_the_context() -> None:
    settings = json.loads(CONFIG.read_text(encoding="utf-8"))
    assert settings["autoMemoryEnabled"] is False
    assert settings["includeGitInstructions"] is False
