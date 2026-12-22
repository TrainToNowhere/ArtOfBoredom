"""Evaluate the logs of the spike runs and print one `S<n> PASS|FAIL <evidence>` line.

Usage: checks.py <question> <spike_dir> <claude_version>

<spike_dir> holds the run directories a (project agent file), b (--agents), c (switch-off / arm A),
d (plain session); each with logs/ and meta.json written by check_claude_code.sh.
PASS means the behaviour the integration needs was observed; FAIL means it was not (or the run failed).
Reads only the spike's own logs and the transcripts of the spike's own sessions.
"""

import glob
import json
import os
import sys
from pathlib import Path
from typing import Any

SPIKE = Path(sys.argv[2])
VERSION = sys.argv[3]
PROJECTS = Path.home() / ".claude" / "projects"


def jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    entries = []
    for line in path.read_text().splitlines():
        try:
            entries.append(json.loads(line))
        except ValueError:
            continue
    return entries


def meta(run: str) -> dict[str, Any]:
    path = SPIKE / run / "meta.json"
    return json.loads(path.read_text()) if path.exists() else {}


def hooks(run: str) -> list[dict[str, Any]]:
    return jsonl(SPIKE / run / "logs" / "hooks.jsonl")


def mcp(run: str) -> list[dict[str, Any]]:
    return jsonl(SPIKE / run / "logs" / "mcp.jsonl")


def stream(run: str) -> list[dict[str, Any]]:
    return jsonl(SPIKE / run / "logs" / "out.jsonl")


def init_event(run: str) -> dict[str, Any]:
    for event in stream(run):
        if event.get("type") == "system" and event.get("subtype") == "init":
            return event
    return {}


def result_event(run: str) -> dict[str, Any]:
    events = [e for e in stream(run) if e.get("type") == "result"]
    if events:
        return events[-1]
    path = SPIKE / run / "logs" / "out.json"
    try:
        return json.loads(path.read_text()) if path.exists() else {}
    except ValueError:
        return {}


def starts(run: str, server: str) -> list[dict[str, Any]]:
    return [e for e in mcp(run) if e.get("server") == server and e.get("event") == "start"]


def calls(run: str, server: str) -> list[dict[str, Any]]:
    return [e for e in mcp(run) if e.get("server") == server and e.get("event") == "tools/call"]


def transcript(session_id: str) -> Path | None:
    matches = glob.glob(str(PROJECTS / "*" / f"{session_id}.jsonl"))
    return Path(matches[0]) if matches else None


def tilde(path: Path | str) -> str:
    return str(path).replace(str(Path.home()), "~")


def emit(question: str, passed: bool, evidence: str) -> None:
    print(f"{question} {'PASS' if passed else 'FAIL'} {evidence}")


def ev(entry: dict[str, Any], key: str) -> Any:
    return entry.get("input", {}).get(key)


def debug_lines(run: str, needle: str) -> list[str]:
    path = SPIKE / run / "logs" / "debug.log"
    if not path.exists():
        return []
    return [line.split("] ", 1)[-1][:150] for line in path.read_text().splitlines() if needle in line]


def s1() -> None:
    events = sorted({ev(e, "hook_event_name") for e in hooks("b") if e["src"] == "fm-reasoner"})
    main_session = [e for e in hooks("b") if e["src"] == "fm-reasoner" and not ev(e, "agent_id")]
    main_events = sorted({ev(e, "hook_event_name") for e in main_session})
    file_entries = [e for e in hooks("a") if e["src"] == "fm-file"]
    skipped = debug_lines("a", "Skipping frontmatter hooks")
    passed = {"SessionStart", "UserPromptSubmit", "Stop"} <= set(main_events)
    emit(
        "S1",
        passed,
        f"--agents JSON: fm-reasoner hooks fired in main session for {main_events} "
        f"(all fm-reasoner events incl. subagent ones {events}); project agent file in untrusted -p dir: "
        f"{len(file_entries)} hook entries, debug: {skipped[0] if skipped else 'none'!r}",
    )


def s2() -> None:
    main = starts("b", "sqmain")
    memory = starts("b", "sqmem")
    main_actor = [s["env"].get("SQ_ACTOR") for s in main]
    memory_actor = [s["env"].get("SQ_ACTOR") for s in memory]
    servers = {s.get("name"): s.get("status") for s in init_event("b").get("mcp_servers", [])}
    file_starts = starts("a", "sqfile")
    skipped = debug_lines("a", "Skipping frontmatter MCP servers")
    lifetime = [(e["server"], e["event"]) for e in mcp("b") if e.get("event") in ("start", "exit")]
    passed = "reasoner" in main_actor and "memory" in memory_actor and bool(calls("b", "sqmem"))
    emit(
        "S2",
        passed,
        f"(run with --strict-mcp-config) main-session inline sqmain: starts={len(main)} SQ_ACTOR={main_actor} "
        f"init status={servers.get('sqmain')}; subagent inline sqmem: starts={len(memory)} SQ_ACTOR={memory_actor} "
        f"calls={len(calls('b', 'sqmem'))} (in main init: {servers.get('sqmem', 'absent')}); stub start/exit "
        f"events={lifetime}; project agent file in untrusted -p dir: sqfile starts={len(file_starts)}, "
        f"debug: {skipped[0] if skipped else 'none'!r}",
    )


def s3() -> None:
    rows = set()
    for entry in hooks("b"):
        name = ev(entry, "hook_event_name")
        tool = ev(entry, "tool_name") or "-"
        agent_id = "id" if ev(entry, "agent_id") else "no-id"
        rows.add(f"{entry['src']}:{name}:{tool}:{ev(entry, 'agent_type')}:{agent_id}")
    sessions = {ev(e, "session_id") for e in hooks("b")}
    expected = meta("b").get("session_id")
    main_ok = any(r.startswith("fm-reasoner:UserPromptSubmit:-:sq-reasoner:no-id") for r in rows)
    sub_ok = any(":PreToolUse:mcp__sqmem__ping:sq-memory:id" in r for r in rows) and any(
        ":PostToolUse:mcp__sqmem__ping:sq-memory:id" in r for r in rows
    )
    fm_reasoner_sub = sorted(r for r in rows if r.startswith("fm-reasoner") and "sq-memory" in r)
    emit(
        "S3",
        main_ok and sub_ok,
        f"session_ids={sorted(map(str, sessions))} (expected {expected}); "
        f"fm-reasoner hooks firing inside subagent: {fm_reasoner_sub or 'none'}; observed "
        f"(src:event:tool:agent_type:agent_id) = {sorted(rows)}",
    )


def s4() -> None:
    tools = init_event("b").get("tools", [])
    shared_in_main = [t for t in tools if t.startswith("mcp__sqshared__")]
    main_in_main = [t for t in tools if t.startswith("mcp__sqmain__")]
    spawn_tools = sorted(
        {
            ev(e, "tool_name")
            for e in hooks("b")
            if ev(e, "hook_event_name") == "PreToolUse" and ev(e, "agent_type") == "sq-reasoner"
        }
    )
    shared_calls = calls("b", "sqshared")
    shared_hook = sorted(
        {
            ev(e, "agent_type")
            for e in hooks("b")
            if ev(e, "hook_event_name") == "PostToolUse" and ev(e, "tool_name") == "mcp__sqshared__ping"
        }
    )
    passed = not shared_in_main and bool(shared_calls) and shared_hook == ["sq-memory"]
    emit(
        "S4",
        passed,
        f"main init tools: mcp__sqshared__*={shared_in_main or 'absent'}, mcp__sqmain__*={main_in_main or 'absent'}; "
        f"sqshared tools/call count={len(shared_calls)} by agent_type={shared_hook}; "
        f"tools the main agent called={spawn_tools}",
    )


def subagent_tool_sequence(run: str) -> list[str]:
    return [
        ev(e, "tool_name")
        for e in hooks(run)
        if e["src"] == "settings" and ev(e, "hook_event_name") == "PreToolUse" and ev(e, "agent_type") == "sq-memory"
    ]


def deferred_names(path: Path | None) -> list[str]:
    """Tool names Claude Code announced as deferred (behind ToolSearch) in a transcript."""
    if not path:
        return []
    names: set[str] = set()
    for record in jsonl(path):
        attachment = record.get("attachment") or {}
        if attachment.get("type") == "deferred_tools_delta":
            names.update(n for n in attachment.get("addedNames", []) if n.startswith("mcp__"))
    return sorted(names)


def s5() -> None:
    seq_b, seq_e = subagent_tool_sequence("b"), subagent_tool_sequence("e")
    sub_b, sub_e = sub_transcripts("b"), sub_transcripts("e")
    main_b = transcript(meta("b").get("session_id", ""))
    deferred_sub_b = deferred_names(sub_b[0] if sub_b else None)
    deferred_sub_e = deferred_names(sub_e[0] if sub_e else None)
    passed = (
        "mcp__sqmem__ping" in seq_b
        and "ToolSearch" not in seq_b[: seq_b.index("mcp__sqmem__ping")]
        and "mcp__sqmem__ping" not in deferred_sub_b + deferred_sub_e
    )
    emit(
        "S5",
        passed,
        f"run B (memory tools = 2 MCP tools; sqmem alwaysLoad, sqshared not): subagent calls={seq_b}, "
        f"deferred MCP tools in subagent={deferred_sub_b or 'none'}; run E (memory tools also list ToolSearch): "
        f"subagent calls={seq_e}, deferred MCP tools in subagent={deferred_sub_e or 'none'}; main session (B) "
        f"deferred MCP tools={deferred_names(main_b) or 'none'}",
    )


def sub_transcripts(run: str = "b") -> list[Path]:
    session = meta(run).get("session_id", "")
    main = transcript(session) if session else None
    if not main:
        return []
    return sorted(Path(p) for p in glob.glob(str(main.parent / session / "subagents" / "*.jsonl")))


def s6() -> None:
    stops = [e for e in hooks("b") if ev(e, "hook_event_name") == "Stop" and e["src"] == "fm-reasoner"]
    first = stops[0] if stops else {}
    continued = [e for e in stops if ev(e, "stop_hook_active") is True]
    first_blocked = bool(first.get("blocked")) and ev(first, "stop_hook_active") is False
    has_last = all("last_assistant_message" in e.get("input", {}) for e in stops) and bool(stops)
    cont_msg = ev(continued[0], "last_assistant_message") if continued else None
    passed = first_blocked and bool(continued) and has_last and "CONTINUED" in str(cont_msg)
    sequence = [(ev(e, "stop_hook_active"), e.get("blocked")) for e in stops]
    emit(
        "S6",
        passed,
        f"fm-reasoner Stop sequence (stop_hook_active, blocked)={sequence}; last_assistant_message present in all="
        f"{has_last}; continuation message={str(cont_msg)[:80]!r}; "
        f"first message={str(ev(first, 'last_assistant_message'))[:80]!r}",
    )


def s7() -> None:
    session = meta("b").get("session_id", "")
    main = transcript(session) if session else None
    subs = sub_transcripts()
    hook_paths = sorted({tilde(ev(e, "agent_transcript_path")) for e in hooks("b") if ev(e, "agent_transcript_path")})
    delivered = []
    for record in jsonl(main) if main else []:
        text = json.dumps(record.get("message", {}).get("content"))
        if record.get("type") == "user" and "MEMORY-DONE" in text:
            delivered.append("task-notification" if "<task-notification>" in text else "tool_result/other")
    sub_contains = any("MEMORY-DONE" in p.read_text() for p in subs)
    passed = bool(main) and bool(subs) and bool(delivered)
    emit(
        "S7",
        passed,
        f"main={tilde(main) if main else 'missing'}; subagent files={[tilde(p) for p in subs]}; "
        f"SubagentStop agent_transcript_path={hook_paths}; subagent result delivered into main transcript as "
        f"user record(s): {delivered or 'none'}; subagent file contains it: {sub_contains}",
    )


def claude_md_loaded(session_id: str) -> str:
    """Report whether the user's global CLAUDE.md was injected into a spike session (read-only check)."""
    source = Path.home() / ".claude" / "CLAUDE.md"
    path = transcript(session_id) if session_id else None
    if not source.exists() or not path:
        return "unknown"
    probes = [line.strip() for line in source.read_text().splitlines() if len(line.strip()) > 40]
    probes = [p for p in probes if '"' not in p and "\\" not in p][:5]
    text = path.read_text()
    return "yes" if f"Contents of {source}" in text or any(p in text for p in probes) else "no"


def s8() -> None:
    result = result_event("c")
    usage_keys = sorted((result.get("usage") or {}).keys())
    model_usage = sorted((result.get("modelUsage") or {}).keys())
    proj_hooks = [e for e in hooks("c") if e["src"] == "projsettings"]
    proj_mcp = starts("c", "sqproj")
    b_settings = [e for e in hooks("b") if e["src"] == "settings"]
    b_shared = starts("b", "sqshared")
    sources = meta("c").get("setting_sources")
    passed = (
        meta("c").get("exit") == 0
        and "total_cost_usd" in result
        and bool(usage_keys)
        and not proj_hooks
        and not proj_mcp
        and bool(b_settings)
        and bool(b_shared)
    )
    emit(
        "S8",
        passed,
        f"arm-A run (-p --agents <file> --agent, --strict-mcp-config, --setting-sources {sources!r}, json): "
        f"exit={meta('c').get('exit')} result={str(result.get('result'))[:30]!r} "
        f"top-level keys={sorted(result.keys())}; usage keys={usage_keys}; modelUsage models={model_usage}; "
        f"total_cost_usd={result.get('total_cost_usd')}; project .claude/settings.json hooks fired={len(proj_hooks)}; "
        f"project .mcp.json server starts={len(proj_mcp)}; run B: --settings hooks fired={len(b_settings)}, "
        f"--mcp-config server starts={len(b_shared)}; user CLAUDE.md injected: "
        f"B({meta('b').get('setting_sources')!r})={claude_md_loaded(meta('b').get('session_id', ''))} "
        f"C({sources!r})={claude_md_loaded(str(result.get('session_id', '')))} "
        f"D(plain, control)={claude_md_loaded(str(result_event('d').get('session_id', '')))}",
    )


def s9() -> None:
    data_dir = meta("b").get("data_dir")
    session = meta("b").get("session_id")
    hook_srcs = sorted({e["src"] for e in hooks("b") if e["env"].get("SQ_DATA_DIR") == data_dir})
    hook_missing = sorted({e["src"] for e in hooks("b") if e["env"].get("SQ_DATA_DIR") != data_dir})
    servers = {}
    for name in ("sqmain", "sqmem", "sqshared"):
        envs = [s["env"] for s in starts("b", name)]
        servers[name] = {
            "SQ_DATA_DIR": all(e.get("SQ_DATA_DIR") == data_dir for e in envs) and bool(envs),
            "CLAUDE_CODE_SESSION_ID": all(e.get("CLAUDE_CODE_SESSION_ID") == session for e in envs) and bool(envs),
            "CLAUDE_CODE_AGENT": sorted({str(e.get("CLAUDE_CODE_AGENT")) for e in envs}),
        }
    hook_native = sorted({e["env"].get("CLAUDE_CODE_SESSION_ID") == session for e in hooks("b")})
    call_ids = {
        c["params"].get("_meta", {}).get("claudecode/toolUseId")
        for c in mcp("b")
        if c.get("event") == "tools/call" and c.get("server") == "sqmem"
    }
    hook_ids = {
        ev(e, "tool_use_id")
        for e in hooks("b")
        if ev(e, "hook_event_name") == "PreToolUse" and ev(e, "tool_name") == "mcp__sqmem__ping"
    }
    meta_keys = sorted(
        {k for c in mcp("b") if c.get("event") == "tools/call" for k in (c["params"].get("_meta") or {})}
    )
    passed = bool(hook_srcs) and not hook_missing and all(v["SQ_DATA_DIR"] for v in servers.values())
    emit(
        "S9",
        passed,
        f"SQ_DATA_DIR reached hook sources={hook_srcs} (missing in {hook_missing or 'none'}); MCP servers {servers}; "
        f"CLAUDE_CODE_SESSION_ID==session_id in all hooks={hook_native}; tools/call _meta keys={meta_keys or 'none'}; "
        f"_meta claudecode/toolUseId == PreToolUse tool_use_id for sqmem call: "
        f"{bool(call_ids) and call_ids == hook_ids}",
    )


def s10() -> None:
    entries = hooks("b")
    dashed = VERSION.replace(".", "-")
    env_hits = sorted(
        {f"{k}={v}" for e in entries for k, v in e["env"].items() if VERSION in str(v) or dashed in str(v)}
    )
    ancestor = sorted({a for e in entries for a in e.get("ancestors", []) if VERSION in a})
    transcript_versions = sorted({str(e.get("transcript_version")) for e in entries if e.get("transcript_version")})
    client = sorted(
        {
            str(e["params"].get("clientInfo", {}).get("version"))
            for e in mcp("b")
            if e.get("event") == "initialize" and e["params"].get("clientInfo")
        }
    )
    passed = bool(env_hits) or bool(ancestor) or VERSION in transcript_versions
    emit(
        "S10",
        passed,
        f"claude --version={VERSION}; hook env values containing the version={env_hits or 'none'}; "
        f"hook parent-process exe paths with version={[tilde(a) for a in ancestor] or 'none'}; "
        f"transcript 'version' field read by hook={transcript_versions or 'none'}; "
        f"MCP initialize clientInfo.version={client}",
    )


def s11() -> None:
    init = init_event("d")
    servers = [s.get("name", "") for s in init.get("mcp_servers", [])]
    sq_servers = [s for s in servers if s.startswith("sq")]
    agents = init.get("agents", [])
    sq_agents = [a for a in agents if str(a).startswith("sq-")]
    before = meta("d").get("b_log_lines_before")
    after = sum(len(p.read_text().splitlines()) for p in (SPIKE / "b" / "logs").glob("*.jsonl"))
    own = len(hooks("d")) + len(mcp("d"))
    passed = (
        meta("d").get("exit") == 0 and bool(init) and not sq_servers and not sq_agents and before == after and not own
    )
    emit(
        "S11",
        passed,
        f"plain `claude -p` (default setting sources, no --agents) in run-B work dir: exit={meta('d').get('exit')}; "
        f"init mcp_servers sq*={sq_servers or 'none'} (of {len(servers)} servers); agents sq-*={sq_agents or 'none'} "
        f"(of {len(agents)} agents); run-B hook/MCP log lines before/after={before}/{after}; own log entries={own}",
    )


def main() -> int:
    question = sys.argv[1].lower()
    checks = {f"s{i}": globals()[f"s{i}"] for i in range(1, 12)}
    try:
        checks[question]()
    except Exception as error:  # the script must print a line per question even on broken evidence
        emit(question.upper(), False, f"check error: {type(error).__name__}: {error}")
    return 0


if __name__ == "__main__":
    os.umask(0o077)
    sys.exit(main())
