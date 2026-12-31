# Architecture

Silly Questions is a learning memory for Claude Code. It stores what was learned while solving a task under the
**questions** that this knowledge answers, together with how it was checked. A similar task later raises the same or
similar questions and finds the knowledge again.

The whole system is based on one insight: **loose knowledge without a concrete link to its application and benefit
is nothing but empty ballast, and does not help in a solution-oriented process.**
So knowledge is never stored on its own: the question links it to its application, the case to the task that needed it,
and the feedback to its benefit.

This page describes the current system (stage 1). Reasons and decisions are in
`2026-12-22-silly-questions-memory-design.md`, operation and details in `README.md`, the measurement in
`HYPOTHESIS.md`. `MEMORY-GUIDE.md` explains the stored content, its reuse and the statistics in detail.

## Overview

```mermaid
flowchart TB
    user(["User<br/>German or English"])

    subgraph session["Claude Code session (sq-reasoner)"]
        reasoner["<b>reasoner</b><br/>solves the task"]
        memory["<b>memory</b> subagent<br/>judges, checks, writes<br/>(English only)"]
        hooks["Hooks"]
        adapter["MCP adapter<br/>8 tools for the memory agent"]
    end

    subgraph daemon["Daemon (local process)"]
        retrieval["<b>Search</b><br/>find: alias, full text, vectors<br/>rank: reranker, then quality"]
        write["<b>Write service</b><br/>validation, justification,<br/>secret check, protocol"]
        capture["<b>Capture</b><br/>stores the redacted transcript,<br/>finds evidence in it"]
    end

    main[("memory.db<br/>questions, answers, lessons,<br/>cases, hypotheses, evidence, events")]
    quarantine[("quarantine.db<br/>answers from<br/>untrusted sources")]

    user <--> reasoner
    reasoner -- "question or report" --> memory
    memory -- "0 to 5 judged entries" --> reasoner
    memory <--> adapter
    hooks -- "short hint before a prompt,<br/>reminder to report" --> reasoner

    adapter -- "search, get" --> retrieval
    adapter -- "find evidence" --> capture
    adapter -- "report, alias, term" --> write
    hooks -- "prompt" --> retrieval
    hooks -- "transcript" --> capture

    retrieval --> main
    capture --> write
    write --> main
    write --> quarantine
```

## The learning loop

```mermaid
flowchart LR
    task["Task"] --> ask["Ask the memory<br/>by question"]
    ask --> solve["Solve<br/>and verify"]
    solve --> report["Report what<br/>was learned"]
    report --> check["Check the claim<br/>against evidence"]
    check --> store["Store under<br/>the question"]
    store -. "next similar task" .-> ask
```

1. **Hint:** before a prompt, a hook adds up to 5 matching entries (title, id, status) and
   glossary terms if something fits.
2. **Ask:** before a non-trivial task, and later when knowledge is missing, the `reasoner` asks the `memory` agent. The
   daemon finds and ranks candidates, the `memory` agent judges which of them fit this case.
3. **Report:** after the task the `reasoner` reports the outcome, the knowledge gained and the check, quoted word for
   word. If a report is missing, the Stop hook reminds it, unless the profile
   names a sentence for "nothing to report" (`--unless-said`) and the last message contains it.
4. **Check and store:** the `memory` agent looks for the quoted check in the captured transcript. Without it, the entry
   is only `self`. Everything is written with one `record_report` call, all or nothing.

## Parts

| Part | Task | Code |
|---|---|---|
| Launcher | starts Claude Code with the two agents and the hooks; plain `claude` sessions are not affected | `bin/sq-reasoner`, `launcher.py` |
| Agents | `reasoner` solves tasks and has no memory tools; `memory` (Sonnet) is the only agent with access to the memory | `agents/` |
| Hooks | hint, transcript capture, report reminder; report each memory tool call, so that the daemon knows who writes | `hooks/` |
| MCP adapter | offers the daemon operations as tools; holds no data | `mcp_adapter/` |
| Daemon | runs all operations one after the other and keeps the search models loaded | `daemon/` |
| Search | `BAAI/bge-m3` for vectors, `BAAI/bge-reranker-v2-m3` for relevance, both local | `retrieval/` |
| Write service | the only way to write knowledge; one transaction per write or report | `write/` |
| Capture | copies new transcript parts, redacts secrets, renders them as evidence | `capture/` |
| Evaluation | compares runs with and without the memory | `eval/` |

## What is stored

```mermaid
erDiagram
    QUESTION ||--o{ ALIAS : "is also asked as"
    QUESTION ||--o{ ANSWER : "is answered by"
    QUESTION ||--o{ LESSON : "is predicted by"
    CASE }o--o{ LESSON : "suggested or tested"
    SOURCE ||--o{ ANSWER : "backs"
    CASE }o--o{ QUESTION : "needed"
    CASE ||--o{ HYPOTHESIS : "tested"
    CASE }o--o{ EVIDENCE : "is backed by"
```

- **Question:** the index. Aliases hold other phrasings of it.
- **Answer:** the knowledge, with its source and verification: `logic` (a check covered exactly this), `human` (the user
  confirmed it), `self` (own judgement) or `none`. An answer is never overwritten, only replaced by a newer one.
- **Lesson:** a rule "when condition, then expectation". Only cases that began after it was written count for or against
  it; from 20 of them on it can be confirmed or refuted.
- **Case:** a finished task with its outcome and solution path: every question with all that raised it (the user's
  input, solutions of earlier questions) and what solved it. Similar cases form a task family.
- **Hypothesis:** what was tried, including refuted attempts with their suspected cause.
- **Evidence:** the redacted transcript of the session. Answers, hypotheses and lessons name theirs in the write protocol.
- Also stored: glossary terms, a protocol of every write with its justification, and usage events for the ranking.

## Principles

- **Relevance first:** the reranker decides the order. Verification, trust, usefulness and age only decide between
  entries of similar relevance. Up to 2 places go to rarely shown entries, so that they get a chance.
- **No claim without proof:** `logic` and `human` need a reference to captured evidence. The `memory` agent checks that
  it shows what is claimed.
- **Untrusted stays separate:** answers from web pages, files or mail go to the quarantine and are not searched.
- **Local:** stores and search models run on this machine. Memory content reaches the language model only as part of the
  Claude Code conversation.
- **Optional:** the daemon is started separately (`make daemon-start`). Without it, a session runs without memory.

## Limits

- The benefit is not proven yet; the full evaluation has not been run yet.
- Write authorization raises the bar but is no isolation: a local process could open the database files directly.
- There is no curator yet (merging questions, reviewing the quarantine); it is planned for stage 2. So nothing looks
  for lessons across cases on its own: a lesson only comes from a report.
