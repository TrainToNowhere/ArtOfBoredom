# turns

Drive AI request turns against any OpenAI-compatible endpoint, with the context
window treated as a measured resource instead of a surprise.

No dependencies beyond the Python standard library (3.11+; developed on 3.14).

```
make run                     # chat with the local model on 127.0.0.1:8000
make once MSG='summarize this'   # one prompt, one answer
make auto MSG='read README.md and list open questions' AUTO_TURNS=10
make doctor                  # endpoint, model, key, budget
make context                 # the numbers the runtime manages
make tools                   # what the model may call
make test                    # unit tests, no network
```

The full Makefile reference (German): [`../MAKEFILE.md`](../MAKEFILE.md).

`make` alone prints help. Direct use works too:

```
python3 -m turns chat --context-window 65536 --model qwen3.6-colibri
python3 -m turns once --provider openrouter --model <id> "hello"
```

## What happens on every turn

1. The user message is appended and written to the session file.
2. The runtime renders the exact prompt that would be sent: base system prompt,
   compaction summary, live messages, and tool schemas.
3. It estimates the token count, multiplies by the calibration learned from the
   provider's last `usage` numbers, and compares it with the usable budget
   (`context_window - reserve_output`).
4. A one-line context report is appended to the system prompt. Above the
   watermarks the report turns into an instruction.
5. If the window is at `compact_at` or above, older turns are folded into a
   summary before the request, never in the middle of one.
6. The request is sent (streaming by default), `usage` is fed back into the
   calibration, and tool calls are executed and appended as `role=tool`
   messages until the model answers without tool calls.

### The report the model sees

```
Context: 42% used (~12.1k of 28.7k usable tokens); ~16.6k tokens of room remain.
The runtime is managing the window for you.
```

At 60% it adds "plan your remaining steps"; at 80% "wrap up, avoid large tool
outputs"; at 90% "the runtime is compacting older turns now". The tool
`context_status` lets the model ask for the same numbers at any time.

## Autonomous turns

`turns auto` (or `make auto`) runs the model without a human between turns. The
initial goal is turn 1; every further turn is the configured continuation
message as a new user message. The run ends when:

- the model emits the stop line by itself (`DONE` by default, configurable with
  `--until` / `DONE`; an empty marker disables this check), or
- the turn budget is spent (`--turns` / `AUTO_TURNS`, default 10; the initial
  goal counts as one turn), or
- the model returns nothing, the request fails, or you press Ctrl-C.

The stop line only counts as a whole line, after stripping markdown wrappers
and trailing punctuation, so prose mentioning "done" does not end the run.

```
make auto MSG='Read README.md, then list unresolved questions in your reply.' \
  AUTO_TURNS=15 DONE=STOP CONTINUE='Continue the task. Reply STOP when finished.'
```

`AUTO_TURNS` is not the same as `TOOL_ROUNDS`: a tool round is one tool-call
cycle inside a single model request; an autonomous turn is a complete request
plus all its tool rounds. The context manager runs unchanged, so a long
autonomous run compacts and calibrates exactly like a chat. Each turn and the
stop reason are recorded in the session (`auto_start`, `auto_turn`,
`auto_end`). Built-in tools are read-only: a run can read, search,
calculate, and report, but not edit files. Add a write tool via `TOOLS_FILE` if the
run must change something.

### Sizes are estimates, calibrated

Without a model-specific tokenizer, `turns` estimates ~4 ASCII characters per
token, 1.2 tokens per non-ASCII character, plus per-message and per-tool-call
overhead. Every provider reply carries real prompt tokens; the runtime keeps an
EMA of `actual / estimated` (clamped to 0.5–3.0) and applies it to all later
measurements. `/context` shows the current ratio.

### Compaction rules

- The base system prompt and the summary are pinned; live turns are droppable.
- The last `keep_recent` messages, and always the last user message, stay.
- A cut never separates an assistant's `tool_calls` from the `role=tool`
  results that answer them.
- Old turns are summarized by the same model with `temperature=0.2` and a small
  output budget. If that call fails, a deterministic local summary is written
  instead (`(Local summary — the model summarizer was unavailable.)`).
- If one huge message (for example a giant user paste) cannot be dropped, its
  text is halved as a last resort and marked `[…truncated by runtime…]`.
- Each compaction is recorded in the session with before/after token counts.

## Function calling

Tools are declared as JSON schemas and executed in-process. Arguments are
validated against the schema before the handler runs; unknown tools, bad JSON,
missing/extra arguments, and exceptions all come back as `ERROR: …` tool
results, so the model can correct itself instead of the turn dying.

Built-ins, sandboxed to `--workspace`:

| Tool | Does |
| --- | --- |
| `now` | local time, unix timestamp, timezone |
| `calc` | arithmetic via an AST whitelist (no `eval`) |
| `read_file` | UTF-8 text inside the workspace; refuses dotfiles, `.env`, keys, binaries |
| `list_dir` | one directory level, hidden/private entries omitted |
| `search` | regex over text files, `path:line:` results, capped |
| `context_status` | tokens used/free/fraction/level, summary state |

Every output is capped (`max_tokens` per tool, default ~1.5k) with an explicit
marker, and at most `tool_rounds` (default 8) rounds are executed per user turn.

Add your own by pointing `TOOLS_FILE` / `TURNS_TOOLS_FILE` at a Python file:

```python
from turns.tools import Tool

def register(registry):
    registry.add(Tool(
        name="wordcount",
        description="Count words in the workspace",
        parameters={"type": "object", "properties": {
            "path": {"type": "string"}}},
        handler=lambda path: str(len((registry.workspace / path).read_text().split())),
    ))
```

`TOOLS = [Tool(...), ...]` is accepted as well. Custom tools run with the app's
permissions; the built-in sandbox does not apply to them.

## Configuration

Every setting exists as a `TURNS_*` environment variable, a CLI flag, and a
Make variable. CLI beats environment; the Makefile exports its variables.

| Make | Environment | Default |
| --- | --- | --- |
| `PROVIDER` | `TURNS_PROVIDER` | `local` (`local`, `openrouter`, `openai`, `custom`) |
| `BASE_URL` | `TURNS_BASE_URL` | provider preset |
| `API_KEY` | `TURNS_API_KEY` | provider key variable (`OPENROUTER_API_KEY`, …) |
| `MODEL` | `TURNS_MODEL` | empty → first model from `/v1/models` |
| `CONTEXT_WINDOW` | `TURNS_CONTEXT_WINDOW` | `32768` |
| `RESERVE_OUTPUT` | `TURNS_RESERVE_OUTPUT` | `window/8`, clamped to 512–4096 |
| `NOTIFY_AT` / `WARN_AT` / `COMPACT_AT` | `TURNS_NOTIFY_AT` / … | `0.60` / `0.80` / `0.90` |
| `KEEP_RECENT` | `TURNS_KEEP_RECENT` | `8` |
| `SUMMARY_TOKENS` | `TURNS_SUMMARY_TOKENS` | `768` |
| `TEMPERATURE` | `TURNS_TEMPERATURE` | `0.7` |
| `MAX_TOKENS` | `TURNS_MAX_TOKENS` | `RESERVE_OUTPUT` |
| `TIMEOUT` / `RETRIES` | `TURNS_TIMEOUT` / `TURNS_RETRIES` | `300` / `3` |
| `STREAM` | `TURNS_STREAM` | `1` |
| `TOOLS` / `TOOL_ROUNDS` | `TURNS_TOOLS` / `TURNS_TOOL_ROUNDS` | `1` / `8` |
| `TOOLS_FILE` | `TURNS_TOOLS_FILE` | — |
| `WORKSPACE` | `TURNS_WORKSPACE` | `.` |
| `SYSTEM` / `SYSTEM_FILE` | `TURNS_SYSTEM` / `TURNS_SYSTEM_FILE` | built-in prompt |
| `SESSION_DIR` | `TURNS_SESSION_DIR` | `~/.local/state/turns` |
| `AUTO_TURNS` | `TURNS_AUTO_TURNS` | `10` |
| `DONE` | `TURNS_DONE` | `DONE` |
| `CONTINUE` | `TURNS_CONTINUE` | follows the stop line | User-Nachricht zwischen zwei autonomen Turns; der Default setzt `DONE` ein. |
| `QUIET` / `VERBOSE` | `TURNS_QUIET` / `TURNS_VERBOSE` | `0` / `0` |

Examples:

```
make run CONTEXT_WINDOW=65536 RESERVE_OUTPUT=4096
make openrouter MODEL=anthropic/claude-sonnet-4.5 CONTEXT_WINDOW=200000
make run SYSTEM_FILE=SELF.md WORKSPACE=. TOOLS_FILE=my_tools.py
make once MSG='read README.md and list the open questions' RESUME=latest
```

`RESERVE_OUTPUT` is the room kept free for the reply; the model cannot fill it
with prompt. `MAX_TOKENS` defaults to that reserve. `--resume` continues a
recorded session, including its summary and live turns.

## Sessions

JSONL, one event per line, appended as the conversation proceeds:

```
header   id, created, system prompt, model, context window
message  one user/assistant/tool message
compact  snapshot: new summary + the messages that were kept
system   base system prompt replaced
event    usage, tool_call, compaction, truncation, tool_limit, reset
```

Replay applies events in order, so resuming reconstructs the conversation
*after* the last compaction, not before it. Sessions live outside the repository
by default and are never rewritten, only appended.

```
make sessions
make show SESSION=latest LAST=20
```

## Honest limits

- Token counts are estimates, calibrated but not exact; a very unusual
  tokenizer can drift. The calibration ratio is printed so the error is visible.
- Summaries lose detail by design. Anything that must survive should be in the
  current turn or pinned in `SELF.md`-style files, not only in old turns.
- `MAX_TOKENS` and the reserve are advice to the server; a provider that ignores
  the limit can still overflow. The next request will compact before sending.
- The built-in tools are read-only and workspace-bound. They are a floor, not a
  security boundary against hostile local code.
