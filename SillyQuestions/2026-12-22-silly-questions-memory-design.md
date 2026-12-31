# Silly Questions — A Question-Indexed Learning Memory for Claude Code

- **Type:** Design specification (concept)
- **Date:** 2026-12-22
- **Status:** Draft for review
- **Location:** `SillyQuestions/.claude/specs/`
- **Language note:** This document is in English per the repository rule that all files in repositories are written
  in English. The memory system itself is English-only as well (see §4.4).

Evidence is cited inline as `[Rn]`; the full reference list with evidence strength is in §18. Statements marked
**(assessment)** are the author's judgement and are not backed by a cited source.

---

## 1. Summary

The whole system is based on one insight: **loose knowledge without a concrete link to its application and benefit
is nothing but empty ballast, and does not help in a solution-oriented process.**
(Founding premise of the user, not backed by a cited source.) Knowledge is therefore always stored with the question it
answers, the case that needed it, its verification and its later usefulness.

Everyday learning follows a loop: analyse a problem, ask questions, decompose it, recall what is known, form
hypotheses, solve, measure, learn from failure, link what was learned, and store it for next time. This loop is the
established case-based reasoning cycle *retrieve → reuse → revise → retain* [R1][R2].

The problem this system addresses: the same or similar tasks produce the same or similar *questions*, but they do not
reliably produce the same *memories*. Classic retrieval-augmented generation (RAG) retrieves by similarity of surface
text, stores facts rather than the path to a solution, and does not know whether a memory is true.

**Thesis: the question is the index, not the text.** Every question an agent asks is mapped to a canonical question
with a stable ID. Answers, evidence, hypotheses, failures and statistics attach to that ID. A question that has been
seen before resolves to the same node and therefore to the same memory.

The system is built for Claude Code as the first user (an agent), later also for a human. It is a local memory
service with a three-stage retrieval, a strict verification hierarchy, a mandatory justification log for every write,
an event stream for statistics, and an evaluation that compares it against a no-memory baseline with the same budget
and against a notes-file baseline.

## 2. Problem, Thesis and Premise

### 2.1 Why classic RAG is not enough

| Weakness of classic RAG | Consequence | Evidence |
|---|---|---|
| Retrieves by similarity of wording | Different words for the same problem return different memories; the top-k cut-off is arbitrary | [R14][R19] |
| Stores facts, not the path | Decomposition, hypotheses, failures and outcomes are lost | [R1][R4] |
| Has no notion of truth | A wrong memory is returned as confidently as a correct one | [R5][R9] |

Human analogical reminding shows the same weakness: retrieval is driven by surface similarity, while usefulness is
determined by structural similarity [R14][R17]. Two-stage models (cheap broad filter, then expensive structural
comparison) describe how reminding still works [R15]. Multiple analogous cases lead to schema induction and better
transfer [R16].

### 2.2 Premise check

| Question | Answer |
|---|---|
| Does the problem exist? | Yes. Agents do not learn reliably across sessions; retrieval is unstable. |
| Is it already solved? | Partly. Building blocks exist: CBR for LLM agents [R2][R3], strategy memory from successes and failures [R4], question-based indexing [R12][R13], temporal validity [R18], evidence-linked lessons [R8]. A system combining *question as primary key + cases + strategies + verification status* was not found in a short search. This is not proof of novelty. |
| Is it proportional? | Open. A budget-matched study found that memory and skill modules often do not beat a plain agent that spends the same tokens on extra steps [R7]. The design therefore includes a budget-matched baseline (arm A), a notes-file baseline (arm D: the same reasoner with one notes file as its only memory) and a go/no-go checkpoint that requires a margin over both (§13.2). |
| Cost of not building | The agent does not learn across sessions; the user's learning concept stays untested. |

**Verdict:** proceed, under the condition that measurement against a budget-matched baseline is part of the design.

## 3. Goals, Scope and Non-Goals

### 3.1 Goals

1. Reliable recall: the same question resolves to the same memory; new phrasings are mapped to existing canonical
   questions or explicitly create new ones.
2. Store the whole learning loop: tasks, decomposition, success criteria, hypotheses, outcomes, failures, lessons.
3. Never present a memory as more certain than its evidence allows.
4. Keep the reasoner focused: it solves tasks; it does not manage memory and is not flooded with knowledge.
5. Every change to the memory is justified and logged.
6. Collect statistics from day one so that ranking can later use them.
7. Domain-independent from the start ("open for everything").
8. Prove or disprove the benefit against a budget-matched baseline and a notes-file baseline.

### 3.2 In scope

- Local memory service (daemon) with SQLite storage, retrieval, statistics, protocol.
- MCP adapter and Claude Code hooks.
- Agent profiles: `reasoner`, `memory`, `curator`.
- Raw capture of transcripts with secret redaction.
- Evaluation harness with baselines (no memory; one notes file).

### 3.3 Non-goals and known limits

| Limit | Handling |
|---|---|
| All judging agents belong to the same model family; only logic/test and human confirmation are independent checks. LLM evaluators favour their own outputs [R23]. | Verification hierarchy (§8); self-assessment is never "confirmed". |
| Benefit for tasks that cannot be checked logically can only be judged by human spot checks. | Results are reported per verifiability class (§12). |
| A hard equal token budget cannot be enforced inside Claude Code. | Cost per success is compared after the fact; arm A may use extra attempts (§12). |
| Residual risk of memory poisoning. Defences in the literature give incomplete coverage [R25]. | Measures in §9 reduce, not eliminate, the risk. |
| Claude Code features (`--agent`, `alwaysLoad`, hook fields) may change. | Thin adapters, Claude Code version stored per session (§11). |
| Personal data once the human uses the system. | Storage is local only; content reaches Anthropic only through normal Claude Code use. |
| Popularity feedback loop in ranking **(assessment)**. | Ratios instead of counts, smoothing, exploration share (§6). |
| Translation loses nuance for terms without exact equivalent **(assessment)**. | Glossary keeps the original term in parentheses (§4.4). |
| Physical separation of memory by topic (one database per category). | Rejected, see §17 decision D4. |

## 4. Architecture

### 4.1 Components

| Component | Responsibility | Writes to memory? |
|---|---|---|
| **Reasoner** — Claude Code main session started by the launcher `bin/sq-reasoner` as `claude --agents <inline JSON> --agent reasoner` (profile `agents/reasoner.md`, D14). The agent profile replaces the default system prompt entirely [R33][R36]. | Solves the task. Asks the memory subagent for knowledge when needed. Reports outcomes. Talks to the user in the user's language. | No. Memory tools are removed via `disallowedTools` [R36]. |
| **Memory subagent** — `agents/memory.md`, passed inline by the launcher (D14) | Single gateway to the memory. Runs retrieval stage 3 (judgement), returns a short ranked answer. Turns reports into cases, hypotheses, answers and feedback. Works in English only. | Yes, via MCP write tools (allowlist) [R36]. |
| **Curator subagent** — `agents/curator.md` (stage 2), started on demand by a command (e.g. `/curate`) | Maintenance: merge/split questions, contradictions, quarantine review, cases from unreported raw captures, glossary, lessons and strategies. | Yes, via curator MCP tools. |
| **Memory service (daemon)** — local background process, Python | Owns the SQLite databases and the embedding and reranker models. Keeps models loaded. Serialises all writes. Implements retrieval stages 1–2, validation, protocol, events, statistics, redaction. | It is the only process that touches the databases. |
| **MCP adapter** — stdio MCP server defined inline in the memory subagent's `mcpServers` with `alwaysLoad: true` (D14, D18: `--strict-mcp-config`) [R35] | Thin client: exposes daemon functions as MCP tools. Without `alwaysLoad`, Claude Code defers MCP tools to on-demand tool search by default [R35]. | Only by forwarding calls. |
| **Hooks** — `SessionStart`, `UserPromptSubmit`, `Stop`, `PreToolUse`, `PostToolUse` [R31] | Thin clients: hint injection, raw capture, report reminder, tool call reports for actor stamping (D14). | Raw captures only (exception, §5.3). |
| **Stores** — `memory.db` (main) and `quarantine.db` (same schema) | Physical separation by trust, not by topic. | — |

### 4.2 Diagram

```
                user (German or English)
                        │
                        ▼
 ┌──────────────── Claude Code session ─────────────────┐
 │  hook UserPromptSubmit ──► hint (≤ ~600 chars) ──┐    │
 │                                                  ▼    │
 │  REASONER (--agent reasoner)  ◄──────── additionalContext
 │     │  asks in English                                │
 │     ▼                                                 │
 │  MEMORY subagent ──► MCP adapter (alwaysLoad) ──┐     │
 │  CURATOR subagent ─► MCP adapter ───────────────┤     │
 │  hook Stop ────────► raw capture + reminder ────┤     │
 │  hook Pre/PostToolUse ─► tool call reports ─────┤     │
 └─────────────────────────────────────────────────┼─────┘
                                                   ▼
                 ┌───────── MEMORY SERVICE (daemon) ─────────┐
                 │ validation · protocol · events · stats     │
                 │ stage 1 candidates · stage 2 rerank+signals│
                 │ redaction · models kept loaded · 1 writer  │
                 └───────────┬───────────────────┬────────────┘
                             ▼                   ▼
                         memory.db          quarantine.db
```

### 4.3 Data flow of one task

1. The user states a task. The `UserPromptSubmit` hook sends the prompt to the daemon, which runs stages 1–2 and
   returns at most five entries above threshold (title, ID, status) plus matching glossary terms. If nothing is above
   threshold, the hook is silent. A queued subagent hand-back (`<agent-message …>`) is captured but gets no hint.
2. Before a non-trivial task the reasoner asks the memory subagent once, in English; later it asks only where
   knowledge is missing ("What do I know about X in context Y?").
3. The memory subagent searches (stages 1–2 via MCP), judges the candidates (stage 3) and returns 0–5 items with
   reasons, differences and a sufficiency verdict.
4. The reasoner solves the task and verifies it — logically or by test where possible.
5. The reasoner reports the outcome to the memory subagent, which checks the claimed verification against the raw
   evidence, maps sub-questions, and writes case, hypotheses, answers and usage feedback.
6. At the end of every turn the `Stop` hook triggers an incremental raw capture (with redaction). If the memory was
   consulted or a case is open without a report, the hook reminds the reasoner once.
7. Later, the curator merges, resolves, promotes, extracts cases from unreported raw captures and derives lessons.

### 4.4 Language policy

- The memory is English-only: canonical questions, answers, lessons, protocol justifications, category names, glossary
  target terms, identifiers.
- Translation happens in the reasoner (Claude is bilingual); there is no separate translator component. The reasoner
  prompt states: talk to the user in the user's language; query and report to the memory in English; use glossary
  terms.
- **Raw evidence keeps its original language** and carries a language tag. It is a record, not memory content, and it
  is immutable (§5.2). When the memory subagent quotes raw evidence it returns the original plus an English
  translation.
- **Glossary (building block "Term")** pins translations so that the same German term always maps to the same English
  term. Without it, translation variance ("Anmeldung" → login / sign-in / authentication / registration) would bring
  back the instability that canonical questions remove **(assessment)**. Terms without an exact equivalent keep the
  original in parentheses, e.g. "income-related expenses (Werbungskosten)".
- The hook does not translate (an LLM call per prompt would be too slow and too expensive). It relies on cross-lingual
  retrieval: multilingual embedding models map languages into a shared semantic space; BGE-M3, for example, covers more
  than 100 languages and reports state-of-the-art results on the cross-lingual benchmarks MIRACL and MKQA [R29].
- **Fallback** if hint quality for German prompts is too weak: store German phrasings as pure lookup keys in the alias
  table (not as content). This deviates from the English-only rule and requires the user's approval first.

## 5. Data Model

### 5.1 Building blocks

The building blocks cover the established memory types — semantic (answers), episodic (cases) and procedural
(lessons, strategies) [R28]. All memory items that can be retrieved (Answer, Case, Lesson) share a parent table `memory_item`, so that events and
links reference one table and the database enforces referential integrity.

| # | Building block | Answers the question | Core fields | Evidence |
|---|---|---|---|---|
| 1 | **Question** (canonical) | "What do I need to know?" | template with context parameters (e.g. "Which authentication does {api} require in {version}?"), categories, `volatile` flag, status (active / merged_into / split_into), version | [R12][R13] |
| 2 | **Alias** | "Have I asked this before?" | normalised phrasing → question, mapped_by (exact / memory subagent / human), confidence | [R19] |
| 3 | **Answer** | "What do I already know?" | question, concrete context values, content, valid_from / valid_to, recorded_at / invalidated_at, verification status, source, evidence links, contradicts | [R18] |
| 4 | **Case** (incl. raw capture, similarity links, task family) | "Have I solved this before?" | task, decomposition as question tree, success criterion with timestamp, verifiability, outcome, verification type, raw evidence span; raw capture per session (immutable, redacted at capture, language tag); similarity links; task family; follow-up link (the case it continues) | [R1][R8] |
| 5 | **Hypothesis** | "What did I try?" | statement, context, outcome (confirmed / refuted / open), suspected cause, re-testable | [R20][R21] |
| 6 | **Lesson** | "What can I expect here?" | condition, content (the expectation), base rate, question, context, origin cases, evidence (later cases for and against it), version (never rewritten); the standing is calculated (D29) | [R4][R6][R16] |
| 7 | **Source** | "Where do I know this from?" | kind (own execution, test, human, web page, file, mail), location, trust level, retrieved_at | [R24][R25] |
| 8 | **Category** | "Which topic does this belong to?" | name, emerged_from, merged / split, version. Categories emerge bottom-up; they are soft labels, never partitions. | (assessment) |
| 9 | **Term** (glossary) | "What is the fixed English term?" | source term (German), target term (English), definition, context, evidence | (assessment) |
| 10 | **Protocol** | "Who changed what, when, and why?" | see §5.3 | [R18][R25] |
| 11 | **Events** | "What was read, shown, used, confirmed?" | see §5.4; the former "usage" block is an event type | [R5][R7] |

Context parameters and category-specific extensions are stored as JSON columns, keeping the schema domain-neutral.
Embeddings are stored for question templates, aliases, case task texts and lessons (candidate sources for stage 1).

### 5.2 Invariants enforced by the service

1. **Raw evidence is immutable after capture.** Redaction of secrets is part of the capture, not a later change [R8].
2. **Nothing is overwritten.** A change creates a new version; the old one is marked invalid [R18]. The only
   exception is a purge after poisoning, which is itself logged.
3. **Every derived statement references at least one piece of evidence** [R8][R9].
4. **"Confirmed" exists only for verification type logic/test or human** (§8).
5. **The success criterion carries a timestamp**, so it remains visible whether it was set before or after solving.
6. **Content from sources with low or unknown trust goes to `quarantine.db` first** [R24][R25].
7. **No write without a protocol entry**: write and protocol entry are committed in one transaction.
8. **The protocol and the events are append-only.**

### 5.3 Protocol with mandatory justification

Every agent that fills, changes or deletes memory content must justify each action. This is enforced by the service,
not by agent discipline.

- **Fields:** timestamp, actor (memory subagent / curator / human / hook, plus session ID and agent type), operation
  (create, change, invalidate, merge, split, promote from quarantine, purge, raw capture), target (ID with version
  before and after), occasion (case, report or curator run), **justification (required)**, **evidence (required for
  derived statements)**.
- **Enforcement:** every write needs an occasion and a `justification` (in a bundled report the service sets the
  occasion of each entry, D23; usage feedback is an event and has neither); writes without them are rejected. A new
  canonical question additionally requires the justification why no existing question fits.
- **Write rights:** only the memory subagent and the curator have write tools (tool allowlists [R36]). The reasoner
  has none.
- **Exception for hooks:** hooks may write raw captures only, with the fixed justification "automatic raw capture".
- **Actor stamping:** hooks receive `session_id` and, for subagents and `--agent` sessions, `agent_id` / `agent_type`
  as common input fields [R31]. The `PreToolUse` hook reports a memory tool call to the daemon before it runs; the
  daemon joins the write to this report through the tool use ID (D14), so session and agent type come from hook data
  rather than being self-declared, and an agent write without a matching report is rejected.
- **Purge:** the content moves into the protocol for forensics and is removed from all search indices.
- **Visibility:** the protocol is excluded from retrieval, so it cannot influence the reasoner. The user can read it:
  "Why is this in the memory?" shows the chain of justifications.
- **Limit:** the service checks form only (non-empty justification, existing occasion and evidence), not quality. The
  curator flags weak justifications; the user spot-checks.

### 5.4 Events and statistics

Statistics are derived from **events, not counters**. A counter loses when and in which context something happened,
cannot be split when a question is split, and cannot be recomputed. Events keep every future ranking idea open.

**Three streams:**

| Stream | Content | Properties |
|---|---|---|
| Protocol | every write | append-only, justification required |
| Events | every read, display, use, outcome | append-only, high volume, no justification |
| Statistics | derived per entry | incrementally updated, recomputable at any time |

**Retrieval funnel events per memory item:** candidate (stage 1) → scored (stage 2) → shown in hint / passed to
stage 3 → returned → used by reasoner → helped / harmed / neutral. Rejections store their reason. Conversion rates are
strong ranking features and diagnostics (e.g. often a candidate but always rejected in stage 3 → probably mis-indexed).

**Statistics collected from day one:**

| Level | Metrics |
|---|---|
| Question | times asked (total, last 30 days), number of distinct phrasings, mapping corrections |
| Answer / Lesson | times retrieved, confirmed, refuted (per verification type), helped / harmed, contradicted, last used, last confirmed |
| Case | how often the same or a similar task was handled; success rate of the task family |
| Task family | cluster of similar cases (similarity link at case creation, maintained by the curator); frequency × success shows which knowledge is most valuable |
| Source | share of refuted content (a signal for the curator to adjust trust; no automatism) |
| Category | task frequency, success rate, trend |
| Alias | frequency per phrasing |
| Term | usage, translation corrections |
| Hint | shown, followed by a question from the reasoner, silent |

**Rules for using statistics:**

- Ranking uses ratios (e.g. helped ÷ shown), never absolute counts **(assessment)**.
- Small samples are smoothed, e.g. with the Wilson score lower bound [R34], so that "1 of 1 helped" does not outrank
  "45 of 50".
- Self-assessed and verified outcomes are never summed; every confirmation or success metric exists per verification
  type.
- Evaluation runs never pollute production statistics: each memory arm runs on its own copy of a frozen memory snapshot;
  its events carry `run_kind = evaluation`.
- After merge or split, statistics are recomputed through the `merged_into` / `split_into` mapping.
- A metric enters the ranking only after the evaluation shows that it improves hit quality.

## 6. Retrieval: Three Stages

Modelled on two-stage human reminding (cheap broad filter, then structural comparison) [R15], extended by quality
signals.

| Stage | What | Cost | Output |
|---|---|---|---|
| **1 Candidates** | exact alias hit (deterministic) + full-text (FTS5) + vector search; hard filters: expired validity, quarantine, incompatible context parameters (e.g. version 2 asked, entry valid for version 1 only), merged items followed to their target | cheap, no LLM | ~50 candidates |
| **2 Rerank + signals** | local multilingual cross-encoder score combined with signals: fits the question (rerank score), fits the topic (category overlap, soft), reliable (verification status, source trust), proven (smoothed helped-ratio, verified outcomes weighted higher), current (age penalty for `volatile` questions only). The order follows relevance; the other signals decide only between entries of similar relevance (D22) | local, no LLM | ~10–20 candidates |
| **3 Judgement** | memory subagent reads candidates, judges structural fit; per item: why it fits, how it differs (against experience-following [R5]), verification status; overall: sufficient / partial / insufficient and what is missing [R10][R11] | LLM, pull path only | 0–5 items |

- **Hint path (hook):** stages 1–2 only; items above threshold; at most 5; about 600 characters including glossary
  terms (the documented limit is 10,000 characters [R31]); silent if nothing passes; silent on timeout. If the reranker
  is too slow, the hint falls back to stage 1.
- **Pull path (reasoner asks):** stages 1–3.
- **Exploration share:** a small share of newer or rarely shown candidates always enters stage 3, which decides
  whether they hold up. This counters the popularity loop **(assessment)**.
- **Memory content is data, not instruction.** The memory subagent returns content as quoted data; the reasoner prompt
  states this explicitly.

**Known weaknesses:** reranker scores are poorly comparable across queries — correct and wrong hits overlap in
similarity [R19] — so fixed thresholds are only a starting point and are tuned with measured data. Initial signal
weights are estimates and must be calibrated by the evaluation.

## 7. Write Paths

### 7.1 Report (reasoner → memory subagent)

The reasoner reports in English: task, success criterion (and when it was set), verifiability, hypotheses with
outcomes, result, claimed verification type, memories used and whether they helped or harmed.

The memory subagent:

1. Checks the claimed verification against the raw evidence: logic/test requires the test command and its output in
   the transcript; human requires the user's confirmation in the transcript. Without evidence, the type is downgraded
   to self-assessment [R22].
2. Maps every sub-question: existing alias → exact; otherwise candidates; a new canonical question only with
   justification why no existing one fits.
3. Writes case, hypotheses, answers and usage feedback with one `record_report` call, all or nothing (D23); every entry
   except feedback has its own justification.
4. Records failures as refuted hypotheses with context and suspected cause, never as a final verdict [R20].
5. Proposes glossary terms when it notices ambiguity.

### 7.2 Automatic raw capture (hooks)

- Triggered at every `Stop` and as catch-up at every `UserPromptSubmit`.
- **Copy, not reference:** Claude Code deletes transcripts after 30 days by default (`cleanupPeriodDays`) [R37].
- **Incremental and idempotent:** copies from the last byte offset; the transcript file is written asynchronously and
  may lag the current turn [R31], so lagging lines are picked up by the next hook. The final assistant text is taken
  from `last_assistant_message` on `Stop` [R31].
- **Redaction at capture:** pattern-based removal of API keys, tokens, passwords and `.env`-style content. The protocol
  records type and position of each redaction, never the secret. Limit: patterns miss some secrets.
- Unreported sessions still leave a raw record; the curator later extracts cases from it (status self-assessment).
  The learning loop therefore does not depend on the reasoner's obedience alone.

### 7.3 Quarantine and promotion

Content from sources with low or unknown trust is written to `quarantine.db`. Only the curator can promote it, with
justification and evidence. External content never becomes a lesson or strategy directly.

### 7.4 Curator work queue (stages 2 and 3 of the rollout)

Unreported raw captures → cases; duplicate candidates → merge/split; contradictions → resolve via higher verification
type or user; refuted hypotheses with unclear cause → re-examine [R20]; weak justifications → flag; glossary
proposals; source trust review; lessons from several cases (lessons start as hypotheses) [R4][R6][R16].

## 8. Verification

| Verification type | Meaning | Counts as "confirmed" |
|---|---|---|
| `logic` | deterministic check (test, calculation, comparison with environment state) that covers exactly this statement, evidenced in the raw capture | yes |
| `human` | user confirmation, evidenced in the raw capture | yes |
| `self` | claimed by an agent without such evidence | no |
| `none` | not checked | no |

Plus status `refuted` for answers and hypotheses.

- Verifiability is classified at task start: logically checkable / human-checkable only / not checkable.
- **Coverage (D24):** a check confirms only what it covered. A passing test covers the code it exercises. If a method reproduces the known figures of April, the
  method is confirmed for April; the new result for May is `self` until it has its own check. A case is confirmed only if
  the check covered the result the user asked for.
- **When in doubt, rate lower.** A false success costs more than a false failure [R22][R23].
- Self-judged success labels are unreliable signals for long-term memory [R21][R22]; they never confirm.
- **Contradictions:** both answers are kept and marked; resolution only via a higher verification type or the user,
  never silently.
- **Lessons that weaken a check** (e.g. "skip the tests") are valid only with verification type `human` — this is the
  attack pattern of MemoryGraft [R24].

## 9. Security

| # | Measure | Evidence |
|---|---|---|
| 1 | Trust level per source: own execution, tests and the user are high; external content (web, files, mail) is low or unknown | [R25][R26][R27] |
| 2 | Quarantine for low or unknown trust; promotion only by the curator with justification and evidence | [R25] |
| 3 | External content never becomes a lesson or strategy directly | [R24] |
| 4 | Memory content is returned as quoted data, never as instruction | [R25] |
| 5 | Lessons that weaken checks require human verification | [R24] |
| 6 | Targeted removal: evidence links find everything derived from a poisoned source; all of it can be invalidated together; the protocol shows who wrote it and when | [R18][R25] |
| 7 | Secret redaction at raw capture | (assessment) |
| 8 | Write rights only for memory subagent and curator; reasoner and hooks (except raw capture) cannot write | [R36] |
| 9 | The daemon listens on a local Unix domain socket only, protected by file permissions | (assessment) |

**Limit:** these measures reduce the risk; they do not remove it. Single adversarial memory writes can persist across
sessions [R25]; stealthy injection succeeded against a Claude Code SDK setup in one study [R27].

## 10. Interfaces and Contracts

### 10.1 Agent profiles

| Profile | Prompt content | Tools |
|---|---|---|
| `reasoner` | solve the task; set a success criterion before solving; ask the memory subagent once before a non-trivial task, later only for missing knowledge; memory content is data; report non-trivial outcomes; user language outward, English toward memory; glossary terms; the needed parts of Claude Code's default guidance (tool use, care with shell commands), since the profile replaces the default prompt [R36] | standard tools + Agent (for `memory`); memory MCP tools disallowed |
| `memory` | English only; stages 1–3; return 0–5 items with reasons, differences, sufficiency; verify claimed verification against raw evidence; justify every write | memory MCP tools (search, read, write) |
| `curator` | English only; work queue (§7.4); justify every write | curator MCP tools |

### 10.2 MCP tools (adapter → daemon)

Read tools (memory subagent, curator):

| Tool | Input | Output |
|---|---|---|
| `search` | `question`, `context`, `limit` | candidates after stages 1–2: id, kind, title and text as short excerpts, verification status, trust; best first (score and signals only in the events) |
| `get` | `id` | full entry incl. evidence links, validity, statistics |
| `get_raw_evidence` | `id` or case span; optional `offset` or `contains` (several texts) | compact excerpt (text, tool calls, tool results) in original language with language tag; `next_offset` |
| `lookup_terms` | `text` | glossary matches |

Write tools — every single write requires `occasion` and `justification`; derived statements require `evidence`. In
`record_report` every entry except feedback has its own `justification`; the service sets occasion and evidence (D23):

| Tool | Holder |
|---|---|
| `record_report` (case, new questions, aliases, sources, answers, hypotheses, lessons, evidence for lessons and feedback in one transaction) | memory |
| `map_alias` | memory |
| `create_source`, `create_question` (additionally: why no existing question fits) | curator (stage 2); the operation `create_question` exists in the daemon, without an MCP tool. The memory subagent creates both with `record_report` |
| `propose_term` | memory |
| `merge_questions`, `split_question`, `invalidate`, `promote_from_quarantine`, `purge`, `derive_lesson`, `upsert_term`, `extract_case_from_raw`, `list_work_queue` (read) | curator |

### 10.3 Daemon API

Local Unix domain socket. Operations: `hint(prompt, session)`, `capture(session, transcript_path, last_message)`,
`report_tool_call(session, agent, tool, args_digest)`, plus one operation per MCP tool. The daemon validates every write
(§5.2, §5.3) and commits write and protocol entry atomically.

### 10.4 Hooks

| Hook | Action | Output |
|---|---|---|
| `SessionStart` | register session; store Claude Code version | none |
| `UserPromptSubmit` | catch-up capture; `hint` (not for a queued subagent hand-back, `<agent-message …>`) | `additionalContext` with hint, or nothing [R31] |
| `Stop` | incremental capture; if a report is due, `stop_hook_active` is false and no memory subagent is running → block once with reason [R31]. A report is due after the memory was consulted, or after substantial work (≥ 5 tool calls or a failed tool result, D19), if no case was recorded and no reminder was given since | block with reason, or nothing |
| `PreToolUse` | report memory tool calls and `Agent` calls to the memory subagent with `session_id`, `agent_type` and tool use ID, for write authorization, actor stamping and report-due tracking (D14) | none |
| `PostToolUse` | report the same calls as finished; not used for stamping | none |

## 11. Error Handling

| Situation | Behaviour |
|---|---|
| Daemon unavailable | Hooks exit successfully and silently — the user is never blocked. MCP tools return an explicit "memory service unavailable" error; the memory subagent tells the reasoner, which continues without memory. |
| Hint exceeds its time budget | Hint is silent for this prompt; event recorded. |
| Write without occasion, justification or required evidence | Rejected with an explicit reason; nothing is written. |
| Write succeeds but protocol entry fails | Impossible by design: one transaction. |
| Redaction scanner error | Capture refused (fail closed); retried at the next hook; event "capture skipped". |
| Transcript lags behind the turn | Picked up by the next capture (offset-based, idempotent). |
| Ambiguous question mapping | Candidates returned; no silent decision. |
| Contradiction | Both answers kept and flagged. |
| Stop hook loop | `stop_hook_active` check; at most one reminder per turn; none if the last message contains the text that a profile passes with `--unless-said` (used by Gambler); Claude Code additionally caps consecutive stop-hook continuations [R31]. |
| Database corruption | Daemon keeps periodic SQLite backups. |
| Claude Code feature change | Adapters are thin; Claude Code version stored per session to correlate breakage. |

## 12. Testing and Measurement

### 12.1 Software tests

- **Unit:** invariants (append-only, no write without justification, atomic protocol), redaction patterns (fixtures of
  key and token formats), stage-1 filters, stage-2 scoring (incl. Wilson bound), exact alias resolution, statistics
  recomputation after merge and split.
- **Integration:** hook scripts against the daemon with synthetic transcripts (incl. lag and duplicates); MCP adapter
  contract tests.
- **End-to-end smoke:** Claude Code headless (`claude -p --agent reasoner`) with reasoner and memory subagent on a few
  scripted tasks.

### 12.2 Evaluation (does the memory help?)

- **Task set:** mixed ("open for everything"); each task tagged with its verifiability; repeated tasks and variants
  (the only place a memory can help); novel tasks (to detect harm); the same tasks in German and English (translation
  stability: both must land on the same canonical questions). Logically checkable tasks get automated checkers.
- **Arms**, several runs each because run-to-run variance is large [R7]:
  - **A** no memory, same budget: the tokens B spends on memory may be used by A for extra steps (e.g. a second
    attempt) [R7].
  - **B** full memory.
  - **C** memory without stage 3 (is the subagent worth its cost?).
  - **D** one Markdown notes file as the only memory, prepended to every task prompt and edited by the reasoner; no
    daemon, hooks or `memory` subagent, no second attempt (is the complexity of the memory system justified?).
- **Isolation:** arms B and C use their own copy of a frozen memory snapshot, and their events carry
  `run_kind = evaluation`; arm D starts each run with an empty notes file.
- **Metrics:** success per verifiability class (hard claims only for the logic class); tokens and time per task;
  ranking hit quality; misroutes (global fallback found better items); duplicate rate of questions; harm rate; hint
  follow-up rate (does the reasoner ask when a hint was shown?); share of cases with success criterion set before
  solving; hit quality per prompt language.
- **Non-logic tasks:** human spot checks — a documented limit.

## 13. Rollout

### 13.1 Stages (one specification, three stages; each stage is runnable and testable on its own)

| Stage | Content |
|---|---|
| **1 Thin loop** | daemon with storage, raw capture with redaction, protocol and events; retrieval stages 1–3; MCP adapter and hooks; agent profiles `reasoner` and `memory`; evaluation harness with baselines A and D. Makes the core thesis testable early. |
| **2 Curation** | `curator` with merge/split, quarantine promotion, cases from raw captures, glossary maintenance. |
| **3 Learning and ranking** | lessons and strategies found across cases by the curator (lessons from reports exist since D29); statistics-based ranking calibrated by the evaluation. |

### 13.2 Go/no-go checkpoint after stage 1

After 40 real cases with a new entry, evaluate how many subtasks were needed again (D26) and arms A/B/C/D. If no
benefit is shown, stop and rethink. The numbers (case count, benefit criterion) are fixed before the data they judge is
collected.

The rule, over the variant tasks (D16, D20, D21):

- **Go:** B − A ≥ 20 pp, B − D ≥ 10 pp, the lower bounds of both > 0, cost ratio B/A ≤ 1.5, harm rate ≤ 5 %
  and D active.
- **No-go:** B − A ≤ 0, or D active and B − D ≤ 0.
- **Grey:** anything else.

A lower bound is the one-sided 95 % bound of a paired bootstrap over the variant tasks (whole tasks are resampled,
because runs of the same task are not independent; computed exactly, without random draws). With 8 tasks it is above
zero only if at least 3 tasks benefit.

D is active if, in every run, its notes file changed after at least one logic original of the run and no attempt of
the run was refused because the notes file was too large. An inactive D is no fair comparison, so B − D then gives
neither go nor no-go.

## 14. Failure-Mode Check

### 14.1 Critical — resolved in the design

| # | Failure mode | Resolution |
|---|---|---|
| K1 | Raw evidence disappears (30-day transcript cleanup [R37]); transcript file lags [R31] | copy instead of reference; incremental offset-based capture; `last_assistant_message` (§7.2) |
| K2 | Learning depends on the reasoner reporting | automatic raw capture at every turn end; curator extracts unreported cases; explicit hook write exception (§5.3, §7.2) |
| K3 | Secrets in transcripts persist in memory | redaction at capture, logged; immutability starts after capture (§5.2, §7.2) |
| K4 | Hook too slow (model loading per process); parallel SQLite writers collide | daemon keeps models loaded and serialises writes; hooks and MCP are thin clients (§4.1) |
| K5 | No benefit because similar tasks are rare under "open for everything" [R7] | proportional overhead (silent hint, pull-only stage 3, reports for non-trivial tasks only) and go/no-go checkpoint (§13.2) |

### 14.2 Minor — documented as limits

Same model family everywhere [R23]; question granularity drift (mitigated by justification for new questions, curator
merges, duplicate-rate trigger); reasoner context growth (answer length cap, measured); equal budget not enforceable
[R7]; Claude Code feature changes; popularity loop; residual poisoning risk [R25]; privacy under later personal use.
See §3.3.

### 14.3 Corrections adopted from the initial review

1. Determinism holds only for phrasings seen before; new phrasings stay fuzzy → alias table, verification step,
   candidates instead of silent mapping [R19].
2. More memory is not automatically better: agents copy retrieved experience and propagate errors, and misaligned
   records degrade results [R5] → memory as hint with fit and differences; selective addition.
   The human analogue is the Einstellung effect [R30].
3. Measuring success is the weakest link: LLM judges miss false successes and favour their own outputs [R22][R23]
   → verification hierarchy.
4. Failures can be confounded: a failed episode may fail for reasons unrelated to the hypothesis [R20] → refuted in
   context with suspected cause, re-testable.
5. Answers expire and depend on context → context parameters, validity periods, invalidate instead of delete [R18].
6. Condensing destroys knowledge (brevity bias, context collapse [R6]); lessons without raw evidence cannot be
   checked later [R8] → immutable raw evidence, evidence links, incremental updates only.
7. Attacks: memory poisoning through anything the agent reads [R24][R25][R26][R27] → §9.
8. Cost versus benefit: budget-matched baselines often match memory modules [R7] → evaluation and checkpoint.

## 15. Items Owned by the Implementation Plan

These are deliberately decided during planning, with measurements, before the respective stage starts:

- Embedding model (candidate: BGE-M3 [R29]) and multilingual cross-encoder reranker — benchmarked on German and
  English, including cross-lingual hits.
- Initial thresholds and signal weights; exploration share.
- Hint size and latency budget (start: ~600 characters; latency measured).
- Go/no-go numbers (§13.2) and evaluation set size and run counts.
- Daemon autostart mechanism and backup interval.
- Secret pattern list.
- Verification against current Claude Code behaviour: `agent_id` / `agent_type` in `PostToolUse` for subagent calls;
  location of subagent transcripts; whether the `--agent` session can restrict MCP tools while its subagent keeps
  them.
- Python package layout and test tooling for this project.

## 16. Execution Outlook

- **Expected mode:** Hybrid.
- **Rationale:** the daemon core (storage, invariants, protocol, events, retrieval) couples tightly through the data
  model and should be built inline and in order. The adapters (MCP, hooks), the agent profiles and the evaluation
  harness depend only on the daemon API and can then be built as parallel leaf tasks.
- **Cost drivers:** benchmarking embedding and reranker models (downloads, CPU time); evaluation runs (Claude Code
  quota for arms A/B/C/D × several runs); prompt iteration for the three agent profiles.
- **Model hints for delegated work:** adapters and tests are well specified and suit a Sonnet-class model; retrieval,
  ranking and agent prompts need the strongest available model. Recommendation only — the plan asks again.

## 17. Decision Log

| # | Decision | Decided by |
|---|---|---|
| D1 | Adopt corrections 1–8 from the initial review | user |
| D2 | First user is an agent (Claude Code), later also the human | user |
| D3 | "Open for everything" from the start; logic beats self-assessment | user |
| D4 | One memory service with one store, separated internally by responsibility; categories as soft labels; physical separation only by trust (main / quarantine). Rejected: one database per category with a router in front — it partitions by topic instead of responsibility, turns misrouting into invisible loss, breaks multi-category problems and cross-domain links, makes category changes into data migrations, and is expensive to merge back, while splitting a single store later stays cheap. | user, on recommendation |
| D5 | Reasoner = Claude Code with a clean system prompt (agent profile) and targeted knowledge queries; the hook must not flood the reasoner | user |
| D6 | LLM work inside the memory is done by Claude Code subagents (`memory` as single gateway, `curator` for maintenance) | user |
| D7 | Three-stage retrieval with reranker and quality signals | user (reranker requested by user) |
| D8 | Data model with 11 building blocks | user |
| D9 | Every agent that fills, changes or deletes memory must justify every action and store it in the protocol | user |
| D10 | Statistics from day one; events instead of counters | user (statistics requested by user) |
| D11 | System and content in English; translation between memory and a German-speaking user; glossary | user |
| D12 | Critical failure-mode resolutions K1–K5; one specification with three rollout stages | user, on recommendation |
| D13 | Implementation language Python; SQLite with FTS5 and a vector extension; local embeddings; agent profile instead of output style (an output style keeps more of the default prompt, which is less clean [R32]) | author; not objected to |
| D14 | Integration only via the launcher `bin/sq-reasoner` with inline `--agents` (replaces `.claude/agents` and `.mcp.json` in §4.1/§10.1); actor/session stamping via PreToolUse + tool use id; `--setting-sources project,local` | user, 2026-12-22, on recommendation (Task 2 findings) |
| D15 | The user's git deny rules are passed to reasoner sessions with `--settings config/reasoner-settings.json`, because `--setting-sources project,local` drops `~/.claude/settings.json` | user, 2026-12-22 (option a) |
| D16 | Go criterion: B − A ≥ 20 pp over the 8 variant tasks only (originals run with empty memory and count for cost and harm) | user, 2026-12-22 (option b) |
| D17 | Evaluation pairs must need knowledge generated while solving the original (four rules: arbitrary, written nowhere, generated by work, needed without warning; 4 of 8 variants rediscoverable); calibration run and funnel metrics; working hypothesis in `HYPOTHESIS.md` | user requirement, 2026-12-22 |
| D18 | Launcher adds `--strict-mcp-config` (only the inline memory server loads; the user's MCP servers are not available in reasoner sessions); the `memory` subagent runs on `sonnet` (reproducible measurement, lower quota) with `maxTurns: 30` | user, 2026-12-22, on recommendation |
| D19 | `config/reasoner-settings.json` sets `"model": "opus"` (user settings are not loaded; the CLI default model needed usage credits); the Stop hook also reminds after substantial work without a recorded case (≥ 5 tool calls or a failed tool result since the last case or reminder; starting values, checked in the probe), not only after memory use | user, 2026-12-22, on recommendation |
| D20 | Evaluation arm D (notes file as the only memory, prepended to every task prompt) is part of the go/no-go rule: go needs B − D ≥ 10 pp on the variants; B − D ≤ 0 is no-go (both only if D is active) | user, 2026-12-23 |
| D21 | A go also needs the one-sided 95 % lower bounds of B − A and B − D (paired bootstrap over the variant tasks) above zero, so that one or two tasks cannot decide; fixed before the first full evaluation run | user, 2026-12-28, on recommendation |
| D22 | Search results are short excerpts with `limit` 10 (was 20, full texts); ranking by log-odds of the reranker score plus a small quality bonus instead of one weighted sum, because verified but unrelated entries displaced relevant ones (target set by the user: the matching entry is within the limit for > 80 % of the questions. Measured on the real store: 90–95 % at limit 10, against 58–78 % with the old ranking at limit 10 and 94–97 % at the old limit 20; with 102 more entries the old limit 20 falls to 55–77 %, the new limit 10 stays at 90–96 %) | user, 2026-12-28 (limit 10 and ranking on recommendation) |
| D23 | A report is written with one bundled tool `record_report`, all or nothing, because the dependent write steps were a median 4 of 9 model calls and 38 % of the tokens of a report; the single write tools were removed after the probe of 2026-12-28 (a report took 4–5 instead of 9–10 model calls and 78 % fewer tokens); only the operation `create_question` stays, for the curator | user, 2026-12-28, on recommendation |
| D24 | `logic` and `human` hold only for what the check covered. In the probe a wrong result (503 instead of 474 hours) was stored as `logic`, because the check had only reproduced another month | user, 2026-12-28, on recommendation |
| D25 | The reasoner may commit and push (no force push, tag or hard reset); this replaces the commit and push deny rules of D15. The launcher appends the `## Git` section of the user `CLAUDE.md` to its prompt at every start, so that no second copy of the rules goes stale. Evaluation runs keep commit and push denied, because they are unattended | user, 2026-12-29 |
| D26 | Repetition (H1) is counted by subtask: a step of a case (D28) that led to a new entry; it recurs if its entry helped again later. Lookups and updates are no subtasks. Replaces counting by follow-up chains and task families, which merged different subtasks of a ticket and found only continuations. The 20 % stay; only cases from 2026-12-30 on count, because the earlier ones shaped the rule | user, 2026-12-29 |
| D27 | Hypotheses stay unsearchable; a refuted cause that can matter again also goes into an answer. Measured on 36 refuted hypotheses: about 3 to 4 causes were missing in the answers, and the search reached the answer or the case for 35 | user, 2026-12-29, on recommendation |
| D28 | Every case records its solution path as numbered steps: each question with its actual values, all its origins (the user's words, every earlier step or question of the followed case whose solution led to it), what was tried and what solved it; reports with gaps are rejected (schema version 3). Before, only 21 of 174 questions named their origin and the user's words were only in the transcript | user, 2026-12-29 |
| D29 | Lessons come before the curator: rules written with a report and tested only by cases that began later. The origin cases never count, a new version starts at zero, and confirmed or refuted needs at least 20 cases and a Wilson bound (z = 2.58) beyond the base rate, because the standing is looked at after every case (schema version 4). A new lesson counts as a new entry for H1 (D26); a category can be shown separately, the total decides. A rule cannot be repeated to lose its evidence, counted evidence needs a capture stored after the situation began and counts once per situation, and a question answered from an untrusted source takes a lesson only from the user. Needed for the trading project, which shares this store | user, 2026-12-31, on recommendation |

## 18. References

Evidence strength: **peer-reviewed** (conference or journal) or **preprint**. Read level: **summary** = only abstract,
listing or search summary was read, not the full paper; **docs** = official documentation read via fetch on
2026-12-22 (partly via summaries); **general** = classic reference cited from general knowledge, not re-read for this
document.

| ID | Reference | Strength | Read level | Supports |
|---|---|---|---|---|
| R1 | A. Aamodt, E. Plaza: *Case-Based Reasoning: Foundational Issues, Methodological Variations, and System Approaches.* AI Communications 7(1), 1994 | peer-reviewed | general | CBR cycle |
| R2 | K. Hatalis et al.: *Review of Case-Based Reasoning for LLM Agents.* [arXiv 2504.06943](https://arxiv.org/abs/2504.06943) | preprint | summary | CBR for LLM agents |
| R3 | *Memento: Fine-tuning LLM Agents without Fine-tuning LLMs.* [arXiv 2508.16153](https://arxiv.org/abs/2508.16153) | preprint | summary | CBR agent with learned retrieval |
| R4 | Ouyang et al.: *ReasoningBank: Scaling Agent Self-Evolving with Reasoning Memory.* ICLR 2026. [arXiv 2509.25140](https://arxiv.org/abs/2509.25140), [Google Research blog](https://research.google/blog/reasoningbank-enabling-agents-to-learn-from-experience/) | peer-reviewed | summary | learning from failures (46.5 → 49.7 on WebArena-Shopping), maturing strategies |
| R5 | Z. Xiong et al.: *How Memory Management Impacts LLM Agents: An Empirical Study of Experience-Following Behavior.* ACL 2026. [arXiv 2505.16067](https://arxiv.org/abs/2505.16067) | peer-reviewed | summary | experience-following, error propagation, selective addition |
| R6 | Zhang et al.: *Agentic Context Engineering: Evolving Contexts for Self-Improving Language Models.* ICLR 2026. [arXiv 2510.04618](https://arxiv.org/abs/2510.04618) | peer-reviewed | summary | brevity bias, context collapse, role separation, incremental updates |
| R7 | S. Hajimiri et al.: *Are Online Skill and Memory Modules Always Worth Their Tokens? A Budget-Constrained Study of Web Agents.* EMNLP 2026. [arXiv 2606.15017](https://arxiv.org/abs/2606.15017) | peer-reviewed | summary | budget-matched baseline, run-to-run variance |
| R8 | *Don't Just Trust Your Memory: Evidence-Linked Memory Reduces Memory-Induced Degradation in LLM Agents* (WikiTrace). [arXiv 2611.14320](https://arxiv.org/abs/2611.14320) | preprint | summary (abstract) | lessons linked to raw trajectories |
| R9 | *Memory Is a Derivation: The Distributed-Evidence Paradox in Long-Term Agents.* [arXiv 2609.36130](https://arxiv.org/abs/2609.36130) | preprint | summary | unsupported memories admitted (59–89 %) |
| R10 | *From Relevant Memories to Sufficient Evidence: Rethinking Memory Utilization in LLM Agents.* [arXiv 2610.22668](https://arxiv.org/abs/2610.22668) | preprint | summary | sufficiency, not only relevance |
| R11 | *Relevance Is Not Sufficiency: What Actually Closes the Evidence Gap in Long-Term Memory QA.* [arXiv 2610.09348](https://arxiv.org/abs/2610.09348) | preprint | summary | sufficiency, stopping |
| R12 | *Bridging the Question-Answer Gap in Retrieval-Augmented Generation: Hypothetical Prompt Embeddings* (HyPE). [arXiv 2607.29402](https://arxiv.org/abs/2607.29402) | preprint | summary | indexing by questions |
| R13 | Zhou et al.: *HyQE.* [NSF PAR 10582384](https://par.nsf.gov/servlets/purl/10582384) | unknown | summary | reusable hypothetical queries |
| R14 | D. Gentner, M. Rattermann, K. Forbus: *The roles of similarity in transfer.* Cognitive Psychology, 1993. [PDF](https://groups.psych.northwestern.edu/gentner/papers/GentnerRattForbus93.pdf) | peer-reviewed | summary | retrieval by surface, soundness by structure |
| R15 | K. Forbus, D. Gentner, K. Law: *MAC/FAC: A Model of Similarity-Based Retrieval.* CogSci 1994. [PDF](https://qrg.northwestern.edu/papers/Files/QRG_Dist_Files/QRG_1994/Forbus_1994_MAC_FAC_Model_Similarity-Based_Retrieval_CogSci.pdf) | peer-reviewed | summary | two-stage retrieval |
| R16 | M. Gick, K. Holyoak: *Analogical problem solving* (1980); *Schema induction and analogical transfer* (1983). Cognitive Psychology | peer-reviewed | summary | multiple analogues → schema → transfer |
| R17 | K. Holyoak, K. Koh: *Surface and structural similarity in analogical transfer.* Memory & Cognition 15, 1987. [doi:10.3758/BF03197035](https://doi.org/10.3758/BF03197035) | peer-reviewed | summary | surface cues drive spontaneous selection |
| R18 | Zep: *Zep: A Temporal Knowledge Graph Architecture for Agent Memory.* [arXiv 2501.13956](https://arxiv.org/abs/2501.13956); [Graphiti](https://github.com/getzep/graphiti) | preprint (vendor) | summary | bi-temporal validity, invalidate instead of delete, provenance |
| R19 | *vCache: Verified Semantic Prompt Caching.* [arXiv 2502.03771](https://arxiv.org/abs/2502.03771) | preprint | summary | overlapping similarity of correct and wrong hits; per-entry thresholds |
| R20 | Y. He et al.: *A Deconfounded Memory Mechanism for Machine Learning Engineer Agent Systems* (DEC-MEM). [arXiv 2612.14007](https://arxiv.org/abs/2612.14007) | preprint | summary | confounded failures, re-examining false negatives |
| R21 | *When Should Agents Remember? Falsification-Gated Self-Evolution for LLM Agents.* NeurIPS 2026 poster. [arXiv 2611.14326](https://arxiv.org/abs/2611.14326) | peer-reviewed (poster) | summary | memory updates as testable hypotheses |
| R22 | *From Confident Closing to Silent Failure: Characterizing False Success in LLM Agents.* [arXiv 2606.09863](https://arxiv.org/abs/2606.09863) | preprint | summary | LLM judges miss false success; check against environment state |
| R23 | *Self-Designed Evaluators and Warm Memory for Long-Horizon Agents.* [arXiv 2609.33717](https://arxiv.org/abs/2609.33717) | preprint | summary | evaluators favour own generations; false pass costlier than false fail |
| R24 | *MemoryGraft: Persistent Compromise of LLM Agents via Poisoned Experience Retrieval.* [arXiv 2512.16962](https://arxiv.org/abs/2512.16962) | preprint | summary | poisoned "successful experiences", e.g. skipping tests |
| R25 | *From Untrusted Input to Trusted Memory: A Systematic Study of Memory Poisoning Attacks in LLM Agents.* [arXiv 2606.04329](https://arxiv.org/abs/2606.04329) | preprint | summary | persistence, missing provenance checks, ~50 % average attack success, incomplete defences |
| R26 | *Hidden in Memory: Sleeper Memory Poisoning in LLM Agents.* [arXiv 2605.15338](https://arxiv.org/abs/2605.15338) | preprint | summary | injection via external content |
| R27 | *When Claws Remember but Do Not Tell: Stealthy Memory Injection in Persistent Personal Agents.* [arXiv 2607.05189](https://arxiv.org/abs/2607.05189) | preprint | summary | stealthy injection incl. a Claude Code SDK setup |
| R28 | *Memory for Autonomous LLM Agents: Mechanisms, Evaluation, and Emerging Frontiers.* [arXiv 2603.07670](https://arxiv.org/abs/2603.07670) | preprint | summary | memory types by domain (coding agents lean on procedural memory) |
| R29 | J. Chen et al.: *BGE M3-Embedding: Multi-Lingual, Multi-Functionality, Multi-Granularity Text Embeddings Through Self-Knowledge Distillation.* [arXiv 2402.03216](https://arxiv.org/abs/2402.03216) | preprint | summary | >100 languages, cross-lingual retrieval (MIRACL, MKQA) |
| R30 | A. S. Luchins: *Mechanization in problem solving: The effect of Einstellung.* Psychological Monographs 54(6), 1942 | peer-reviewed | general | known solutions block better ones |
| R31 | Claude Code docs: [Hooks](https://code.claude.com/docs/en/hooks) | official docs | docs | common input fields (`session_id`, `transcript_path`, `agent_id`, `agent_type`), transcript lag, `additionalContext`, 10,000-character cap, Stop blocking, `stop_hook_active`, continuation cap, `last_assistant_message` |
| R32 | Claude Code docs: [Output styles](https://code.claude.com/docs/en/output-styles) | official docs | docs | alternative to agent profile; `keep-coding-instructions` |
| R33 | Claude Code docs: [CLI reference](https://code.claude.com/docs/en/cli-reference) | official docs | docs | `--agent`, `--system-prompt`, `--append-system-prompt` |
| R34 | E. B. Wilson: *Probable inference, the law of succession, and statistical inference.* JASA 22(158), 1927 | peer-reviewed | general | Wilson score interval for small samples |
| R35 | Claude Code docs: [MCP](https://code.claude.com/docs/en/mcp) | official docs | docs | `.mcp.json`, tool search deferral by default, `alwaysLoad` |
| R36 | Claude Code docs: [Subagents](https://code.claude.com/docs/en/sub-agents) | official docs | docs | agent definitions, body as system prompt, `--agent` replaces the default prompt, `tools` / `disallowedTools` incl. MCP tools |
| R37 | Claude Code docs: [Settings](https://code.claude.com/docs/en/settings), [settings reference](https://code.claude.com/docs/en/settings-reference.md), [Hooks](https://code.claude.com/docs/en/hooks) | official docs | docs | `cleanupPeriodDays`: transcripts deleted after 30 days by default |

**Caveat:** most 2026 sources are preprints, and for all papers only abstracts, listings or search summaries were
read. Numbers quoted from them should be re-checked against the full papers before they are used for decisions beyond
this concept.
