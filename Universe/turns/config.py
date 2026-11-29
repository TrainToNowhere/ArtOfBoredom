"""Configuration from environment and CLI, with provider presets.

Everything the app needs is settable through `TURNS_*` environment variables so
the Makefile can pass values without quoting games. Explicit CLI flags win over
the environment; a non-empty `TURNS_SYSTEM_FILE` wins over `TURNS_SYSTEM`.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


class ConfigError(RuntimeError):
    """Configuration that cannot be used as given."""


PROVIDERS: dict[str, dict[str, str]] = {
    "local": {"base_url": "http://127.0.0.1:8000/v1", "api_key_env": ""},
    "openrouter": {
        "base_url": "https://openrouter.ai/api/v1",
        "api_key_env": "OPENROUTER_API_KEY",
    },
    "openai": {
        "base_url": "https://api.openai.com/v1",
        "api_key_env": "OPENAI_API_KEY",
    },
    "custom": {"base_url": "", "api_key_env": ""},
}

DEFAULT_SYSTEM = """You are a capable assistant working inside a runtime that manages your
context window for you.

Be concrete and honest. Say when you are unsure, when a result came from a tool,
and when you could not check something. Do not invent file contents, numbers, or
command output.

You have tools. Use them when they measurably improve the answer; do not use them
for decoration. A tool result is evidence, not proof: read errors, notice
truncation markers, and stay inside the workspace.

The runtime appends a one-line context report to this prompt and warns you before
the window fills. When it warns, finish the current thought safely instead of
starting new work, and keep anything that must survive in your reply."""


DEFAULT_CONTINUE = "Continue. If the task is complete, reply with only DONE."


def _env(name: str, default: str = "") -> str:
    value = os.environ.get(name)
    if value is None:
        return default
    value = value.strip()
    return value if value else default


def _env_int(name: str) -> int | None:
    raw = _env(name)
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer, got {raw!r}") from exc


def _env_float(name: str) -> float | None:
    raw = _env(name)
    if not raw:
        return None
    try:
        return float(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be a number, got {raw!r}") from exc


def _env_bool(name: str) -> bool | None:
    raw = _env(name).lower()
    if not raw:
        return None
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    raise ConfigError(f"{name} must be a boolean, got {raw!r}")


def default_state_dir() -> Path:
    base = _env("XDG_STATE_HOME")
    if base:
        root = Path(base)
    else:
        root = Path.home() / ".local" / "state"
    return root / "turns"


@dataclass
class Settings:
    # provider / endpoint
    provider: str = "local"
    base_url: str = ""
    api_key: str = ""
    model: str = ""

    # the window
    context_window: int = 32768
    reserve_output: int = 0  # 0 -> derived from the window
    notify_at: float = 0.60  # tell the model how full the window is
    warn_at: float = 0.80  # tell it to wrap up
    compact_at: float = 0.90  # summarize older turns before the request

    # generation
    temperature: float = 0.7
    max_tokens: int = 0  # 0 -> reserve_output
    timeout: float = 300.0
    retries: int = 3
    stream: bool = True
    use_tools: bool = True
    tool_rounds: int = 8

    # conversation
    system: str = DEFAULT_SYSTEM
    system_file: str = ""
    keep_recent: int = 8
    summary_tokens: int = 768

    # autonomous mode (turns auto)
    auto_turns: int = 10
    done_marker: str = "DONE"
    continue_prompt: str = DEFAULT_CONTINUE

    # where / how
    workspace: Path = field(default_factory=Path.cwd)
    session_dir: Path = field(default_factory=default_state_dir)
    tools_file: str = ""
    quiet: bool = False
    verbose: bool = False

    # ------------------------------------------------------------------ env

    @classmethod
    def from_env(cls) -> "Settings":
        settings = cls()
        settings.provider = _env("TURNS_PROVIDER", settings.provider)
        settings.base_url = _env("TURNS_BASE_URL")
        settings.api_key = _env("TURNS_API_KEY")
        settings.model = _env("TURNS_MODEL")

        for name, attr in (
            ("TURNS_CONTEXT_WINDOW", "context_window"),
            ("TURNS_RESERVE_OUTPUT", "reserve_output"),
            ("TURNS_MAX_TOKENS", "max_tokens"),
            ("TURNS_RETRIES", "retries"),
            ("TURNS_TOOL_ROUNDS", "tool_rounds"),
            ("TURNS_KEEP_RECENT", "keep_recent"),
            ("TURNS_SUMMARY_TOKENS", "summary_tokens"),
            ("TURNS_AUTO_TURNS", "auto_turns"),
        ):
            value = _env_int(name)
            if value is not None:
                setattr(settings, attr, value)

        for name, attr in (
            ("TURNS_TEMPERATURE", "temperature"),
            ("TURNS_TIMEOUT", "timeout"),
            ("TURNS_NOTIFY_AT", "notify_at"),
            ("TURNS_WARN_AT", "warn_at"),
            ("TURNS_COMPACT_AT", "compact_at"),
        ):
            value = _env_float(name)
            if value is not None:
                setattr(settings, attr, value)

        stream = _env_bool("TURNS_STREAM")
        if stream is not None:
            settings.stream = stream
        tools = _env_bool("TURNS_TOOLS")
        if tools is not None:
            settings.use_tools = tools
        quiet = _env_bool("TURNS_QUIET")
        if quiet is not None:
            settings.quiet = quiet
        verbose = _env_bool("TURNS_VERBOSE")
        if verbose is not None:
            settings.verbose = verbose

        system = _env("TURNS_SYSTEM")
        if system:
            settings.system = system
        settings.system_file = _env("TURNS_SYSTEM_FILE")
        settings.tools_file = _env("TURNS_TOOLS_FILE")
        if "TURNS_DONE" in os.environ:
            # Unlike other strings, an empty stop line is meaningful: it disables it.
            settings.done_marker = os.environ["TURNS_DONE"].strip()
        settings.continue_prompt = _env("TURNS_CONTINUE", settings.continue_prompt)

        workspace = _env("TURNS_WORKSPACE")
        if workspace:
            settings.workspace = Path(workspace)
        session_dir = _env("TURNS_SESSION_DIR")
        if session_dir:
            settings.session_dir = Path(session_dir)
        return settings

    # ------------------------------------------------------------- finalize

    def finalize(self) -> "Settings":
        """Resolve provider defaults, derived sizes, and paths in place."""
        if self.provider not in PROVIDERS:
            raise ConfigError(
                f"unknown provider {self.provider!r}; choose from {', '.join(PROVIDERS)}"
            )
        preset = PROVIDERS[self.provider]

        if not self.base_url:
            self.base_url = preset["base_url"]
        if not self.api_key and preset.get("api_key_env"):
            self.api_key = _env(preset["api_key_env"])
        if not self.base_url:
            raise ConfigError(
                "no base URL: set TURNS_BASE_URL or --base-url for the custom provider"
            )

        if self.context_window < 1024:
            raise ConfigError("context window must be at least 1024 tokens")
        if self.reserve_output <= 0:
            self.reserve_output = min(4096, max(512, self.context_window // 8))
        if self.reserve_output >= self.context_window:
            raise ConfigError("reserved output tokens must leave room for the prompt")
        if self.max_tokens <= 0:
            self.max_tokens = self.reserve_output
        if self.max_tokens > self.usable:
            self.max_tokens = self.usable

        if self.keep_recent < 1:
            raise ConfigError("keep_recent must be at least 1")
        if self.tool_rounds < 0:
            raise ConfigError("tool_rounds cannot be negative")
        if self.auto_turns < 1:
            raise ConfigError("auto turns must be at least 1")
        self.done_marker = self.done_marker.strip()
        if self.continue_prompt == DEFAULT_CONTINUE and self.done_marker != "DONE":
            self.continue_prompt = (
                f"Continue. If the task is complete, reply with only {self.done_marker}."
                if self.done_marker
                else "Continue. If the task is complete, stop."
            )
        self.continue_prompt = self.continue_prompt.strip() or "Continue."
        if self.summary_tokens < 64:
            self.summary_tokens = 64

        if not (0.1 <= self.notify_at < self.warn_at < self.compact_at < 1.0):
            raise ConfigError(
                "watermarks must satisfy 0.1 <= notify_at < warn_at < compact_at < 1.0 "
                f"(got {self.notify_at}, {self.warn_at}, {self.compact_at})"
            )

        self.workspace = Path(self.workspace).expanduser().resolve()
        if not self.workspace.is_dir():
            raise ConfigError(f"workspace is not a directory: {self.workspace}")
        self.session_dir = Path(self.session_dir).expanduser().resolve()

        if self.system_file:
            path = Path(self.system_file).expanduser()
            if not path.is_file():
                raise ConfigError(f"system prompt file not found: {path}")
            self.system = path.read_text(encoding="utf-8")
        return self

    # -------------------------------------------------------------- derived

    @property
    def usable(self) -> int:
        """Prompt tokens available after reserving room for the reply."""
        return max(512, self.context_window - self.reserve_output)

    @property
    def needs_api_key(self) -> bool:
        return self.provider in ("openrouter", "openai") and not self.api_key

    def describe(self) -> str:
        key = "set" if self.api_key else "—"
        return (
            f"provider     {self.provider}\n"
            f"base URL     {self.base_url}\n"
            f"model        {self.model or 'auto (resolved from /v1/models)'}\n"
            f"api key      {key}\n"
            f"window       {self.context_window:,} tokens\n"
            f"reserve      {self.reserve_output:,} tokens for the reply\n"
            f"usable       {self.usable:,} tokens for the prompt\n"
            f"watermarks   {self.notify_at:.0%} notice · {self.warn_at:.0%} warn · "
            f"{self.compact_at:.0%} compact\n"
            f"temperature  {self.temperature}\n"
            f"tools        {'on' if self.use_tools else 'off'}"
            f" ({self.tool_rounds} rounds max)\n"
            f"autonomy     up to {self.auto_turns} turns, "
            f"stop line {self.done_marker!r}\n"
            f"workspace    {self.workspace}\n"
            f"sessions     {self.session_dir}"
        )
