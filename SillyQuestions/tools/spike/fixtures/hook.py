"""Spike hook: append the hook's stdin JSON plus selected environment facts to a JSONL log.

Usage: hook.py <log_path> <source_tag> [--block-stop-once <marker_dir>]

With --block-stop-once, the first `Stop` event with `stop_hook_active == false` prints
`{"decision": "block", ...}` (the marker directory makes this happen only once per run).
Throw-away fixture for tools/spike/check_claude_code.sh; never used by the real system.
"""

import json
import os
import sys
import time

SENSITIVE = ("TOKEN", "KEY", "SECRET", "AUTH", "PASS", "CREDENTIAL", "COOKIE")
PREFIXES = ("SQ_", "CLAUDE", "MCP", "AI_AGENT")
BLOCK_REASON = "Spike stop-hook test: reply with the single word CONTINUED and nothing else."


def filtered_env() -> dict[str, str]:
    """Return env vars with interesting prefixes; values of sensitive-looking names are masked."""
    env = {}
    for name, value in sorted(os.environ.items()):
        if not name.startswith(PREFIXES):
            continue
        env[name] = "<masked>" if any(word in name for word in SENSITIVE) else value
    return env


def ancestor_exes(limit: int = 8) -> list[str]:
    """Return the executable paths of the parent process chain (Linux /proc)."""
    exes = []
    pid = os.getppid()
    for _ in range(limit):
        if pid <= 1:
            break
        try:
            exes.append(os.readlink(f"/proc/{pid}/exe"))
            with open(f"/proc/{pid}/stat") as stat:
                pid = int(stat.read().rsplit(")", 1)[1].split()[1])
        except OSError:
            break
    return exes


def transcript_version(path: str) -> str | None:
    """Return the last `version` field found in the transcript JSONL, if any."""
    try:
        with open(path) as transcript:
            lines = transcript.readlines()
    except OSError:
        return None
    for line in reversed(lines):
        try:
            version = json.loads(line).get("version")
        except (ValueError, AttributeError):
            continue
        if version:
            return str(version)
    return None


def main() -> int:
    log_path, tag = sys.argv[1], sys.argv[2]
    raw = sys.stdin.read()
    try:
        data = json.loads(raw)
    except ValueError:
        data = {"unparsed": raw}
    entry = {
        "src": tag,
        "t": time.time(),
        "input": data,
        "env": filtered_env(),
        "ancestors": ancestor_exes(),
        "transcript_version": transcript_version(str(data.get("transcript_path", ""))),
    }
    decision = None
    if "--block-stop-once" in sys.argv and data.get("hook_event_name") == "Stop" and not data.get("stop_hook_active"):
        marker = sys.argv[sys.argv.index("--block-stop-once") + 1]
        try:
            os.mkdir(marker)
            decision = {"decision": "block", "reason": BLOCK_REASON}
        except FileExistsError:
            pass
    entry["blocked"] = decision is not None
    with open(log_path, "a") as log:
        log.write(json.dumps(entry) + "\n")
    if decision:
        print(json.dumps(decision))
    return 0


if __name__ == "__main__":
    sys.exit(main())
