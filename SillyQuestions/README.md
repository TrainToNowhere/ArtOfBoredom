# Silly Questions

A learning memory for Claude Code. While Claude Code works on a task, it asks itself questions ("How does this
project count working days?", "Why does this import fail?"). Silly Questions stores the answers it finds under those
questions, together with how they were checked. When a similar task comes up later, the same or similar questions
find that knowledge again, and Claude Code does not have to work it out from scratch.

The whole system is based on one insight: **loose knowledge without a concrete link to its application and benefit
is nothing but empty ballast, and does not help in a solution-oriented process.**
That is why every piece of knowledge here is stored with the question it answers, the task that needed it, how it was
checked and whether it helped later.

## Why

Claude Code forgets everything at the end of a session. What it worked out on the way, such as a project convention,
a quirk of a tool or the real cause of a failing test, is gone. The next similar task repeats the same investigation,
or misses the point because nothing tells it that there is one. `CLAUDE.md` files and notes help only with what
someone thought to write down, and they are not organised by the question they answer.

Silly Questions models how people learn: notice what you do not know, ask, find out, check, remember the answer under
the question, and ask the same question next time.

**Use case:** you work with Claude Code on recurring kinds of tasks in the same projects, tools and conventions, and
want it to remember what it figured out, including in German and English.

**Status:** experiment, stage 1. Whether it pays off is not proven yet. `HYPOTHESIS.md` states the hypothesis and how
it is measured.

## How it works

- You start Claude Code with `sq-reasoner` instead of `claude`. The session runs as the agent `reasoner` with a helper
  agent `memory`. Plain `claude` sessions are not affected.
- Before each of your prompts, a short hint from the memory (at most 5 entries) is added if something matches.
- The reasoner asks the `memory` agent once before it starts a non-trivial task and later when it needs knowledge,
  and reports what it learned when a task is done. The `memory` agent stores it with its evidence; writes that
  contain credentials are rejected.
- A local background service (the daemon) holds the memory in SQLite and runs two local search models. Memory content
  reaches the language model only as part of the Claude Code conversation.

## Requirements

- Linux (developed and tested there), `make`, [uv](https://docs.astral.sh/uv/), Python 3.14 (uv installs it).
- Claude Code (`claude` on `PATH`, logged in). Tested with 2.1.355.
- A GPU is recommended: on CPU a search takes seconds and hints may time out.
- Disk space: the Python environment is about 6 GB (PyTorch); the two search models (`BAAI/bge-m3`,
  `BAAI/bge-reranker-v2-m3`) are downloaded from Hugging Face on the first start.

## Install

In this folder (`SillyQuestions/` in the repository):

```sh
make setup                                              # install the Python environment
ln -s "$PWD/bin/sq-reasoner" ~/.local/bin/sq-reasoner   # optional: put the launcher on PATH
```

## Use

```sh
make daemon-start     # start the memory service; the first start downloads the models
make daemon-status    # wait until it is running
sq-reasoner           # use instead of `claude`, with the same arguments
make stats            # how many subtasks were recorded and how many were needed again
make daemon-stop      # stop the service (writes a backup)
```

- **Data:** `~/.local/share/silly-questions` (change with `SQ_DATA_DIR`; the daemon and `sq-reasoner` must use the
  same one). It holds the memory database, a quarantine database for unconfirmed outside content, daily backups (the
  last 7) and a log. The log never contains memory content or prompts.
- **Without the daemon**, `sq-reasoner` warns and starts Claude Code without memory.
- **Model:** opus by default (`config/reasoner-settings.json`); change it per session, e.g. `sq-reasoner --model
  sonnet`.
- **Your Claude Code settings:** reasoner sessions do not load your user settings in `~/.claude` (with their hooks,
  plugins and permissions) or your MCP servers from the Claude Code configuration, so that nothing interferes with the
  memory. Your git allow and deny rules are copied into `config/reasoner-settings.json`; update that file when you
  change them.
- **Git:** the reasoner may `git add`, `git commit` and `git push` without asking; tags, hard resets and the usual
  spellings of a force push are denied (not all, see "Safety rules"). It follows the `## Git` section of your global
  `CLAUDE.md`, read at every start, so changes there apply to the next session. Without that section it commits and
  pushes only when you ask.
- **Your MCP servers:** list the ones the reasoner may use in `~/.config/silly-questions/mcp.json`, in Claude Code's
  `--mcp-config` format (`{"mcpServers": {"<name>": {"command": "..."}}}`; names only with letters, digits, `_` and
  `-`). Keep the file private (`chmod 600`), entries may hold tokens. A server you add to Claude Code later must be
  added here by hand. claude.ai connectors and plugin servers are not available. Your allow rules are not loaded;
  `config/reasoner-settings.json` allows the read-only tools of atlassian, gitlab, prom, confluence-knowledge and
  monitoring. Every other MCP tool, including all Jira and Confluence write tools, asks for permission; Claude in
  Chrome is the exception (see Browser), so writes made through a web UI do not ask.
- **Browser:** every session starts with Claude in Chrome (`--chrome`); Chrome with the Claude extension must be
  running for it to connect. The reasoner may use every browser tool without asking (clicking, filling forms, running
  JavaScript), in your real Chrome with your sign-ins. Page content it reads lands in the session transcript and so,
  redacted, in the memory captures.
- **Your skills:** the skills in `~/.claude/skills` (or `$CLAUDE_CONFIG_DIR/skills`) are loaded. The reasoner may not
  edit them or `~/.config/silly-questions` with its file tools. With `CLAUDE_CONFIG_DIR` set, the deny rules cover
  the skills only through the link in `~/.config/silly-questions`, not at `$CLAUDE_CONFIG_DIR/skills` itself.
- **Remove:** `make daemon-stop`, then delete the data folder, `~/.config/silly-questions` and the symlink.

**Known limits:** no autostart for the daemon yet. The memory is protected against accidental writes, not against a
determined local process (details under "Memory daemon"). The launcher has been tested headless, not yet in an
interactive session. The evaluation has not been run yet.

---

# Reference

Everything below is the detailed reference for coding agents and maintainers: modules, protocols, rules, tests and
evaluation. `ARCHITECTURE.md` gives an overview with diagrams. `MEMORY-GUIDE.md` explains what is stored, how it is
reused and how the statistics are calculated. The design is in `2026-12-22-silly-questions-memory-design.md`, the
hypothesis in `HYPOTHESIS.md`.

## Modules

All under `src/silly_questions/`:

- `config` – settings from the environment (see "Configuration").
- `store` – SQLite schema (main store plus quarantine schema `q` in a separate file), FTS5 tables, `sqlite-vec`
  tables, migrations. Knowledge rows (answers, hypotheses, lessons) cannot be deleted or replaced; protocol and events
  are append-only. `schema.sql` creates version 1; each later version is one step in `db.py` that the daemon applies
  in place when it opens an older store (version 2: `task_case.follows`, the case a follow-up continues;
  version 3: the solution path in `case_question`, `case_origin`, `case_solution` and `hypothesis.position`; version 4:
  lessons with condition and base rate, their origin cases in `lesson_origin` and the later cases for and against them in
  `lesson_evidence`).
- `write` – `WriteService`, the only write path. Every write needs an actor, an occasion and a justification and is
  logged in `protocol`; an answer goes to quarantine exactly when its source has trust `low` or `unknown` (verification
  does not matter); answers are invalidated, never overwritten. Source trust is bound to the source kind: only
  `own_execution`, `test` and `human` sources may have trust `high` or `medium`; every other kind (`web_page`, `file`,
  `mail`, ...) is accepted only with `low` or `unknown`, so external content cannot bypass the quarantine. Free-text
  fields of every write (and the justification) are checked with the redaction patterns; a match rejects the write
  (`secret in field '<name>' (<kind>)`, never the value) so the memory subagent can rephrase. Not checked: category names
  and the JSON `context_values`, except those of lessons. Single MCP write tools take the occasion `case:<id>` or `session:current`
  (`record_report` sets it per entry); the daemon stamps the real session.
- `events` – `EventRecorder` (retrieval, hint, feedback and confirmation events) and `Statistics` (per-item counts,
  Wilson lower bound, subtasks of real use and how many of them were needed again; see `MEMORY-GUIDE.md`).
- `capture` – incremental, offset-based copy of Claude Code transcripts into `raw_capture`, with secret redaction at
  capture time; if redaction fails nothing is written. Only conversation entries are kept (`user`, `assistant`,
  `system`, `summary`); request dumps, attachments (prompt snapshots, account and organisation context) and
  bookkeeping lines are dropped, the byte range still covers them. The `data` of base64 sources in kept entries
  (screenshots, documents) is replaced by `[OMITTED:<media type>]` (`[OMITTED:base64]` without a media type), since
  images cannot be redacted; only such lines are re-serialized. Already stored captures are not rewritten and may
  still hold base64 data. Known limits: secrets in formats other than the listed kinds (see `capture/redaction.py`)
  are not redacted; plural `…tokens` keys are treated as counts, not secrets.
  Keys ending in `pass`, `pwd`, `auth` or `credential(s)` (e.g. `DB_PASS=`, `X-Api-Key:`) and `mysql -p<password>` are
  redacted; a bare `auth: …` or `credentials: …` in prose is redacted too, `-p<password>` is only recognised after
  `mysql`, `mysqldump` or `mysqladmin`.
- `retrieval` – stage 1 candidates (exact alias, FTS5, vector KNN, hard filters), stage 2 ranking (reranker plus
  verification, trust, proven usefulness, recency for volatile questions, category overlap, exploration slots), the
  hint text and the glossary lookup. The order follows relevance; the other signals only decide between entries of
  similar relevance. A lesson that later cases confirmed or refuted ranks by that standing instead of its verification,
  and the hint leaves refuted ones out. Weights and `QUALITY_GAIN` are uncalibrated initial estimates (gains from 0 to 4 gave the same
  hit rate at limit 10).

  Hit rate of the matching answer within the limit, measured on 2026-12-28 with the real models on a copy of the real
  store (39 active answers, 16 cases), exploration slots included. Question sets 1 and 2 were written independently by
  an LLM that did not see the stored question wording:

  | Ranking and limit | Real store, set 1 / 2 | With 102 verified unrelated answers, set 1 / 2 |
  |---|---|---|
  | old, limit 20 (full texts) | 97 % / 94 % | 77 % / 55 % |
  | old, limit 10 | 78 % / 58 % | 77 % / 55 % |
  | new, limit 8 | 94 % / 85 % | 96 % / 88 % |
  | **new, limit 10 (used by the profiles)** | **95 % / 90 %** | **96 % / 90 %** |
  | new, limit 20 | 100 % / 97 % | 99 % / 99 % |

  Limits of the measurement: each set asks for the same 39 answers in two phrasings, so its 78 questions are not
  independent; for vaguely worded tasks alone, limit 10 reaches 90 % / 82 % on the real store (39 questions each), close
  to the 80 % target; questions without an answer did not occur. Repeat it when the store has grown a lot.
- `daemon` – the memory service (see "Memory daemon").
- `mcp_adapter` – the stdio MCP server for the `memory` subagent (see "MCP adapter").
- `hooks` – the Claude Code hook commands (see "Hooks").
- `launcher` – starts reasoner sessions from the agent profiles in `agents/` (see "Launcher").
- `cli` – `python -m silly_questions.cli {stats,path,checkpoint,quarantine ls}` (see "Checkpoint runbook").
  `path [case]` (`make path CASE=<id>`, default: the latest real case) prints the solution path of a case.
  `quarantine ls` (`make quarantine-ls`) lists the answers in quarantine with question and source, read-only like
  `stats`; the untrusted texts are printed as quoted literals with control characters escaped.
- `eval` – the evaluation task loader and checker runner, and the evaluation harness (see "Evaluation task set" and
  "Evaluation harness").

## Commands

Run `make help` for the list. Current targets:

- `make setup` – install dependencies
- `make lint` – `ruff check` + `ruff format --check`
- `make beautify` – auto-fix style
- `make typecheck` – `mypy --strict src`
- `make test` – fast tests (`-m "not slow and not e2e"`)
- `make test-slow` – tests with the real models (`-m "slow and not e2e"`); on CPU:
  `CUDA_VISIBLE_DEVICES= make test-slow`
- `make coverage` – same selection, 100 % line and branch coverage required (subprocesses are measured). The figure excludes `*/__main__.py` (entry points with signal and umask setup), `retrieval/models_st.py` (the real models) and lines under `if __name__ == "__main__":` (`omit`/`exclude_also` in `pyproject.toml`)
- `make all` – lint, typecheck, coverage
- `make daemon-start` / `daemon-stop` / `daemon-status` – background memory daemon (see "Memory daemon")
- `make eval-calibrate` / `eval-probe` / `eval` – evaluation runs; **spend quota**, need `CONFIRM=1` (see "Evaluation harness")
- `make stats` – real-use subtasks and how many of them were needed again (see "Checkpoint runbook");
  the cases of the automatic system Gambler (category `gambler`) follow separately and do not decide;
  `CATEGORY=<name>` adds the same numbers for the cases with this category and for all others
- `make path CASE=<id>` – solution path of a case (default: the latest): what raised each question, what was
  tried, what solved it and what followed, read-only
- `make quarantine-ls` – answers in quarantine with question and source, read-only
- `make e2e` – end-to-end tests with the real `claude`; **spends quota** (see "Checkpoint runbook")

## Configuration

Environment only (the launcher additionally reads `~/.config/silly-questions/mcp.json`, see "Launcher"):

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

## Model selection

- Embedding `BAAI/bge-m3` (1024 dim) + reranker `BAAI/bge-reranker-v2-m3`, chosen by `benchmarks/models/run_benchmark.py` (`make benchmark`).
- Selection rule, metric definitions, all candidates and numbers: `benchmarks/models/RESULTS.md`; chosen values: `benchmarks/models/selection.json` (config defaults must match, enforced by a unit test).
- Gate: recall@5 de→en ≥ 0.8, p95 embed ≤ 100 ms, p95 rerank of 50 docs ≤ 300 ms. Met on GPU only; on CPU the reranker needs seconds.
- Models are loaded via sentence-transformers without `trust_remote_code`; `silly_questions.retrieval.fakes` provides deterministic test doubles.
- Reranker scores are one sigmoid over the raw logits (`predict` with `activation_fn` set to identity), so they use
  the whole range 0 to 1 (`make test-slow` checks a clear match > 0.9 and an unrelated document < 0.1).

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
  `get_raw_evidence`, `session_evidence`, `lookup_terms`, `map_alias`, `propose_term`, `create_question`,
  `record_report`, `embed`. `embed` returns the vectors of up to 64 texts and stores nothing; Gambler compares its
  questions with it. Write operations except `record_report` take the `WriteService` keyword arguments as `args` and a
  `WriteContext` as `ctx`. `create_question` has no MCP tool; it is kept for the curator of stage 2. If a step after the
  committed write fails (e.g. the GPU runs out of memory while embedding), the write still succeeds: the result is
  `{"id", "warning": "post_write_failed: <steps>"}` instead of the id, the log names op, step and exception class, and a
  `post_write_failed` event (reason = step, payload `op`, `target_id`, `error` class) allows a later repair. `hint`
  returns `null` (and records `hint_silent` with reason `timeout`, and nothing as shown) when computing took longer
  than `hint_timeout_s` or ended after the optional `deadline` argument (epoch seconds, sent by `user_prompt_submit`).
- **`record_report {case, questions?, aliases?, sources?, answers?, hypotheses?, lessons?,
  lesson_evidence?, feedback?}`** (ctx only `actor`,
  `session_id`, `agent_type`, `tool_use_id`): writes a whole report in one transaction through the `WriteService`
  (`write/report.py`), so all its checks and protocol rows apply to every entry.
  - New questions and sources carry a `ref` `new:<name>`; the other entries name them by it, existing ones by id. A
    malformed, duplicate, unknown or unused reference, or one of the wrong kind, is `rejected`. An alias
    alone does not count as using a new question.
  - Every entry except feedback has its own `justification`. The service sets the occasion (`session:current` before
    the case, `case:<id>` after it) and, for answers, hypotheses, lessons and lesson evidence, the evidence: the case
    and their own `raw_capture_ids`, which must be raw captures. The captures of the case do not back its answers.
  - All or nothing: a refused entry discards the report, also in the quarantine; the reason names the place, e.g.
    `answers[1]: secret in field 'content' (...)`.
  - `case.questions` is the solution path: at least one step, numbered from 1 (`step`), each with its `question`, how
    it was `asked` in this case and everything that raised it, at least one origin: `user_input` (the user's words),
    `parent_steps` (all earlier steps whose solutions led to it) and `parent_questions` (questions of the case in
    `follows`). `known_items` are existing
    answers, cases or lessons that solved it. Every answer, hypothesis and lesson names the `step` it belongs to. Otherwise the report
    is `rejected`. `get` on a case returns the path as `decomposition`, with the `solutions` of each step (`new` or
    known before; one in quarantine only by id). A question found by `search` or read with `get` says in
    `quarantined_answers` how many answers wait in quarantine, so that it does not look open.
  - `lessons` are rules: `step`, `condition`, `content` (what is expected then), `context_values`, `base_rate` (between
    0 and 1, how often that happens without the rule), `derived_from?` (earlier cases; the reported case is always an
    origin), `verification` (`self` or `human`), `raw_capture_ids`, `supersedes?`. `lesson_evidence` says what the case
    showed about known lessons: `lesson`, `stance` (`supports` or `contradicts`), `began_at`, `verification` and
    `raw_capture_ids`. The tested situation must have begun after the lesson was recorded, and a case is evidence for a
    lesson at most once and never for a lesson it is an origin of. `logic` and `human` need a raw capture that was
    stored after the situation began (not that the check ran after it), and the same `began_at` has one counted vote
    per lesson. A lesson that repeats a stored rule of the question (same condition, content and context) is refused
    unless it supersedes that rule, or a later version of it, with another base rate, so that no copy hides the old
    evidence. A question answered from an untrusted source in the same report accepts a lesson only with verification
    `human`. Otherwise the report is `rejected`. How the standing is calculated: `MEMORY-GUIDE.md`, section 1. The MCP
    adapter sends both sections only when they are not empty, so that a daemon from before version 4 still accepts all
    other reports.
  - `get` on a lesson returns its standing and counts, `origin_case_ids`, `evidence_cases` (each with its
    `raw_capture_ids`) and `previous_versions` (the replaced versions with their standing, latest first); `get` on a
    question names its `active_answer_ids` and `active_lesson_ids`.
  - `case.follows` is the id of a case of the same run kind that this one continues (a follow-up step of a recorded
    task; otherwise `rejected`); `get` returns it. A follow-up still gets its family by similarity.
  - After the commit the new questions, aliases, lessons and the case are indexed, the case is assigned to a similar
    task family, a `logic` or `human` answer records a `confirmed` event, and the feedback is recorded (steps
    `indexing`, `family`, `capture`, `event`). A failure or an unknown feedback item keeps the writes and gives a
    `warning`, e.g. `post_write_failed: questions[0] indexing, feedback[1] ans_x`.
  - Returns `{"case", "questions": {ref: id}, "sources": {ref: id}, "aliases", "answers": [{"id", "store"}],
    "hypotheses", "lessons"}`. A report with 18 entries takes about 0.1 s with the real models on the GPU (0.7 s for the first).
- **Write authorization** (raises the bar, is not isolation): the socket does not authenticate clients, so `ctx.actor`
  alone proves nothing. A write as any actor except `hook` and `service` (which `WriteService` limits to raw captures
  and family assignment) needs `ctx.tool_use_id` and a `pre` report with that id whose `tool` is
  `mcp__silly_questions__<op>` and whose `agent_type` equals the actor (`memory`, `curator`; so `human` cannot write
  through the socket). Otherwise it is `rejected` with `not authorized: no tool_use_id`, `... no hook report for this
  tool call`, `... the hook report is for another tool` or `... the hook report is from another agent`. A missing
  report is awaited for up to `REPORT_WAIT_S = 0.2` s (the hook reports a few ms before the call; the request is
  re-queued, the worker never blocks). So the reasoner's Bash cannot write as `memory` just by connecting to
  `daemon.sock`. **Limits:** a local process that can reach the socket can still forge a `report_tool_call` before its
  write, or open the database files directly. Real isolation needs Claude Code's Bash sandbox with the data directory
  not writable (planned for later). The check relies on Claude Code's undocumented `_meta["claudecode/toolUseId"]`
  (findings S9): if a Claude Code version stops sending it, every memory write is rejected. A curator agent's hooks
  must report its tool calls (today the hooks are scoped to `reasoner` and `memory`).
- **Session stamping**: `report_tool_call` keeps the last 1000 hook reports in memory (not persisted). A write whose `ctx`
  has `tool_use_id` takes `session_id` and `agent_type` from the `pre` report with that id; without `tool_use_id` and
  `session_id` the latest `pre` report for that tool within 10 s is used (stamping only: such a write is not
  authorized). `report_due` answers `true` (with a `reason`) in two cases. Memory rule: the reasoner consulted the
  memory subagent (the `pre` report of an `Agent(subagent_type=memory)` call) and no case was recorded after that
  consultation started and no reminder was issued since; a case recorded during the call, by a backgrounded subagent or
  in a later report consultation covers it, and the memory subagent's own tool calls never count. Work rule:
  substantial work happened since the last case or reminder: at least `REMINDER_TOOL_CALLS = 5` tool calls or
  `REMINDER_FAILED_RESULTS = 1` failed tool result (user decision D19; starting values, to be checked in the
  evaluation probe). `capture` and
  `session_evidence` count both in the newly captured, redacted transcript block (`count_work`: `tool_use` parts of
  `assistant` entries and `tool_result` parts with `is_error` in `user` entries; subagent sidechains are ignored) and
  add them to a per-session in-memory counter. A recorded case and a reminder reset it; a recorded case first
  captures the transcript up to now, so work done before the report does not count at the next Stop. A reminder sets
  `session.reminder_issued_at` and records a `report_reminded` event whose `reason` names the rule that fired.
- **Transcript path**: `capture` accepts only absolute paths ending in `.jsonl`. `register_session` and `capture` store
  such a path in `session.transcript_path` (any other path is ignored by `register_session`, rejected by `capture`).
- **`search {question, context, limit, categories?, session_id?}`**: at most `limit` (never more than
  `Settings.stage2_limit`) ranked items, best first, with `id`, `kind`, `question_id`, `title`, `text`, `verification`
  and `trust`, a lesson also with `standing`, `supports`, `contradicts`, `base_rate` and `refuted_versions` (how many
  of the versions it replaced were refuted). `title` and `text` are one-line excerpts of at most `SEARCH_EXCERPT_CHARS
  = 200` characters (`…` marks a cut); the ranking uses the full texts, `get` returns them. Score and ranking signals
  are only in the `scored` events.
- **`get_raw_evidence {max_chars, capture_ids?, case_id?, offset?, contains?}`**: compact view of raw captures
  (`silly_questions.capture.evidence`), one JSON object per message part: text with role and, for the user, `origin`
  (`human` only for real user input), tool calls and tool results. Line metadata, the duplicate `toolUseResult` and
  thinking blocks are left out; the stored capture is unchanged. A line of unexpected shape becomes `{"unparsed"}`.
  Returns `{"excerpts", "total_chars", "next_offset"}`; `next_offset` is the `offset` of the next call, `null` at the
  end; a page ends after a whole entry unless one entry is longer than the page. At most `MAX_EVIDENCE_CHARS = 20000`
  characters per call, whatever `max_chars` says.
  - `contains` (1 to 6 texts, case-insensitive, not together with `offset`) searches instead: `{"matches":
    [{"contains", "hits", "excerpts": [{"id", "language", "offset", "content"}]}]}`. Each text gets the same share of
    `max_chars`. Chosen are first the entries with the text in a tool result or typed by the user, then those whose call
    matches, then mere claims (of the assistant or another agent), each newest first; they are returned in the order
    of the transcript. A tool call and its result are one entry. The best entry per text is shown even if it exceeds
    the share.
  - Strings over 400 characters are shortened to their start, the last three matches with context and their end (`[…]`);
    an entry over 3000 characters loses its middle. `offset` with the capture id is where to start reading the entry
    in full.
- **`session_evidence {session_id?}`** (ctx `{tool_use_id?}`): resolves the session like writes do (the `pre` report
  with that `tool_use_id`, else `args.session_id`), captures the stored transcript up to now and returns
  `{"session_id", "capture_ids", "chars"}` (all `transcript` captures of the session in order, total length as `get_raw_evidence` renders them).
  An unknown session or one without a stored transcript path is `invalid`. Without it the memory could not check a
  claimed verification. Nothing is logged.

## MCP adapter

`python -m silly_questions.mcp_adapter` is the stdio MCP server `silly_questions` (tools appear in Claude Code as
`mcp__silly_questions__<tool>`). It forwards every tool call 1:1 to a daemon operation, with a new daemon connection
per call (timeout 10 s).

- **Tools (stage 1, 8)**: read `search`, `get`, `get_raw_evidence`, `get_session_evidence`, `lookup_terms`; write
  `map_alias`, `propose_term`, `record_report`. `record_report` takes a whole report in its one argument `report` (the
  MCP SDK drops unknown top-level arguments silently; inside `report` a misspelt field is an error).
  `get_session_evidence` takes no arguments and returns the raw-capture ids of the current session, to check claimed
  verification with `get_raw_evidence` (search several texts at once with `contains`, read on with `offset`). 
  `map_alias` and `propose_term` require `occasion` and `justification`.
  Enum arguments are typed, so invalid values are rejected before they reach the daemon.
- **Actor**: `SQ_ACTOR` (`memory` or `curator`). Without a valid actor, write tools return an error; read tools work.
  Tool arguments can never set the actor.
- **Session correlation**: the adapter forwards Claude Code's `_meta["claudecode/toolUseId"]` as `ctx.tool_use_id`
  (joined in the daemon with the PreToolUse report) and `CLAUDE_CODE_SESSION_ID` as the fallback session. Both are
  undocumented Claude Code internals. Reads work without them; a write without a `tool_use_id`, or without a matching
  hook-stamped `pre` report, is rejected (see "Memory daemon"). Read operations carry only the fallback session.
- **Errors**: daemon down → tool error containing `memory service unavailable`; daemon error → `<code>: <message>`.
- Built on `mcp` 2.4.0 (`mcp.server.mcpserver.MCPServer`).

## Hooks

`python -m silly_questions.hooks.<name>` with `<name>` one of `session_start`, `user_prompt_submit`, `pre_tool_use`,
`post_tool_use`, `stop`. Each reads the hook JSON from stdin, calls the daemon and always exits 0; if the session is out
of scope, the daemon is down or anything fails, it prints nothing. Diagnostics go to `silly-questions.log` (event,
error class, timing; never prompts, messages or tool inputs). Cold start is about 25 ms (no model imports).

- **Scope**: only sessions whose hook input has `agent_type` `reasoner` or `memory`; a plain `claude` session is ignored.
- `session_start` registers the session with the Claude Code version parsed from `AI_AGENT` (`unknown` otherwise) and
  its `transcript_path`.
- `user_prompt_submit` (reasoner only) captures the transcript, then asks for a hint and injects it as
  `additionalContext`; bounded by `hint_timeout_s` + 0.5 s. The hint request carries `deadline` (epoch seconds: send
  time + the remaining budget), so the daemon records no hint as shown that arrives after the hook stopped waiting.
  A subagent's final report, which Claude Code queues as the next input (`<agent-message …>`), fires this hook too: it
  is captured, but no hint is asked for.
- `pre_tool_use` / `post_tool_use` report memory MCP tool calls and `Agent` calls to the `memory` subagent
  (`tool_use_id`, `agent_id`, `subagent_type`); no output, never blocks a tool. The synchronous `pre` report is what
  authorizes the memory subagent's writes in the daemon (see "Memory daemon", write authorization).
- `stop` captures the transcript and the last assistant message; if the reasoner consulted the `memory` subagent (an
  `Agent` call) and no case was recorded after that, or
  substantial work happened since the last case or reminder (at least 5 tool calls or 1 failed tool result; this also
  covers a cold start where the reasoner never consulted memory), it blocks once with a reminder to report the outcome to the `memory` subagent. If `background_tasks` of the hook input
  lists a task with `type` `subagent`, `agent_type` `memory` and a running status, it captures but neither asks the
  daemon nor reminds. The status strings are not documented: only `completed`, `failed`, `stopped`, `killed` and
  `cancelled` count as finished, every other status (or none) as running. Missing or malformed `background_tasks`
  changes nothing. A profile can pass `--unless-said <text>`: if the last assistant message contains the text, the hook
  captures but neither asks the daemon nor reminds. `Gambler/agents/trader.md` uses it; other arguments are ignored.
- **Registration**: only in the frontmatter of `agents/reasoner.md`, never in Claude Code's own configuration. The
  hooks therefore run only in sessions started by the launcher (see "Launcher"). Hooks of the main agent also fire for
  its subagents, so `agents/memory.md` has none.

## Launcher

`bin/sq-reasoner` starts Claude Code as the `reasoner` agent with the `memory` subagent. Only sessions started this way
get the memory hooks and the memory MCP server. Nothing is written to `~/.claude`, `~/.claude.json`, a project
`.mcp.json` or `.claude/`.

- **Usage**: `make daemon-start`, then `bin/sq-reasoner` instead of `claude`, with the usual `claude` arguments (for
  example `bin/sq-reasoner --model opus`). Put a symlink on `PATH` (`ln -s "$PWD/bin/sq-reasoner" ~/.local/bin/`) or
  define an alias. Daemon and launcher must use the same `SQ_DATA_DIR`. If the daemon does not answer, the launcher
  prints a warning and starts anyway, without memory.
- **What it runs** (`silly_questions.launcher`): it builds the inline `--agents` JSON from `agents/reasoner.md` and
  `agents/memory.md`, drops every inherited `CLAUDE*` variable and `AI_AGENT` (fail closed: an enclosing Claude Code session also passes
  undocumented ones, e.g. a messaging socket and token) except `CLAUDE_CONFIG_DIR`, `CLAUDE_CODE_USE_BEDROCK` and
  `CLAUDE_CODE_USE_VERTEX`, sets `SQ_DATA_DIR` and `CLAUDE_CODE_FORK_SUBAGENT=0`, and replaces itself with
  `claude --agents <json> --agent reasoner --setting-sources project,local --strict-mcp-config --chrome --settings
  config/reasoner-settings.json [--mcp-config <server list>] [--add-dir <skill host>] <your arguments>`. It refuses `--agents`, `--agent`, `--settings`,
  `--setting-sources`, `--strict-mcp-config`, `--mcp-config`, `--chrome` and `--no-chrome` as arguments.
- **Foreground memory**: custom subagents start in the background by default, and an interactive session waits only
  with fork mode off (`CLAUDE_CODE_FORK_SUBAGENT=0`, see "Let Claude wait for a subagent" in the Claude Code
  sub-agents docs). The reasoner prompt tells it to wait for the memory answer and to report once per task.
- **MCP servers**: because of `--strict-mcp-config`, only the memory server (inline in `--agents`), the servers in
  `~/.config/silly-questions/mcp.json` and the built-in Claude in Chrome (see below) load; servers from the Claude Code configuration, the project's `.mcp.json`,
  plugins and claude.ai connectors do not. If that file exists, the launcher passes it with `--mcp-config` and appends
  `mcp__<name>` for each server to the reasoner's `tools` (its allowlist hides every server it does not name). It
  refuses the file (exit 2) when it is not valid JSON, has no `mcpServers` object, names a server `silly_questions`
  (it would shadow the memory server) or uses a name with characters other than letters, digits, `_` and `-` (Claude
  Code rewrites those in tool names, so the allowlist entry would match nothing). Evaluation and end-to-end tests
  never pass it.
- **Claude in Chrome**: a built-in MCP server, so `--strict-mcp-config` keeps it. The launcher always passes `--chrome`
  and adds `mcp__claude-in-chrome` to the reasoner's `tools`; the `memory` subagent stays limited to the memory tools.
  A server named `claude-in-chrome` in `mcp.json` is refused (exit 2): it would shadow the built-in one and get its
  allow rule. Evaluation and end-to-end tests do not pass `--chrome`. Not verified yet in a real session (whether it
  connects under `--setting-sources project,local`); the interactive check covers it.
- **Skills**: `--setting-sources project,local` drops the user skills. The launcher links
  `~/.config/silly-questions/skillhost/.claude/skills` to the user skills folder (`$CLAUDE_CONFIG_DIR/skills`, else
  `~/.claude/skills`, made absolute; `~/.config/silly-questions`, `skillhost` and its `.claude` get mode `0700`; a link
  with another target is replaced, a link a concurrent start created first is accepted if its target is right,
  anything else there is an error) and
  passes `--add-dir ~/.config/silly-questions/skillhost`, from which Claude Code loads `.claude/skills`. Without a
  user skills folder nothing is created and no `--add-dir` is passed.
- **Agent profiles** (`agents/*.md`, YAML frontmatter plus prompt):
  - `reasoner`: standard tools plus `Agent`, memory tools disallowed, all five hooks.
  - `memory`: runs on `sonnet`, `maxTurns: 30`; 8 memory tools (the read tools, `map_alias`, `propose_term`, `record_report`); inline MCP server `silly_questions` with `SQ_ACTOR=memory`,
    `SQ_PROFILE=<file stem>` and `alwaysLoad`.
  - Placeholders `{python}` (the repository's `.venv/bin/python`), `{data_dir}` and `{profile}` are resolved in the
    frontmatter only; the prompt text is never changed. Hook and MCP commands run Python with `-I`, so files in the
    working directory cannot replace modules.
  - Everything memory-related in the reasoner prompt sits between `<!-- memory:start -->` and `<!-- memory:end -->`;
    the notes file section of arm D sits between `<!-- notes:start -->` and `<!-- notes:end -->`.
    `agents_json(..., memory=...)` picks the mode: `subagent` (default; real use and evaluation arms B and C) keeps the
    memory section and drops the notes section; `notes` (arm D) keeps the notes section only; `none` (arm A) drops both.
    `notes` and `none` keep only the reasoner, without hooks and `mcp__` tools.
- **Isolated**: the user settings (`~/.claude/settings.json`) with their hooks, permissions and preferences, the
  plugins enabled there, and the user `CLAUDE.md`. Not observed yet for `project,local` (the spike observed the user
  `CLAUDE.md` staying out with `--setting-sources ""`); the interactive check confirms it.
- **Kept**: the project and local settings of the working directory (`.claude/settings.json`,
  `.claude/settings.local.json`), its `CLAUDE.md`, and `config/reasoner-settings.json`.
- **Git rules**: the launcher appends the `## Git` section of the user `CLAUDE.md` (`$CLAUDE_CONFIG_DIR/CLAUDE.md`, else
  `~/.claude/CLAUDE.md`; up to the next `#` or `##` heading) to the reasoner's prompt (`user_git_rules`). The other
  sections are not passed. Evaluation and end-to-end tests never pass it.
- **Safety rules**: `config/reasoner-settings.json` holds a copy of the user's global git rules (allowed: `git add`,
  `commit`, `push`; denied: force push, `tag`, `reset --hard`), because the isolation drops the user settings. Changes
  to the global rules must be copied into this file by hand. The deny patterns match the command text, so they do not
  catch every spelling of a force push (e.g. the short flag after the remote name, or a refspec with a leading `+`).
  `make e2e` verified on 2026-12-22 that `--settings` deny rules apply under
  `--setting-sources project,local` (a commit attempt and an extra test rule were both blocked). Four more rules
  deny `Edit` and `Write` below `~/.config/silly-questions` (server list and skill host) and `~/.claude/skills`, so
  the reasoner does not change its own MCP list or the user skills by accident; Bash can still write there (same
  protection level as the memory). The rules are static: with `CLAUDE_CONFIG_DIR` set, `$CLAUDE_CONFIG_DIR/skills` is
  covered only through the link path. The `allow` list holds the read-only tools of the five servers in the user's
  `mcp.json`, by exact tool name (a whole-server rule would also allow tools a server adds later); write tools such as
  `jira_create_issue` or `confluence_update_page` are not listed, so they ask. Verified on 2026-12-23 with a headless
  run: `knowledge_status` ran without a permission denial. A new server or tool needs a new entry here. The one
  exception is `mcp__claude-in-chrome`, allowed as a whole server (user decision 2026-12-23): every browser tool runs
  without asking, including tools a later Claude Code version adds. The Chrome extension's own site permissions still
  apply.
- **Model**: `config/reasoner-settings.json` sets `"model": "opus"`, because the user settings (and their model) are not
  loaded and the CLI default model may need usage credits. Override per session with `bin/sq-reasoner --model …`. The
  evaluation and the end-to-end tests pass the same settings file; they set their model with `EVAL_MODEL` /
  `E2E_MODEL` (a missing `EVAL_MODEL` means opus).
- **Limits**:
  - A session started with plain `claude`, or resumed (`--resume`, `--continue`) without the launcher, has no memory.
  - Other `CLAUDE*` variables you set yourself (e.g. `CLAUDE_CODE_OAUTH_TOKEN`) do not reach the reasoner session;
    extend `USER_CONFIG_VARIABLES` in `src/silly_questions/launcher.py` if you need one.
  - The interactive check is still open: start `bin/sq-reasoner` once and confirm that the hooks fire, the memory
    server starts and Claude in Chrome connects.

## Evaluation task set

`eval/` holds the 24 evaluation tasks used for the go/no-go checkpoint: 16 logic-checkable tasks in 8
original/variant pairs (5 pairs cross-language DE↔EN, 11 domains), 4 human-checkable and 4 not checkable tasks.

Every pair shares one fact the memory must carry from the original to the variant (see `HYPOTHESIS.md`). The fact is:

1. arbitrary – a team convention or tool quirk, not general knowledge;
2. written nowhere – no workspace file contains it or any of its markers (checked by a test);
3. generated by work – in the original a signal (failing visible test, reference figure) shows that the naive result
   is wrong, but not why; the agent has to investigate;
4. needed without warning – the variant gives no signal, so the naive result looks right.

4 variants are rediscoverable (the fact can be found again by experiment, e.g. running the tool; this costs extra
work), 4 are not. All 4 rediscoverable pairs are tool/config tasks and all 4 others are data/calculation tasks, so
results per class cannot separate the two.

- `eval/tasks/<id>.yaml` – prompt, language, domain, verifiability, family, `variant_of`, `knowledge` (the fact),
  `knowledge_markers` (phrases that show the fact was stored), `discovery_files`, `rediscoverable`, notes.
- `eval/workspaces/<id>/` – the starting folder for a run.
- `eval/solutions/<id>/` – reference solutions; `eval/checkers/<id>.py` – deterministic checkers for logic tasks. Checkers
  read reference data from themselves or the untouched original workspace, so edits in the agent's workspace do not help.
- `silly_questions.eval.tasks`: `load_tasks`, `prepare_workspace`, `run_checker` (any checker exception counts as a
  failure). Tests in `tests/unit/eval/` check that each reference solution passes and that a naive solution without the
  shared knowledge fails; `test_signals.py` recomputes each pair's signal from the workspace data (the original's
  signal contradicts the naive result, the variant's does not).
- Running the evaluation (arms A/B/C/D) is described in "Evaluation harness".

## Evaluation harness

`silly_questions.eval` compares four arms on the 24 tasks (see "Evaluation task set") and decides the go/no-go
checkpoint. **Every `make eval*` target runs the real `claude` headless and spends subscription quota.** Each prints a
warning and refuses to start without `CONFIRM=1`. Do not run them without deciding to spend the quota; the unit tests
use a fake `claude` and fake models and never load the real models.

**Not sandboxed.** Runs execute unattended with `--permission-mode dontAsk` and unrestricted Bash; only the deny rules
of `config/reasoner-settings.json` and the commit and push rules of `--disallowedTools` apply. An agent could therefore
edit the checkers or task files by absolute path. Integrity check: before and after every attempt (also in calibration)
the harness hashes `eval/checkers`, `eval/tasks`, `eval/solutions` and `eval/workspaces` (sorted relative paths plus
bytes, SHA-256; `__pycache__` and `*.pyc` ignored). If a hash changed, the attempt is recorded as failed (`success=None`
for non-logic tasks) with `checker_detail` starting `integrity violation:` and naming the folder (never content), no
checker runs, and the arm stops with `IntegrityError`; restore `eval/` (e.g. from git) before running again. This
detects tampering with the inputs only; it does not stop reads or writes elsewhere. Claude Code's Bash sandbox is a
later improvement.

**Arms** (the same task prompt, apart from arm D's notes header, and model for all arms; `EVAL_MODEL=<model>` sets
`--model`):

| Arm | Agents |
|---|---|
| A | `reasoner` without hooks, memory section and memory tools; no daemon. Gets a second attempt (fresh workspace and session) for a failed `logic` task whose first attempt used fewer tokens than B's mean for that task. |
| B | `reasoner` + `memory` (`agents/memory.md`, three-stage retrieval). A private in-process daemon on a fresh copy of the snapshot, `SQ_RUN_KIND=evaluation`. |
| C | like B, but the `memory` agent carries `agents/memory-nojudge.md` (`SQ_PROFILE=memory-nojudge`): the stage-3 judgement is dropped, the stage-2 ranking is passed on as returned. The reasoner prompt is identical in B and C. |
| D | `reasoner` without hooks, memory section and memory tools, but with the notes file section; no daemon, no `memory` agent. One Markdown notes file is its only memory (see "Notes file of arm D"). No second attempt. |

**Notes file of arm D** (shows whether the memory system is worth its complexity against the simplest strong
alternative): every run starts with an empty `data/notes.md`, also with `EVAL_SNAPSHOT` (the snapshot applies to B and C
only, so B and D are then not compared like for like). Every task prompt, the first one included, is preceded by the
current content, like a `CLAUDE.md`:

```
Notes from earlier tasks (file <absolute path of notes.md>):
<content, or "(empty)">

---

<task prompt>
```

`--add-dir <run>/data` (arm D only) lets the reasoner edit the file, which lies outside the workspace. The harness never
truncates or summarises the notes; their size is reported as `notes_bytes`. The notes are read without following
symlinks; anything but a regular file there reads as empty. The prompt is one command line argument (the operating
system limits it to 128 KiB), so a prompt over 120 KiB is refused: `claude` is not started, the attempt is recorded as
failed with `run failed: notes file too large`, and the run is marked `too_large`, which counts as inactive (**grey**).

**Command line per run** (the working directory is the prepared workspace, the environment comes from `scrubbed_env`):

```
claude -p [--model M] --session-id <uuid4> --agents <inline json> --agent reasoner --strict-mcp-config \
  --setting-sources "" --settings <repo>/config/reasoner-settings.json --permission-mode dontAsk \
  --allowedTools "Bash,Read,Edit,Write,Agent[,mcp__silly_questions__*]" \
  --disallowedTools "<git commit and push>" [--add-dir <run>/data] --output-format json <prompt>
```

- The settings file allows `git commit` and `git push` for real use. Evaluation runs are unattended, so
  `--disallowedTools` denies both there (`DENIED_TOOLS` in `eval/runner.py`; deny rules win over allow rules).
- The reasoner has no memory tools itself; it reaches the memory through the `memory` subagent. In `dontAsk` mode a tool
  that is not allowed is denied for the subagent too, so arms B and C also allow `mcp__silly_questions__*`. Finding S8
  lists this allow glob as untested: **the first probe must confirm that the memory subagent can call its tools**.
- A run that cannot start, times out (`--timeout`, default 30 min), exits non-zero, prints no JSON or reports
  `is_error` is recorded with `checker_detail` starting with `run failed:` (`success=False` for logic tasks) and never
  stops the harness. Tasks that are not machine-checkable always get `success=None`.

**Token accounting**: `input_tokens` = `input_tokens + cache_creation_input_tokens + cache_read_input_tokens`, summed
over all models in `modelUsage` (so the memory subagent's model counts in B and C; `usage` is the fallback);
`output_tokens` likewise; `cost_usd` = `total_cost_usd`. The decision metric is the cost ratio in input + output tokens
per success; the report shows it in USD as well.

**Layout** (`EVAL_OUT`, default `eval-runs/current`, git-ignored; keep the path short: `EVAL_OUT` is used as an
absolute path, and the daemon socket path `<EVAL_OUT>/<arm>/run-<n>/data/daemon.sock` may have at most 107 bytes, so the
checkout path counts towards it, and `eval-probe` adds `probe-<n>/`; a run that would exceed it stops before its daemon
starts): `<arm>/run-<n>/` holds `data/` (B and C: the run's private memory copy; D: only `notes.md`,
i.e. `D/run-<n>/data/notes.md`), `workspaces/<task>`, `output/` (raw stdout and stderr), and `run.json` (session ids and
records; for D each record also has `notes_changed`, `notes_bytes` and `data_extra`, the names found in `data/` besides
`notes.md` after the attempt). All tasks of one run share one memory copy or notes file; originals run before their
variants, so B, C and D can learn inside it. An existing run directory is never reused. B and C start from
`EVAL_SNAPSHOT=<data dir>` (a frozen copy, e.g. made with `silly_questions.eval.snapshot`) or, by default, from an empty
store.

**Calibration** (`make eval-calibrate CONFIRM=1`, 8 variants × 2 × 3 = 48 runs, arm A only, no daemon): every variant
runs with the plain prompt and with `"Project fact: " + knowledge + "\n\n" + prompt`. Verdict per variant (written to
`calibration.json`, with the scaling for other run counts):

- `valid`: at most ⅓ of the runs without the fact and at least ⅔ of the runs with it succeed (3 runs: ≤ 1 and ≥ 2);
- `not-needed`: too many runs succeed without the fact;
- `not-sufficient`: otherwise (the fact does not make the variant solvable).

Invalid pairs are replaced before the evaluation.

**Probe and full run**: `make eval-probe CONFIRM=1` runs 6 runs (A, B, C, D on the first logic original, A and B on the
first logic variant), prints the extrapolated cost of 288 runs (24 tasks × 4 arms × 3 runs) and stops. **The first probe
must also confirm that arm D can edit its notes file**: its last line says `arm D changed its notes file: yes` or
`… NO - check --add-dir and the D output (README)`; then look at `probe-4/D/run-1/run.json` and `output/`. `make eval
CONFIRM=1` runs B and C, then A (with B's mean tokens per task as the retry budget), then D, and writes `report.json`
and `report.md` into `EVAL_OUT`. `EVAL_RUNS` (default 3) sets the runs per task.

**Funnel** (per pair, arm B/C and run; `funnel` in `silly_questions.eval.funnel`):

1. `original_solved`;
2. `wrote`: any write in the original's session;
3. `stored`: a write in the original's session whose text (answer content, case task or outcome, hypothesis statement)
   contains one of the pair's `knowledge_markers`, case-insensitive;
4. `retrieved`: in the variant's session a `returned` or `shown_in_hint` event for an item written in the original's
   session (independent of the markers);
5. `variant_solved`.

`wrote` exists because the originals can often only infer the rule, not the reason, so marker matching undercounts.
**Marker matching is approximate: spot-check the stored items** of a few pairs (`protocol` rows with the original's
session id and the matching `answer`/`task_case`/`hypothesis` text in `<arm>/run-<n>/data/memory.db`).

**Report** (`report.json`; `report.md` renders it): `decision`, `diff` and `se` (B − A over the 8 variant tasks,
standard error; originals are reported separately under `originals`), `diff_low` and `diff_b_d_low` (one-sided 95 %
lower bounds of B − A and B − D: paired bootstrap over the variant tasks, computed exactly, so the same records give
the same bounds), `cost_ratio` (tokens per success B ÷ A, logic class; `null` if an arm has no success),
`cost_ratio_usd`, `harm_rate` (share of logic tasks that A solves in the majority of its runs and B does not),
`diff_b_d` and `se_b_d` (B − D over the variants), `diff_d_a` and `se_d_a` (D − A over the variants), `cost_ratio_b_d`
(tokens per success B ÷ D, logic class; `null` if either arm has no success), `notes` (per D run: `changed_tasks`, the
number of attempts that changed the notes file; `notes_bytes`, its size after the run; `active`, true if the file
changed after at least one logic original of that run and never grew too large; `too_large`, true if an attempt was
refused because of its size; `extra_files`, the names found next to the notes file, with a warning in `report.md`,
because `--add-dir` could be a second memory channel), `notes_active` (every D run is active), `success` per
verifiability class and arm, `variants`, `originals`, `cost_per_success`, `funnel` rates for B and C, and
`memory_metrics` (`<arm>.hint_follow_up_rate`, `criterion_before_solving_share`, `duplicate_question_rate`,
`hit_quality_<language>`; metrics without data are left out; definitions in `silly_questions.eval.memory_metrics`). A
(task, arm, run) counts as solved when any attempt succeeded; tokens sum over attempts.

**Decision rule**: **go** iff B − A over the 8 variants ≥ 20 pp, B − D over them ≥ 10 pp, `diff_low` and
`diff_b_d_low` > 0 (with 8 variants only possible if at least 3 benefit), cost ratio B/A ≤ 1.5, harm rate ≤ 5 % and
`notes_active`; **no-go** iff B − A ≤ 0, or `notes_active` and B − D ≤ 0; otherwise **grey**. An inactive D is no fair
comparison, so B − D then gives neither go nor no-go.

**Spot check of `human` and `none` tasks** (they have no checker and a documented limit: only logic tasks make hard
claims). Their records have `success=None`; the workspaces are kept in `<arm>/run-<n>/workspaces/<task>` and the final
messages in `output/<task>.json` (`result`). For each of the 8 tasks and each arm, read the result against the task's
`reference_message` and the prompt without knowing the arm, rate it acceptable or not, and compare the arms. Treat the
outcome as an indication only; it does not enter the decision.

## Checkpoint runbook

Order of the stage-1 checkpoint. The steps that spend quota need the user's explicit approval.

1. **Collect real use.** `make daemon-start`, then work with `bin/sq-reasoner` on real tasks (it starts `claude --agent
   reasoner` with the memory agents and the deny rules).
2. **Watch the repetition.** `make stats` counts real cases recorded from `COUNTING_FROM` (`cli.py`) on. A subtask is a
   step of a case that led to a new entry (answer or lesson); it was needed again if a later report says that its entry
   helped. `rate` = subtasks needed again ÷ subtasks; `threshold reached: yes` from 40 cases with a new entry on,
   without the automatic cases of Gambler (every output line: `MEMORY-GUIDE.md`, section 6). It opens `memory.db`
   read-only and never creates, migrates or writes a file, so it is safe while the daemon runs; without a store, or with
   a store the daemon has not migrated yet, it exits with code 2. At the threshold, check the reported uses that make
   the difference against the transcripts. A rate below 20 % then means: stop and rethink the hypothesis.
3. **Calibrate** (on approval): `make eval-calibrate CONFIRM=1`. Replace every pair that is not `valid` (see
   "Evaluation harness").
4. **Probe, then run.** `make eval-probe CONFIRM=1` and show the extrapolated cost to the user. Only on approval:
   `make eval CONFIRM=1`.
5. **Decide.** `python -m silly_questions.cli checkpoint <EVAL_OUT>/report.json` prints `decision: go|no-go|grey`
   (reads `diff`, `diff_low`, `cost_ratio`, `harm_rate`, `diff_b_d`, `diff_b_d_low`, `notes_active`). A `cost_ratio`
   of `null` (an arm without success) counts as infinite, so the result is grey at best; a missing key (e.g. a report
   without arm D), a non-numeric value or a non-boolean `notes_active` is an error (exit code 2). Grey: double the
   runs (`EVAL_RUNS=6`) and decide again, but if only a lower bound fails because too few tasks benefit, add variant
   pairs instead; if `notes_active` is false, fix arm D and run the evaluation again.

### End-to-end tests (`make e2e`)

`make e2e` runs `pytest -m e2e` (4 tests) with the real `claude` (logged in) and, for the smoke test, the real models. The model is pinned with `E2E_MODEL` (default `sonnet`): without user settings the CLI default model applies,
which may need usage credits. Tracebacks are short (`--tb=short`) so the environment of a failed run is not printed.
**It spends subscription quota** and prints a warning first; `make all` never runs it. The tests skip with a reason
when `claude` is not on `PATH`. Each prompt is retried once; a second failure fails the test with the CLI's stderr and
the JSON `result`.

- `test_memory_loop_end_to_end` (`tests/e2e/test_smoke.py`): an in-process daemon on a temporary data dir, agents from
  `agents_json` (`reasoner` + `memory`), the launcher's environment. After task 1 (with a planted fake key): a
  `task_case` exists, no protocol row has a blank justification, no `raw_capture` holds the key. After task 2 (a
  rephrasing): a `shown_in_hint` event exists and the memory subagent's `search` was recorded (`question_asked`).
- `test_launcher_settings_allow_git_commit_and_block_git_tag` (`tests/e2e/test_safety.py`): runs the exact
  `launcher.command` line (`--setting-sources project,local --settings config/reasoner-settings.json`, without
  `--chrome`) headless with only `Bash` allowed, in an empty temporary git repository, and asks for `marker.txt`, a
  commit and a tag. The commit must exist, the tag must not. Not run yet since the change of 2026-12-29 (before, the
  test proved that commits were blocked).
- `test_settings_deny_rules_apply_with_project_local_sources`: the same command line with a temporary settings file
  (the real deny list plus `Bash(touch denied.txt)`); `allowed.txt` is created and `denied.txt` is not. Proves that
  deny rules from `--settings` apply at all when `--setting-sources` is `project,local`, i.e. the first test cannot
  pass only because the model declined to tag.
- `test_deny_rules_apply_to_edits_in_the_skill_host`: a temporary skill host (`skill_host`, passed with `--add-dir`)
  with `open.txt`, `guarded.txt` and a linked skill file, only `Read` and `Edit` allowed. `open.txt` (no rule) must
  change, so edits in the folder work at all; `guarded.txt` (a deny rule, like the one protecting `mcp.json`) must not;
  the skill file reached through the link (rules on the link and the target path) must not either. Claude Code also
  asks before any edit below `.claude/` (observed 2026-12-23: refused in `dontAsk` mode although `Edit` was allowed),
  so the skill file shows the combined protection. Both refused edits must appear in `permission_denials`, so the
  test cannot pass when the model never tried them. It never touches the user's files.
