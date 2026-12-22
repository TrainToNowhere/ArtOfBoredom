#!/usr/bin/env bash
# Claude Code integration spike (Silly Questions, task 2).
#
# Answers S1-S11 of .claude/specs/2026-12-22-claude-code-findings.md by running a few cheap headless
# `claude -p` sessions in throw-away directories and printing one line per question:
#   S<n> PASS|FAIL <evidence>
# PASS = the behaviour the integration needs was observed. The script exits 0 when it ran,
# independent of the answers.
#
# Safety: all fixtures live in a `mktemp -d` directory used as cwd plus CLI flags. The script never
# writes to ~/.claude (Claude Code itself stores the transcripts of these sessions under
# ~/.claude/projects/<temp-dir-slug>/ and records the temp dirs in ~/.claude.json). No
# --dangerously-skip-permissions: runs use --permission-mode dontAsk and --allowedTools with exactly
# the tools each run needs. Variables inherited from an enclosing Claude Code session (CLAUDE*,
# AI_AGENT) are removed so every run starts like one launched from a plain terminal.
#
# Cost: 5 headless runs on the `haiku` model, each capped with --max-budget-usd.
#
# Usage: bash tools/spike/check_claude_code.sh                  # temp dir removed at the end
#        SQ_SPIKE_KEEP=1 bash tools/spike/check_claude_code.sh   # keep logs for inspection
#        SQ_SPIKE_ONLY="s6 s7" bash tools/spike/check_claude_code.sh   # print only these checks

set -uo pipefail
export PYTHONDONTWRITEBYTECODE=1

FIXTURES="$(cd "$(dirname "${BASH_SOURCE[0]}")/fixtures" && pwd)"
MODEL="${SQ_SPIKE_MODEL:-haiku}"
BUDGET="${SQ_SPIKE_BUDGET_USD:-1}"
TIMEOUT="${SQ_SPIKE_TIMEOUT_S:-600}"
SPIKE="$(mktemp -d -t sq-spike.XXXXXX)" || exit 1
[[ -d "$SPIKE" && "$SPIKE" == */sq-spike.* ]] || exit 1
VERSION="$(claude --version | awk '{print $1}')"

# `env -u` arguments for every inherited CLAUDE* / AI_AGENT variable (names only, values never read).
CLEAN_ENV=()
while IFS= read -r name; do
    CLEAN_ENV+=(-u "$name")
done < <(compgen -e | grep -E '^(CLAUDE|AI_AGENT)' || true)

cleanup() {
    [[ -n "$SPIKE" && "$SPIKE" == */sq-spike.* ]] || return 0
    # Stop stub MCP servers / hooks this script may have left behind (matched by the temp dir path).
    pkill -f -- "$SPIKE/" 2>/dev/null || true
    if [[ "${SQ_SPIKE_KEEP:-0}" != "1" ]]; then
        rm -rf -- "$SPIKE"
    else
        echo "# logs kept in $SPIKE" >&2
    fi
}
trap cleanup EXIT

write_meta() { # run key=value...
    local run="$1"
    shift
    python3 - "$SPIKE/$run/meta.json" "$@" <<'PY'
import json, sys
path, pairs = sys.argv[1], sys.argv[2:]
data = {}
for pair in pairs:
    key, value = pair.split("=", 1)
    data[key] = int(value) if value.lstrip("-").isdigit() else value
json.dump(data, open(path, "w"))
PY
}

# claude_in <cwd> <out> <err> [VAR=value...] -- <claude args...>
claude_in() {
    local cwd="$1" out="$2" err="$3" assignments=()
    shift 3
    while [[ "$1" != "--" ]]; do
        assignments+=("$1")
        shift
    done
    shift
    (cd "$cwd" && env "${CLEAN_ENV[@]}" "${assignments[@]}" timeout "$TIMEOUT" claude "$@" >"$out" 2>"$err")
}

# --- runs -----------------------------------------------------------------------------------------

# Run A: agent defined as a project file (.claude/agents/) with frontmatter hooks and an inline MCP
# server, in a folder that was never trusted (every mktemp dir), started headless.
run_project_agent() {
    local run="$SPIKE/a"
    python3 "$FIXTURES/make_config.py" project-agent "$run"
    claude_in "$run/work" "$run/logs/out.jsonl" "$run/logs/stderr.txt" SQ_DATA_DIR="$run/data" -- \
        -p --model "$MODEL" --agent sq-reasoner --setting-sources project --permission-mode dontAsk \
        --output-format stream-json --verbose --no-session-persistence --max-budget-usd "$BUDGET" \
        --debug-file "$run/logs/debug.log" "Reply with OK."
    write_meta a "exit=$?"
}

# Runs B and E: reasoner + memory subagent defined with inline --agents JSON (the form interactive
# sessions accept), session-level MCP server via --strict-mcp-config --mcp-config, session hooks via
# --settings. E differs only in the memory subagent's tools (ToolSearch added) and has no Stop block.
run_agents() { # <run-name> <scenario>
    local name="$1" run="$SPIKE/$1" sid
    sid="$(python3 -c 'import uuid; print(uuid.uuid4())')"
    python3 "$FIXTURES/make_config.py" "$2" "$run"
    claude_in "$run/work" "$run/logs/out.jsonl" "$run/logs/stderr.txt" \
        SQ_DATA_DIR="$run/data" SQ_SESSION_ID="$sid" -- \
        -p --model "$MODEL" --session-id "$sid" --agents "$(cat "$run/cfg/agents.json")" --agent sq-reasoner \
        --strict-mcp-config --mcp-config "$run/cfg/mcp-shared.json" --settings "$run/cfg/settings.json" \
        --setting-sources "" --permission-mode dontAsk \
        --allowedTools "Agent ToolSearch mcp__sqmain__ping mcp__sqmem__ping mcp__sqshared__ping" \
        --output-format stream-json --verbose --max-budget-usd "$BUDGET" "Start."
    write_meta "$name" "exit=$?" "session_id=$sid" "data_dir=$run/data" "setting_sources="
}

# Run C: arm-A shape (no memory): --agents file, no MCP, no hooks, in a folder that DOES contain a
# project .mcp.json and project hooks, to show they can be switched off per run.
run_switch_off() {
    local run="$SPIKE/c" sources="" code=1
    python3 "$FIXTURES/make_config.py" switch-off "$run"
    for sources in "" "local"; do
        claude_in "$run/work" "$run/logs/out.json" "$run/logs/stderr.txt" -- \
            -p --model "$MODEL" --agents "$run/cfg/agents-plain.json" --agent sq-plain \
            --strict-mcp-config --setting-sources "$sources" --permission-mode dontAsk \
            --output-format json --max-budget-usd "$BUDGET" "Reply with OK."
        code=$?
        # Fall back to `local` only if the empty value is rejected as an argument error.
        if [[ $code -eq 0 ]] || ! grep -qi "setting" "$run/logs/stderr.txt"; then
            break
        fi
    done
    write_meta c "exit=$code" "setting_sources=$sources"
}

# Run D: plain session (no --agent, no --agents, default setting sources) in run B's work dir.
run_plain() {
    local run="$SPIKE/d" before
    python3 "$FIXTURES/make_config.py" plain "$run"
    before="$(cat "$SPIKE"/b/logs/*.jsonl 2>/dev/null | wc -l)"
    claude_in "$SPIKE/b/work" "$run/logs/out.jsonl" "$run/logs/stderr.txt" -- \
        -p --model "$MODEL" --permission-mode dontAsk --output-format stream-json --verbose \
        --max-budget-usd "$BUDGET" "Reply with OK."
    write_meta d "exit=$?" "b_log_lines_before=$before"
}

# --- checks (one per question) --------------------------------------------------------------------

check() { python3 "$FIXTURES/checks.py" "$1" "$SPIKE" "$VERSION"; }
check_s1() { check s1; }   # agent frontmatter hooks fire for `--agent` main session
check_s2() { check s2; }   # agent frontmatter mcpServers (+env) start, main session and subagent
check_s3() { check s3; }   # agent_type / agent_id in hook inputs
check_s4() { check s4; }   # main agent disallows mcp__x__*, subagent keeps them; spawn tool name
check_s5() { check s5; }   # alwaysLoad: subagent uses the MCP tool without ToolSearch
check_s6() { check s6; }   # Stop block continues the turn; stop_hook_active; last_assistant_message
check_s7() { check s7; }   # subagent transcript location; result in main transcript
check_s8() { check s8; }   # headless json output, cost fields, per-run MCP/hook switching
check_s9() { check s9; }   # env reaches hooks and MCP servers; session id for MCP servers
check_s10() { check s10; } # Claude Code version available to hooks without spawning claude
check_s11() { check s11; } # plain session untouched

main() {
    echo "# Claude Code $VERSION, model $MODEL, spike dir $SPIKE, removed inherited vars: $((${#CLEAN_ENV[@]} / 2))"
    run_project_agent
    run_agents b agents
    run_agents e agents-toolsearch
    run_switch_off
    run_plain
    local q
    for q in s1 s2 s3 s4 s5 s6 s7 s8 s9 s10 s11; do
        if [[ -z "${SQ_SPIKE_ONLY:-}" || " ${SQ_SPIKE_ONLY} " == *" $q "* ]]; then
            "check_$q"
        fi
    done
    return 0
}

main
exit 0
