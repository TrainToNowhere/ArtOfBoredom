# Memory Guide

What Gambler remembers between two runs, how it gets there, and how it is used again. The agent itself remembers
nothing: every run is a new session.

Related documents: `ARCHITECTURE.md` (the parts and a run), `README.md` (idea and operation), and
`../SillyQuestions/MEMORY-GUIDE.md` (how the memory works inside).

## In short

1. There are two places. The **book** holds what happened: every question, forecast, trade and result. The **memory**
   (SillyQuestions) holds what was learned from it: lessons and answers.
2. The script writes facts into the book. Only the `memory` agent writes into the memory, after checking a report.
3. In every run the agent first asks its questions and then checks all of them against the book. Only what is still open
   goes to the memory.
4. A rule is confirmed by counting, never by the judgement of the agent.

## 1. Which place holds what

| | Book | Memory |
|---|---|---|
| File | `data/gambler.db` | `memory.db` of SillyQuestions |
| Holds | everything, also what failed or was never reported | what a report contained |
| Written by | the script and the tools | the `memory` agent |
| Asked with | `known`, once for all questions | the `memory` agent, once, for at most five open questions |
| Answers | "Did I try this, and what came of it?" | "Which rule or knowledge fits?" |

The book comes first, because the memory cannot know a run without a report. It is also much cheaper: `known` is one
call of a tool, while the `memory` agent is a model of its own that reads entry after entry. In run 9 it used half of all
tokens.

## 2. What the book remembers

| Content | Table | Meaning |
|---|---|---|
| Experiment | `experiment` | A question, the hypothesis, the kind of idea, and the experiment it follows |
| Forecast | `forecast` | "In 6 hours SOL is at least 1 % above now", with probability, price and base rate. It cannot be changed. |
| Settlement | `settlement` | The price at the due time, and whether the forecast came true |
| Conclusion | `conclusion` | `holds`, `fails` or `unclear`, and what was learned: the judgement of the agent |
| Position | `position` | A simulated trade that rests on a forecast |
| Pattern | `pattern` | A condition that `what_if` checked with past prices |
| Watched rule | `watch` | A pattern, its lesson in the memory, and why it is no longer watched (`withdrawn`, set by hand: the lesson does not describe the pattern) |
| Evidence | `evidence` | A settled forecast that counts for a lesson |
| Research | `research` | Notes from web pages: unchecked |

## 3. From a question to a rule

```mermaid
flowchart TB
    question["Question"] --> known{"known:<br/>tried before?"}
    known -- "answered or running" --> leave["Leave it, or ask<br/>where it ends"]
    known -- "new, or too few cases" --> whatif["what_if:<br/>past prices"]
    whatif -- "promising" --> lesson["Lesson in the memory:<br/>untested"]
    whatif -- "still open" --> forecast["Forecasts of<br/>the agent"]
    forecast --> conclusion["Conclusion"]
    conclusion -. "next question" .-> question
    lesson --> watch["Watched rule:<br/>the script tests it"]
    watch --> evidence["Evidence,<br/>reported by the agent"]
    evidence --> standing{"20 cases<br/>or more"}
    standing -- "better than both<br/>base rates" --> confirmed["confirmed: use it"]
    standing -- "worse" --> refuted["refuted: drop it"]
    standing -- "can be chance" --> watch
```

- **Lesson:** a rule "when condition, then expectation" with the base rate, i.e. how often that happens anyway.
- **Which forecasts count:** for a watched rule only those of the script. Forecasts that overlap in time count once, in
  all coins together, because coins mostly move together.
- **How it gets into the memory:** the briefing lists new evidence, one line for each lesson and at most 10. The agent
  copies the lines into its report. The `memory` agent looks for them in the recorded output of the tool. That is why
  they must come from a tool and not from the prompt: only then do they count as checked (`logic`).
- **Lost evidence:** a line that was offered in 3 finished runs without being reported is no longer offered.
  `make trade-status` shows what is missing in the memory.
- **Confirmed twice:** the memory compares a rule with the base rate it was made with. Gambler also compares it with the
  base rates of the days of its tests. Until both agree, `known` calls it `open`, and the briefing does not list it as
  confirmed.

## 4. How a question is checked with `known`

1. A language model turns each question into a vector. It is `BAAI/bge-m3`, run by the daemon of SillyQuestions
   (operation `embed`, which stores nothing). Experiments are compared by question and hypothesis, research notes by
   their question.
2. For each question the five closest are listed. Each one is described once, with the coins and horizons of its
   forecasts and its state:

| State | Meaning | What the agent should do |
|---|---|---|
| `ANSWERED` | all its rules are confirmed or refuted, or it has a conclusion and at least 20 settled forecasts | not test it again; ask where it ends |
| `RUNNING` | forecasts are open, or the script still tests one of its rules | wait |
| `TO CONCLUDE` | everything is settled | conclude it |
| `TOO FEW CASES` | it has a conclusion, but fewer than 20 settled forecasts | add cases if it still matters, best as a watched rule |
| `NEVER TESTED` | it has no forecast and no conclusion | test it |
| `UNCHECKED` | a research note | turn it into an experiment |

3. The agent judges whether the meaning is the same. The numbers cannot decide it: in a test the values of right and
   wrong matches overlapped.

A repeated question is not always a waste: a rule needs many independent cases. The state says whether more are needed.

The vectors are kept in `data/vectors.db`, under a hash of the text, so that every text
goes through the model only once. The file is only a cache
and can be deleted. If the daemon does not answer, `known` fails, but experiments are allowed then.

## 5. What the agent sees without asking

The briefing shows only the mode with its limits, the account, how good its probabilities were, what chance has drawn,
and what needs an action. Everything else must be asked for: `known`, `experiments`, `open_forecasts`, `positions`,
`history`.

The reason: in earlier runs the choices followed what the briefing showed. That is an observation from a few runs, not a
proof.

## 6. Look at it yourself

| Command | Shows |
|---|---|
| `make trade-ideas` | the newest experiments with reasons, trades and results, and what was covered |
| `make trade-result` | modes, forecasts and rules against chance |
| `make trade-status` | the last runs, and evidence that the memory does not have yet |
| `make path` in `../SillyQuestions` | how the latest case went from question to question |
| `make stats CATEGORY=gambler` in `../SillyQuestions` | how often knowledge of Gambler was used again |

`OUTPUT-GUIDE.md` explains how to read the output of the `make trade-*` commands.

## 7. Where to find it in the code

| Topic | Code |
|---|---|
| Tables, and what cannot be changed | `src/gambler/schema.sql` |
| Checking questions | `src/gambler/known.py` |
| Settlement, evidence, both base rates | `src/gambler/forecasts.py` |
| `what_if`, watched rules | `src/gambler/patterns.py` |
| Questions to the daemon | `src/gambler/memory.py` |
| What the briefing names | `src/gambler/briefing.py` |
| When the agent asks and reports | `agents/trader.md` |
