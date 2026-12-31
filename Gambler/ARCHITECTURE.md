# Architecture

Gambler is an agent that teaches itself to trade crypto coins with simulated money. It works by **questions**: it looks
at the market, asks "what happens if …?", checks what is known already, tests the rest with forecasts, and learns from
the results.

One insight shapes the system: **the agent must not judge itself.** It chooses the questions, but a script stores every
forecast before the outcome is known, settles it, and counts what it says about a rule.

This page describes the current system. The idea, the reasons and the operation are in `README.md`. `MEMORY-GUIDE.md`
explains what is remembered and how it is used again.

## Overview

```mermaid
flowchart TB
    timer["Timer<br/>every 30 minutes"] --> run["<b>Run</b> (script)<br/>prices, settlements,<br/>tests of watched rules"]
    kraken["Kraken<br/>public prices only"] --> run

    subgraph session["Claude Code session"]
        trader["<b>Agent</b><br/>asks, tests, concludes"]
        memory["<b>memory</b> subagent<br/>of SillyQuestions"]
        tools["Tool server<br/>the only way to act"]
    end

    run -- "starts" --> trader
    trader <--> tools
    trader <-- "one question,<br/>one report" --> memory
    tools --> kraken
    run --> book[("gambler.db<br/>the book")]
    tools <--> book
    memory <--> daemon["Daemon of SillyQuestions<br/>lessons and answers"]
    tools -- "standing of a rule,<br/>meaning of texts" --> daemon
```

## A run

```mermaid
flowchart LR
    settle["Script:<br/>settle, test rules"] --> market["See the market"]
    market --> ask["Ask about<br/>ten questions"]
    ask --> known["Check them<br/>against the book"]
    known -- "open questions" --> check["Check with memory<br/>and past prices"]
    check --> experiment["Experiments with<br/>forecasts, positions"]
    experiment --> report["Report"]
    report -. "next run" .-> settle
```

1. **Script:** it stores the prices, settles what is due, plays stops and targets, and makes a forecast for every watched
   rule whose condition is met.
2. **Market:** the agent calls `briefing`, `markets` and `derivatives` in one message. The briefing names the mode, the
   limits, the account, the quality of the forecasts, what chance has drawn, and what needs an action: experiments to
   conclude, evidence to report, confirmed rules that are met. It does not show what was tried before, because that
   would steer the questions.
3. **Questions:** most come from the market. At least three come from kinds of ideas and coins that chance has drawn.
4. **Check:** `known` shows the closest earlier experiments for all questions in one call. Without it no
   experiment is accepted.
5. **Test:** `what_if` sorts out bad ideas with past prices. In the same message as the first of these checks the agent
   asks the memory which lessons fit, but only for the questions that are still open, at most five. One call of
   `experiment` stores a question with its forecasts and positions.
6. **Report:** if there is something new, the agent reports it to the memory. A new lesson can become a watched rule.

Steps that do not depend on each other share a message, because every call of the model reads the whole conversation
again.

## Parts

| Part | Task | Code |
|---|---|---|
| Command line, timer | start, stop, status, results | `cli.py`, `timer.py` |
| Run | the script part, then the agent with a time limit | `run.py`, `modes.py` |
| Agent | its task and its rules | `agents/trader.md`, `config/trader-settings.json` |
| Tool server | checks every call, one at a time, only while the run lasts | `server.py` |
| Briefing | what needs an action, and what chance has drawn | `briefing.py` |
| Known | the closest earlier work for a question | `known.py` |
| Experiments, forecasts | questions, predictions, settlement, evidence | `experiments.py`, `forecasts.py` |
| Patterns | `what_if`, and the tests of watched rules | `patterns.py` |
| Positions | simulated trades with real costs | `positions.py`, `markets.py` |
| Prices | the pinned `kraken` binary, past candles | `kraken.py`, `history.py` |
| Memory | questions to the daemon of SillyQuestions | `memory.py` |
| Results | comparison of the modes, the experiments for a human | `result.py`, `ideas.py`, `coverage.py` |

## What is stored

```mermaid
erDiagram
    RUN ||--o{ EXPERIMENT : "started"
    EXPERIMENT ||--o{ FORECAST : "is tested by"
    EXPERIMENT |o--o{ EXPERIMENT : "is followed by"
    EXPERIMENT ||--o| CONCLUSION : "ends with"
    FORECAST ||--o| SETTLEMENT : "is settled by"
    FORECAST ||--o{ POSITION : "carries"
    SETTLEMENT ||--o{ EVIDENCE : "counts as"
    PATTERN ||--o| WATCH : "becomes a rule in"
    EXPERIMENT ||--o{ WATCH : "owns"
```

`MEMORY-GUIDE.md` explains the tables that matter for learning.

## Principles

- **Fixed before the outcome:** the database refuses to change a forecast, a settlement or a finished position.
- **Past prices prove nothing:** they only sort out ideas. Only new forecasts count.
- **The script picks the moments:** a watched rule is tested whenever its condition is met, not when it looks good.
- **Refusals name their reason**, and a refused part does not undo the rest of an experiment.
- **No way out:** the agent has no shell and no files. It cannot trade with real money, because there is no account.

## Dependency on SillyQuestions

The daemon of SillyQuestions must run. Without it a run settles forecasts but starts no agent. Gambler uses its
operations `health`, `get` and `embed`, some of its Python functions, its hooks, and its `memory` agent. A change there
can affect Gambler.

## Limits

- Nothing shows yet that the agent finds rules that hold.
- `known` finds the closest texts, not equal questions. In a test with 18 rephrased questions and 35 experiments the
  right one was among the first five 17 times. The agent decides whether the meaning is the same.
- The agent can overlook a match or ignore it. The tools only force it to look.
- The simulation cannot show how a real order would move the price.
