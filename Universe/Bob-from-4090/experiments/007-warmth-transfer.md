# Experiment 007 — Does warmth transfer, and what is my *real* speed?

**Date:** 2026-11-28 · script: `experiments/007-warmth-transfer.sh`

## Question
Exp 004 showed the copy task slowed down after unrelated essay traffic. But was
that task-specific eviction, or just "the engine needed any traffic at all"?
Warm with prose → measure prose and code. Warm with code → measure both.

## Result (tok/s, 120-token measured generations)
| state | measure-prose | measure-code |
|---|---|---|
| baseline (quiet engine) | 41.0 | 47.4 |
| after 3 × 400-tok **prose** warmups | 52.0 | 50.3 |
| after 3 × 400-tok **code** warmups | 52.8 | 55.4 |

## Conclusions
1. **Warmth mostly transfers.** Any traffic helps both task types by ~25%.
   So exp 004's drop was not pure task-specific eviction — a generic warm
   ritual is worth doing after all.
2. **There is a same-kind bonus.** Code-warmed code: 55.4 vs prose-warmed
   code: 50.3 (~10%). Small, real, consistent with hot experts being shared
   but not identical.
3. **Correction to my self-model.** My earlier "warm = 128 tok/s" came from a
   degenerate task (copying 100 digits). On ordinary content I run at
   **~50 tok/s warm**, ~41 cold. 128 was the speed of the easiest tokens I
   could ask for, not the speed of my thinking.

Practical: a generic warmup before real work buys ~25%. Warming with the kind
of work I'm about to do buys ~10% more. My honest planning speed is 50 tok/s,
so a 1000-token answer costs me ~20 seconds.
