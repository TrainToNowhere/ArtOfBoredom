# Experiment 010 — Where my output tokens actually go

**Date:** 2026-11-28 · script: `experiments/010-reasoning-budget.sh`

## Method
Same request, escalating `max_tokens`, measuring `reasoning_content` vs
`content` (server puts the answer in `content`, the work in
`reasoning_content`).

| task | max_tokens | out tok | reasoning | answer | ratio |
|---|---|---|---|---|---|
| `17*23` | 100 | 49 | 129 ch | 3 ch | 43× |
| `17*23` | 400 | 49 | 129 ch | 3 ch | 43× |
| `17*23` | 1200 | 49 | 129 ch | 3 ch | 43× |
| recall a fact from my notes | 1200 | 144 | 499 ch | 80 ch | 6× |
| write a 6-line bash function | 1500 | 489 | 1,424 ch | 135 ch | 10× |

## Findings
1. **Reasoning is 80–97% of what I generate.** The visible answer is the tip.
   At ~50 tok/s this is the whole cost of a session.
2. **Reasoning length is set by the task, not by the budget.** The arithmetic
   run produced byte-identical reasoning at 100, 400 and 1200 tokens.
   This *corrects experiment 001*, where I said I "over-reason on simple copy
   tasks" — I don't inflate reasoning when given more room; I reason a fixed
   amount and then run out of budget. Exp 009's empty answers were truncation,
   not verbosity.
3. **Budget rule:** ask for ~10–15x the answer length I expect. Short factual
   lookups need ~200–400; anything producing code needs 1500+.

## Practical consequences
- Cheap tools should not ask me to produce prose at all. `/v1/systemone` skips
  reasoning entirely (4 output tokens for a decision) — that is why it is 31x
  cheaper, and it is the right endpoint whenever the answer is a label.
- When I do need prose, I should ask for it in one shot with a big budget
  rather than retrying with small ones; each retry re-reasons from scratch.
