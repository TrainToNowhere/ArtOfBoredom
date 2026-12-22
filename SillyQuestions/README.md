# Silly Questions

A local, question-indexed learning memory for Claude Code. A Python daemon keeps notes in SQLite
(with `sqlite-vec` for vector search), serves them through an MCP server and surfaces hints via hooks.
See `2026-12-22-silly-questions-memory-design.md` for the design.

Status: stage 1 in progress. Store, write service, events, capture, retrieval, daemon, MCP adapter, hooks and the
evaluation task set exist; agent profiles, installation and the evaluation harness do not yet.

## Modules

All under `src/silly_questions/`:

- `config` – settings from the environment (see "Configuration").
- `store` – SQLite schema (main store plus quarantine schema `q` in a separate file), FTS5 tables, `sqlite-vec`
  tables, migrations. Knowledge rows (answers, hypotheses, lessons) cannot be deleted or replaced; protocol and events
  are append-only.
- `write` – `WriteService`, the only write path. Every write needs an actor, an occasion and a justification and is
  logged in `protocol`; unverified or untrusted answers go to quarantine; answers are invalidated, never overwritten.
- `events` – `EventRecorder` (retrieval, hint, feedback and confirmation events) and `Statistics` (per-item counts,
  Wilson lower bound, repetition rate).
- `capture` – incremental, offset-based copy of Claude Code transcripts into `raw_capture`, with secret redaction at
  capture time; if redaction fails nothing is written. Known limits: secrets in formats other than the listed kinds
  (see `capture/redaction.py`) are not redacted.
- `retrieval` – stage 1 candidates (exact alias, FTS5, vector KNN, hard filters), stage 2 ranking (reranker plus
  verification, trust, proven usefulness, recency for volatile questions, category overlap, exploration slots), the
  hint text and the glossary lookup. Weights are uncalibrated initial estimates.
- `daemon` – the memory service (see "Memory daemon").
- `mcp_adapter` – the stdio MCP server for the `memory` subagent (see "MCP adapter").
- `hooks` – the Claude Code hook commands (see "Hooks").
- `eval` – the evaluation task loader and checker runner (see "Evaluation task set").

## Setup

```sh
make setup   # uv sync (installs torch and sentence-transformers; the first run downloads a lot)
```

## Commands

Run `make help` for the list. Current targets:

- `make setup` – install dependencies
- `make lint` – `ruff check` + `ruff format --check`
- `make beautify` – auto-fix style
- `make typecheck` – `mypy --strict src`
- `make test` – fast tests (`-m "not slow and not e2e"`)
- `make coverage` – same selection, 100 % branch coverage required (subprocesses are measured)
- `make all` – lint, typecheck, coverage
- `make daemon-start` / `daemon-stop` / `daemon-status` – background memory daemon (see "Memory daemon")

## Configuration

Environment only (no config file):

| Variable | Default |
|---|---|
| `SQ_DATA_DIR` | `$HOME/.local/share/silly-questions` |
| `SQ_EMBEDDING_MODEL` | `BAAI/bge-m3` |
| `SQ_RERANKER_MODEL` | `BAAI/bge-reranker-v2-m3` |
| `SQ_DEVICE` | `auto` |
| `SQ_VECTOR_DIM` | `1024` |
| `SQ_RUN_KIND` | `real` (`evaluation` for evaluation daemons; anything else is an error) |

Database, socket, backup and log paths derive from the data directory.

## Claude Code integration checks

`bash tools/spike/check_claude_code.sh` verifies the Claude Code behaviour the integration relies on (agent
frontmatter hooks and MCP servers, `agent_type`/`agent_id` in hooks, Stop blocking, transcripts, headless flags,
isolation of plain sessions). It runs 5 cheap headless `claude -p --model haiku` sessions in a temporary directory,
prints one `S<n> PASS|FAIL <evidence>` line per question and never writes to `~/.claude` (Claude Code itself stores
the sessions' transcripts there). `SQ_SPIKE_KEEP=1` keeps the logs. Not part of `make all`, because it spends quota.

## Deviations from team guidelines

Checked against the Confluence pages "Makefiles für Lokale Entwicklung & Testing", "Clean Code", "Testing-Standards"
and "Coding Richtlinien" (space F42). The pages were read via the semantic search index (excerpts, not the full
pages), so rules not surfaced there may be missing. The guidelines target PHP work projects.

- **No Docker / no `make php-up`**: the Makefiles page makes `make <target>` the single entry point and runs
  everything in containers. This project is a local Python tool that needs the local GPU, a daemon socket and
  `~/.local/share`; `make` targets run `uv` on the host. Reason: containerising would complicate GPU and socket access.
- **Python tooling instead of PHP tooling**: `ruff` (instead of phpcs/PSR-12 `make sniff` and phpcbf `make beautify`),
  `mypy --strict` (instead of phpstan level 9 in `make analyze`), `pytest` (instead of phpunit `make unit-test`).
  Target names follow Python conventions (`lint`, `typecheck`, `test`) instead of the prescribed names
  (`sniff`, `analyze`, `unit-test`).
- **No `make rector`, no `make deptrac`, no magic-number check**: `make analyze` on the guideline page runs phpmnd,
  phpstan and deptrac. There is no Python equivalent set up for rector, deptrac or phpmnd (ruff `PLR2004` is not
  enabled).
- **Single `Makefile`**: the guideline splits the build into `Makefile`, `Makefile.tools`, `Makefile.local` and
  `Makefile.tests` via `include`. With 8 targets one file is enough. `make all` also differs: no `system-up`,
  `install` or integration/system-test steps.
- **Test layout and types**: `tests/unit/` (as in Testing-Standards), `tests/integration/` (real SQLite files and a real
  daemon on a temporary socket, with fake models) plus `slow` and `e2e` pytest markers instead of `tests/system/`; `#[CoversClass]` has no pytest equivalent. Testing-Standards
  requires mocks only (no real DB/filesystem) in unit tests; this project uses real SQLite files in fast tests
  (integration tests). The 100 % rule is kept (`make coverage`, with branch coverage), but `models_st.py` (real model
  loading, covered by slow tests) and `__main__.py` are omitted from measurement.
- **No hexagon / PHP-DI / Deptrac**: Coding Richtlinien prescribes `domain/application/infrastructure`, ports as
  interfaces, PHP-DI with constructor injection only and Deptrac for layer validation. This project uses a flat
  package, no DI container and plain constructor injection where needed (later tasks). Reason: small single-purpose
  tool.

## Model selection

- Embedding `BAAI/bge-m3` (1024 dim) + reranker `BAAI/bge-reranker-v2-m3`, chosen by `benchmarks/models/run_benchmark.py` (`make benchmark`).
- Selection rule, metric definitions, all candidates and numbers: `benchmarks/models/RESULTS.md`; chosen values: `benchmarks/models/selection.json` (config defaults must match, enforced by a unit test).
- Gate: recall@5 de→en ≥ 0.8, p95 embed ≤ 100 ms, p95 rerank of 50 docs ≤ 300 ms. Met on GPU only; on CPU the reranker needs seconds.
- Models are loaded via sentence-transformers without `trust_remote_code`; `silly_questions.retrieval.fakes` provides deterministic test doubles.

## Memory daemon

`python -m silly_questions.daemon` (`make daemon-start`) loads the embedding and reranker model once and serves hooks and
the MCP adapter. It owns the SQLite store: socket clients are handled concurrently, but every operation runs on one
worker thread in arrival order (single writer). `make daemon-stop` sends SIGTERM (backup, clean shutdown, socket and pid
file removed); `make daemon-status` checks `daemon.pid`. Autostart is not set up yet (a systemd user unit is stage 2).

- **Files** (in `SQ_DATA_DIR`, directory `0700`, socket `0600`): `daemon.sock`, `daemon.pid`, `daemon.out` (stdout and
  stderr of `make daemon-start`), `silly-questions.log`, `backups/`. Logs contain op names, ids, timings and error classes,
  never memory content, prompts or raw captures.
- **Start refusal**: a second daemon on the same socket, or an embedder whose `dim` differs from `SQ_VECTOR_DIM`. A stale
  socket file (no listener) is replaced; a non-socket file at the path is never deleted.
- **Run kind**: the daemon stamps every event and every write (protocol, cases, raw captures) with `SQ_RUN_KIND`; a
  `run_kind` sent by a client is ignored, so an evaluation daemon cannot write real statistics.
- **Backups**: daily and on shutdown, `backups/memory-<UTC timestamp>.db` and `quarantine-<same timestamp>.db`
  (SQLite backup API), the newest `Settings.backup_keep` (default 7) of each kind are kept; not configurable via the environment.
- **Protocol**: newline-delimited JSON over the Unix socket. Request `{"op", "args", "ctx"}`; response
  `{"ok": true, "result"}` or `{"ok": false, "error": {"code", "message"}}`. Codes: `invalid` (bad JSON, line over 1 MiB,
  unknown op, unknown/missing/mistyped args or ctx keys), `rejected` (`WriteRejected`), `unavailable`, `internal`
  (message is the exception class name only). One connection may send several requests.
- **Client**: `silly_questions.daemon.client.DaemonClient(socket_path, timeout_s).call(op, args, ctx)` raises
  `DaemonUnavailable` (socket missing, refused, timeout) or `DaemonError` (`code`, `message`).
- **Operations**: `health`, `register_session`, `hint`, `capture`, `report_tool_call`, `report_due`, `search`, `get`,
  `get_raw_evidence`, `lookup_terms`, `create_source`, `create_question`, `map_alias`, `record_answer`, `record_case`,
  `record_hypothesis`, `propose_term`, `record_usage_feedback`. Write operations take the `WriteService` keyword
  arguments as `args` (datetimes as ISO strings, `decomposition` as a list of objects) and a `WriteContext` as `ctx`;
  the new question, alias and case are indexed, a new case is assigned to a similar task family, and a `logic` or
  `human` answer records a `confirmed` event. `hint` returns `null` (and records `hint_silent` with reason `timeout`)
  when computing took longer than `hint_timeout_s`.
- **Session stamping**: `report_tool_call` keeps the last 1000 hook reports in memory (not persisted). A write whose `ctx`
  has `tool_use_id` takes `session_id` and `agent_type` from the `pre` report with that id; without `tool_use_id` and
  `session_id` the latest `pre` report for that tool within 10 s is used (best effort). `report_due` answers `true`
  once after memory use without a following `record_case` and sets `session.reminder_issued_at`.
- **Transcript path**: `capture` accepts only absolute paths ending in `.jsonl`.

## MCP adapter

`python -m silly_questions.mcp_adapter` is the stdio MCP server `silly_questions` (tools appear in Claude Code as
`mcp__silly_questions__<tool>`). It forwards every tool call 1:1 to a daemon operation, with a new daemon connection
per call (timeout 10 s).

- **Tools (stage 1)**: read `search`, `get`, `get_raw_evidence`, `lookup_terms`; write `map_alias`, `create_question`,
  `create_source`, `record_case`, `record_hypothesis`, `record_answer`, `propose_term`; event `record_usage_feedback`.
  Write tools require `occasion` and `justification`; `record_answer` and `record_hypothesis` also require `evidence`.
  Enum arguments are typed, so invalid values are rejected before they reach the daemon.
- **Actor**: `SQ_ACTOR` (`memory` or `curator`). Without a valid actor, write tools return an error; read tools work.
  Tool arguments can never set the actor.
- **Session correlation**: the adapter forwards Claude Code's `_meta["claudecode/toolUseId"]` as `ctx.tool_use_id`
  (joined in the daemon with the PreToolUse report) and `CLAUDE_CODE_SESSION_ID` as the fallback session. Both are
  undocumented Claude Code internals; a missing value never breaks a call. Read operations carry only the fallback
  session.
- **Errors**: daemon down → tool error containing `memory service unavailable`; daemon error → `<code>: <message>`.
- Built on `mcp` 2.4.0 (`mcp.server.mcpserver.MCPServer`).

## Hooks

`python -m silly_questions.hooks.<name>` with `<name>` one of `session_start`, `user_prompt_submit`, `pre_tool_use`,
`post_tool_use`, `stop`. Each reads the hook JSON from stdin, calls the daemon and always exits 0; if the session is out
of scope, the daemon is down or anything fails, it prints nothing. Diagnostics go to `silly-questions.log` (event,
error class, timing; never prompts, messages or tool inputs). Cold start is about 25 ms (no model imports).

- **Scope**: only sessions whose hook input has `agent_type` `reasoner` or `memory`; a plain `claude` session is ignored.
- `session_start` registers the session with the Claude Code version parsed from `AI_AGENT` (`unknown` otherwise).
- `user_prompt_submit` (reasoner only) captures the transcript, then asks for a hint and injects it as
  `additionalContext`; bounded by `hint_timeout_s` + 0.5 s.
- `pre_tool_use` / `post_tool_use` report memory MCP tool calls and `Agent` calls to the `memory` subagent
  (`tool_use_id`, `agent_id`, `subagent_type`); no output, never blocks a tool.
- `stop` captures the transcript and the last assistant message; if memory was used since the last recorded case, it
  blocks once with a reminder to report the outcome to the `memory` subagent.
- Registering the hooks in Claude Code is not done yet (agent profiles and installation are a later task).

## Evaluation task set

`eval/` holds the 24 evaluation tasks used for the go/no-go checkpoint: 16 logic-checkable tasks in 8
original/variant pairs (5 pairs cross-language DE↔EN), 4 human-checkable and 4 not checkable tasks.

- `eval/tasks/<id>.yaml` – prompt, language, domain, verifiability, family, `variant_of`, notes.
- `eval/workspaces/<id>/` – the starting folder for a run. The shared knowledge of a pair lives in the workspace
  documentation (`.md` files): originals reveal the pitfall through visible tests or a reference number, variants do not.
- `eval/solutions/<id>/` – reference solutions; `eval/checkers/<id>.py` – deterministic checkers for logic tasks. Checkers
  read reference data from themselves or the untouched original workspace, so edits in the agent's workspace do not help.
- `silly_questions.eval.tasks`: `load_tasks`, `prepare_workspace`, `run_checker` (any checker exception counts as a
  failure). Tests in `tests/unit/eval/` check that each reference solution passes and that a naive solution without the
  shared knowledge fails.
- Running the evaluation (arms A/B/C) is not implemented yet.
