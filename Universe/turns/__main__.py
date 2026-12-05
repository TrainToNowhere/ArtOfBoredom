"""turns — command line front door.

    turns chat              talk, watch the window, use tools
    turns once "..."        one prompt, one answer
    turns context           the budget and its watermarks
    turns tools             what the model can call
    turns doctor            is the endpoint there, what model, what key
    turns sessions          recorded sessions
    turns show [ID]         read one back

The Makefile in the repository root passes configuration through TURNS_*
environment variables; direct flags override them.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any

from . import __version__
from .agent import Agent
from .client import ApiError, OpenAIClient, TransportError, stderr_log
from .config import ConfigError, PROVIDERS, Settings
from .context import ContextManager
from .session import (
    Session,
    SessionError,
    age_text,
    human_bytes,
    newest_first,
    peek,
)
from .tokens import clip_text
from .tools import Tool, ToolError, ToolRegistry, builtin_tools, load_custom_tools


# --------------------------------------------------------------------- args


def add_settings_flags(parser: argparse.ArgumentParser) -> None:
    group = parser.add_argument_group("endpoint")
    group.add_argument("--provider", choices=sorted(PROVIDERS), default=None)
    group.add_argument("--base-url", default=None, help="OpenAI-compatible base URL")
    group.add_argument("--api-key", default=None)
    group.add_argument("--model", default=None, help="model id, or 'auto'")

    window = parser.add_argument_group("context window")
    window.add_argument("--context-window", type=int, default=None)
    window.add_argument("--reserve-output", type=int, default=None)
    window.add_argument("--notify-at", type=float, default=None)
    window.add_argument("--warn-at", type=float, default=None)
    window.add_argument("--compact-at", type=float, default=None)
    window.add_argument("--keep-recent", type=int, default=None)
    window.add_argument("--summary-tokens", type=int, default=None)

    generation = parser.add_argument_group("generation")
    generation.add_argument("--temperature", type=float, default=None)
    generation.add_argument("--max-tokens", type=int, default=None)
    generation.add_argument("--timeout", type=float, default=None)
    generation.add_argument("--retries", type=int, default=None)
    generation.add_argument("--stream", dest="stream", action="store_true", default=None)
    generation.add_argument("--no-stream", dest="stream", action="store_false")

    tools = parser.add_argument_group("tools")
    tools.add_argument("--tools", dest="use_tools", action="store_true", default=None)
    tools.add_argument("--no-tools", dest="use_tools", action="store_false")
    tools.add_argument("--tool-rounds", type=int, default=None)
    tools.add_argument("--tools-file", default=None)

    conversation = parser.add_argument_group("conversation")
    conversation.add_argument("--workspace", default=None)
    conversation.add_argument("--system", default=None)
    conversation.add_argument("--system-file", default=None)
    conversation.add_argument("--session-dir", default=None)
    conversation.add_argument("--quiet", action="store_const", const=True, default=None)
    conversation.add_argument("--verbose", action="store_const", const=True, default=None)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="turns",
        description="Drive AI request turns with a measured, managed context window.",
    )
    parser.add_argument("--version", action="version", version=f"turns {__version__}")
    sub = parser.add_subparsers(dest="command")

    chat = sub.add_parser("chat", help="interactive conversation")
    add_settings_flags(chat)
    chat.add_argument(
        "--resume",
        nargs="?",
        const="latest",
        default=None,
        metavar="ID",
        help="continue a recorded session (default: latest)",
    )

    once = sub.add_parser("once", help="one prompt, one answer")
    add_settings_flags(once)
    once.add_argument("prompt", nargs="*", help="prompt text; or TURNS_PROMPT, or stdin")
    once.add_argument(
        "--resume", nargs="?", const="latest", default=None, metavar="ID"
    )

    auto = sub.add_parser(
        "auto", help="let the model work autonomously for a number of turns"
    )
    add_settings_flags(auto)
    auto.add_argument("prompt", nargs="*", help="initial goal; or TURNS_PROMPT, or stdin")
    auto.add_argument(
        "--resume", nargs="?", const="latest", default=None, metavar="ID"
    )
    auto.add_argument(
        "--turns",
        dest="auto_turns",
        type=int,
        default=None,
        metavar="N",
        help="maximum turns (default: TURNS_AUTO_TURNS or 10)",
    )
    auto.add_argument(
        "--until",
        dest="done_marker",
        default=None,
        metavar="LINE",
        help="stop when the model emits this line by itself ('' disables)",
    )
    auto.add_argument(
        "--continue-prompt",
        dest="continue_prompt",
        default=None,
        metavar="TEXT",
        help="user message sent between autonomous turns",
    )

    tools_cmd = sub.add_parser("tools", help="list the tools the model may call")
    add_settings_flags(tools_cmd)

    context_cmd = sub.add_parser("context", help="show the window budget")
    add_settings_flags(context_cmd)

    doctor = sub.add_parser("doctor", help="check endpoint, model, key, budget")
    add_settings_flags(doctor)

    sessions = sub.add_parser("sessions", help="list recorded sessions")
    add_settings_flags(sessions)
    sessions.add_argument("--limit", type=int, default=20)

    show = sub.add_parser("show", help="print a recorded session")
    add_settings_flags(show)
    show.add_argument("session", nargs="?", default="latest", metavar="ID")
    show.add_argument("--last", type=int, default=12, help="messages to show (default 12)")
    return parser


OVERRIDES = (
    "provider",
    "base_url",
    "api_key",
    "model",
    "context_window",
    "reserve_output",
    "notify_at",
    "warn_at",
    "compact_at",
    "keep_recent",
    "summary_tokens",
    "temperature",
    "max_tokens",
    "timeout",
    "retries",
    "stream",
    "use_tools",
    "tool_rounds",
    "tools_file",
    "workspace",
    "system",
    "system_file",
    "session_dir",
    "quiet",
    "verbose",
    "auto_turns",
    "done_marker",
    "continue_prompt",
)


def settings_from_args(args: argparse.Namespace) -> Settings:
    settings = Settings.from_env()
    for name in OVERRIDES:
        value = getattr(args, name, None)
        if value is not None:
            setattr(settings, name, value)
    return settings.finalize()


# ------------------------------------------------------------------ runtime


def build_registry(settings: Settings) -> ToolRegistry:
    registry = ToolRegistry(
        settings.workspace,
        default_max_tokens=min(2500, max(600, settings.usable // 20)),
    )
    for tool in builtin_tools(settings.workspace):
        registry.add(tool)
    registry.add(
        Tool(
            name="context_status",
            description=(
                "Report how full this conversation's context window is: tokens "
                "used, tokens free, fraction, level, message count, summary."
            ),
            parameters={"type": "object", "properties": {}},
            handler=lambda: "ERROR: context_status is only available during a chat",
            max_tokens=300,
        )
    )
    if settings.tools_file:
        added = load_custom_tools(settings.tools_file, registry)
        if added and not settings.quiet:
            print(f"[turns] loaded custom tools: {', '.join(added)}", file=sys.stderr)
    return registry


def build_agent(
    settings: Settings,
    resume: str | None = None,
    system_override: bool = False,
) -> Agent:
    if settings.needs_api_key:
        key_var = PROVIDERS[settings.provider]["api_key_env"]
        raise ConfigError(
            f"provider {settings.provider!r} needs an API key: set {key_var} or "
            "TURNS_API_KEY or --api-key"
        )
    client = OpenAIClient(settings, log=stderr_log)
    if settings.verbose:
        stderr_log(f"resolving model at {client.models_url}")
    settings.model = client.resolve_model()

    if resume:
        session = Session.load(settings.session_dir, resume)
        session.touch_header(
            provider=settings.provider,
            base_url=settings.base_url,
            model=settings.model,
            context_window=settings.context_window,
        )
        if system_override:
            session.record_system(settings.system)
    else:
        session = Session.create(
            settings.session_dir,
            settings.system,
            provider=settings.provider,
            base_url=settings.base_url,
            model=settings.model,
            context_window=settings.context_window,
            workspace=str(settings.workspace),
        )

    registry = build_registry(settings)
    manager = ContextManager(settings)
    agent = Agent(settings, client, registry, session, manager)
    registry.add(
        Tool(
            name="context_status",
            description=(
                "Report how full this conversation's context window is: tokens "
                "used, tokens free, fraction, level, message count, summary."
            ),
            parameters={"type": "object", "properties": {}},
            handler=lambda: _context_report(agent),
            max_tokens=300,
        )
    )
    return agent


def _context_report(agent: Agent) -> str:
    status = agent.context_status()
    return json.dumps(
        {
            "window_tokens": status.window,
            "usable_tokens": status.usable,
            "used_tokens_estimated": status.used,
            "remaining_tokens": status.remaining,
            "fraction": round(status.fraction, 3),
            "level": status.level,
            "messages": status.messages,
            "has_summary": status.has_summary,
        },
        ensure_ascii=False,
    )


# ---------------------------------------------------------------- commands


def print_header(settings: Settings, agent: Agent) -> None:
    if settings.quiet:
        return
    session = agent.session
    print(
        f"turns {__version__} · {settings.model} · "
        f"window {settings.context_window:,} "
        f"({settings.usable:,} usable) · tools {len(agent.registry.names())}",
        file=sys.stderr,
    )
    print(f"session {session.id} → {session.path}", file=sys.stderr)
    print(
        "commands: /context /compact /tools /system /reset /model /session /help /exit",
        file=sys.stderr,
    )


def _stdout_writer(text: str) -> None:
    sys.stdout.write(text)
    sys.stdout.flush()


def ask_and_print(agent: Agent, settings: Settings, prompt: str) -> str:
    if settings.stream:
        answer = agent.ask(prompt, on_delta=_stdout_writer)
        if answer:
            print(flush=True)
    else:
        answer = agent.ask(prompt)
        if answer:
            print(answer, flush=True)
        else:
            print(flush=True)
    agent.report_status()
    return answer


def command_help() -> None:
    print(
        "commands:\n"
        "  /context   how full the window is, and what the model was told\n"
        "  /compact   fold older turns into the summary now\n"
        "  /tools     list callable tools\n"
        "  /system    show the base system prompt; /system TEXT replaces it\n"
        "  /model     resolved model\n"
        "  /session   session id, file, counts\n"
        "  /reset     clear live turns (the session file keeps the record)\n"
        "  /help      this list\n"
        "  /exit      leave"
    )


def handle_command(agent: Agent, line: str) -> bool:
    """Run a slash command. Returns False when the chat should end."""
    command, _, rest = line.partition(" ")
    command = command.strip().lower()
    rest = rest.strip()
    if command in ("/exit", "/quit", "/q"):
        return False
    if command == "/help":
        command_help()
    elif command == "/context":
        status = agent.context_status()
        print(status.detail())
        print("\nwhat the model is told next:")
        print("  " + agent.manager.notice(status).replace("\n", "\n  "))
    elif command == "/compact":
        events = agent.compact_now()
        if events:
            for event in events:
                print(f"compaction: {json.dumps(event, ensure_ascii=False)}")
        else:
            print("nothing to compact — the live conversation is already small")
    elif command == "/tools":
        for block in agent.registry.describe():
            print(block)
    elif command == "/system":
        if rest:
            agent.set_system(rest)
            print("system prompt replaced for this session")
        else:
            print(agent.conversation.system or "(empty)")
    elif command == "/model":
        print(agent.client.model or "(unresolved)")
    elif command == "/session":
        print(agent.session.describe())
        print(f"events      {agent.session.event_count}")
    elif command == "/reset":
        agent.reset()
        print("live conversation cleared; the session file keeps the record")
    else:
        print(f"unknown command {command!r}")
        command_help()
    return True


def cmd_chat(args: argparse.Namespace) -> int:
    settings = settings_from_args(args)
    system_override = args.system is not None or args.system_file is not None
    try:
        agent = build_agent(settings, args.resume, system_override)
    except (TransportError, ApiError) as exc:
        print(f"turns: cannot start: {exc}", file=sys.stderr)
        return 2
    print_header(settings, agent)

    # Piped input is one turn, not a fake interactive session.
    if not sys.stdin.isatty():
        text = sys.stdin.read()
        if text.strip():
            try:
                ask_and_print(agent, settings, text)
            except (ApiError, TransportError) as exc:
                print(f"turns: {agent.client.explain(exc)}", file=sys.stderr)
                return 2
            except KeyboardInterrupt:
                return 130
        print(f"session saved: {agent.session.path}", file=sys.stderr)
        return 0

    history = settings.session_dir / "readline_history"
    readline = None
    try:
        import readline as readline_module  # type: ignore[no-redef]

        readline = readline_module
        try:
            readline.read_history_file(history)
        except OSError:
            pass
    except ImportError:
        pass

    try:
        while True:
            try:
                line = input("turns> ")
            except EOFError:
                print()
                break
            except KeyboardInterrupt:
                print()
                continue
            line = line.strip()
            if not line:
                continue
            if line.startswith("/"):
                if not handle_command(agent, line):
                    break
                continue
            try:
                ask_and_print(agent, settings, line)
            except KeyboardInterrupt:
                print("\n[turns] interrupted; the session is intact", file=sys.stderr)
            except (ApiError, TransportError) as exc:
                print(f"turns: {agent.client.explain(exc)}", file=sys.stderr)
    finally:
        if readline is not None:
            try:
                settings.session_dir.mkdir(parents=True, exist_ok=True)
                readline.write_history_file(history)
            except OSError:
                pass
        print(f"session saved: {agent.session.path}", file=sys.stderr)
    return 0


def resolve_prompt(parts: list[str]) -> str:
    prompt = " ".join(parts).strip()
    if not prompt:
        prompt = os.environ.get("TURNS_PROMPT", "").strip()
    if not prompt and not sys.stdin.isatty():
        prompt = sys.stdin.read().strip()
    return prompt


def cmd_once(args: argparse.Namespace) -> int:
    settings = settings_from_args(args)
    prompt = resolve_prompt(args.prompt)
    if not prompt:
        print("turns: nothing to ask (pass a prompt, TURNS_PROMPT, or stdin)", file=sys.stderr)
        return 2
    system_override = args.system is not None or args.system_file is not None
    try:
        agent = build_agent(settings, args.resume, system_override)
    except (TransportError, ApiError) as exc:
        print(f"turns: cannot start: {exc}", file=sys.stderr)
        return 2
    try:
        answer = ask_and_print(agent, settings, prompt)
        if not answer:
            print("[turns] the model returned no text", file=sys.stderr)
    except KeyboardInterrupt:
        print("\n[turns] interrupted", file=sys.stderr)
        return 130
    except (ApiError, TransportError) as exc:
        print(f"turns: {agent.client.explain(exc)}", file=sys.stderr)
        return 2
    if not settings.quiet:
        print(f"session saved: {agent.session.path}", file=sys.stderr)
    return 0


MARKER_WRAP = " \t\r\n`*_\"'"
MARKER_PUNCT = ".:;!"


def _marker_line(line: str) -> str:
    return line.strip().strip(MARKER_WRAP).strip().strip(MARKER_PUNCT).strip().lower()


def reached_done(text: str, marker: str) -> bool:
    """True when the assistant emits the stop line by itself.

    Only a whole line counts, after stripping markdown wrappers and trailing
    punctuation, so prose that merely mentions the word does not stop the run.
    An empty marker disables the check.
    """
    marker = marker.strip()
    if not marker:
        return False
    wanted = _marker_line(marker)
    return any(
        _marker_line(line) == wanted for line in text.splitlines() if line.strip()
    )


def cmd_auto(args: argparse.Namespace) -> int:
    settings = settings_from_args(args)
    prompt = resolve_prompt(args.prompt)
    if not prompt:
        print(
            "turns: nothing to start with (pass a goal, TURNS_PROMPT, or stdin)",
            file=sys.stderr,
        )
        return 2
    system_override = args.system is not None or args.system_file is not None
    try:
        agent = build_agent(settings, args.resume, system_override)
    except (TransportError, ApiError) as exc:
        print(f"turns: cannot start: {exc}", file=sys.stderr)
        return 2

    if not settings.quiet:
        print(
            f"turns {__version__} · {settings.model} · "
            f"window {settings.context_window:,} · {settings.auto_turns} autonomous turns",
            file=sys.stderr,
        )
        print(f"session {agent.session.id} → {agent.session.path}", file=sys.stderr)
        if settings.done_marker:
            print(
                f"stop line {settings.done_marker!r} · continue prompt "
                f"{settings.continue_prompt!r}",
                file=sys.stderr,
            )
        else:
            print("no stop line; running until the turn budget is spent", file=sys.stderr)

    agent.session.record_event(
        "auto_start",
        turns=settings.auto_turns,
        until=settings.done_marker or None,
        continue_prompt=settings.continue_prompt,
    )

    current = prompt
    completed = 0
    stop = "turn budget exhausted"
    code = 0
    try:
        for index in range(1, settings.auto_turns + 1):
            if not settings.quiet:
                print(
                    f"[turns] autonomous turn {index}/{settings.auto_turns}",
                    file=sys.stderr,
                    flush=True,
                )
            answer = ask_and_print(agent, settings, current)
            completed = index
            done = reached_done(answer, settings.done_marker)
            agent.session.record_event(
                "auto_turn", index=index, of=settings.auto_turns, done=done
            )
            if done:
                stop = "stop line reached"
                break
            if not answer.strip():
                stop = "empty reply"
                break
            current = settings.continue_prompt
    except KeyboardInterrupt:
        stop = "interrupted"
        code = 130
    except (ApiError, TransportError) as exc:
        stop = f"error: {agent.client.explain(exc)}"
        code = 2

    agent.session.record_event("auto_end", reason=stop, turns=completed)
    if not settings.quiet:
        print(f"[turns] stopped: {stop} after {completed} turn(s)", file=sys.stderr)
        print(f"session saved: {agent.session.path}", file=sys.stderr)
    return code


def cmd_context(args: argparse.Namespace) -> int:
    settings = settings_from_args(args)
    print(settings.describe())
    print()
    print(
        "The model is told the fill level before every request. At "
        f"{settings.notify_at:.0%} it is asked to plan, at {settings.warn_at:.0%} to "
        f"wrap up, and at {settings.compact_at:.0%} older turns are folded into a "
        "summary. Sizes are estimated, then calibrated against the provider's own "
        "usage numbers."
    )
    return 0


def cmd_tools(args: argparse.Namespace) -> int:
    settings = settings_from_args(args)
    registry = build_registry(settings)
    for block in registry.describe():
        print(block)
    print()
    print(f"workspace: {settings.workspace}")
    print(f"custom:    {settings.tools_file or '—'}")
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    settings = settings_from_args(args)
    print(settings.describe())
    print()
    if settings.needs_api_key:
        key_var = PROVIDERS[settings.provider]["api_key_env"]
        print(f"key          missing ({key_var})")
    client = OpenAIClient(settings, log=stderr_log)
    try:
        names = client.list_models()
    except (TransportError, ApiError) as exc:
        print(f"endpoint     unreachable\n             {exc}")
        return 2
    print(f"endpoint     reachable ({len(names)} model(s) offered)")
    for name in names[:6]:
        print(f"             {name}")
    if len(names) > 6:
        print(f"             … and {len(names) - 6} more")
    try:
        resolved = client.resolve_model()
    except (TransportError, ApiError) as exc:
        print(f"model        unresolved: {exc}")
        return 2
    print(f"model        {resolved}")
    print(f"key          {'set' if settings.api_key else 'not needed / not set'}")
    return 0


def cmd_sessions(args: argparse.Namespace) -> int:
    settings = settings_from_args(args)
    files = newest_first(settings.session_dir)[: max(1, args.limit)]
    if not files:
        print(f"no sessions in {settings.session_dir}")
        return 0
    print(f"{'id':<26} {'age':>4} {'msgs':>5} {'size':>6}  {'model':<24} first prompt")
    for path in files:
        info = peek(path)
        first = (info["first_user"] or "").replace("\n", " ")
        first = clip_text(first, 40)
        print(
            f"{info['id']:<26} {age_text(info['mtime']):>4} "
            f"{info['messages']:>5} {human_bytes(info['size']):>6}  "
            f"{(info['model'] or '—'):<24} {first}"
        )
    print(f"\ndirectory: {settings.session_dir}")
    return 0


def _show_content(message: dict[str, Any], limit: int = 1200) -> str:
    content = message.get("content")
    if isinstance(content, list):
        content = "\n".join(
            str(part.get("text", ""))
            for part in content
            if isinstance(part, dict) and part.get("type") == "text"
        )
    if content is None:
        content = ""
    return clip_text(str(content).strip(), limit)


def cmd_show(args: argparse.Namespace) -> int:
    settings = settings_from_args(args)
    session = Session.load(settings.session_dir, args.session)
    print(session.describe())
    print(f"events    {session.event_count}")
    if session.conversation.summary:
        print("\n--- compacted summary ---")
        print(session.conversation.summary)
    messages = session.conversation.messages
    shown = messages[-max(1, args.last) :]
    if not shown:
        print("\n(no messages yet)")
        return 0
    print(f"\n--- last {len(shown)} of {len(messages)} messages ---")
    for message in shown:
        role = message.get("role", "?")
        text = _show_content(message)
        calls = message.get("tool_calls") or []
        if calls:
            names = ", ".join(
                str((call.get("function") or {}).get("name", "?")) for call in calls
            )
            text += f"\n[tool calls: {names}]"
        if role == "tool":
            text = f"[{message.get('tool_call_id', '?')}] " + text
        print(f"\n{role}: {text}")
    return 0


COMMANDS = {
    "chat": cmd_chat,
    "once": cmd_once,
    "auto": cmd_auto,
    "context": cmd_context,
    "tools": cmd_tools,
    "doctor": cmd_doctor,
    "sessions": cmd_sessions,
    "show": cmd_show,
}


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 0
    try:
        return COMMANDS[args.command](args)
    except ConfigError as exc:
        print(f"turns: {exc}", file=sys.stderr)
        return 2
    except SessionError as exc:
        print(f"turns: {exc}", file=sys.stderr)
        return 2
    except ToolError as exc:
        print(f"turns: {exc}", file=sys.stderr)
        return 2
    except (ApiError, TransportError) as exc:
        print(f"turns: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
