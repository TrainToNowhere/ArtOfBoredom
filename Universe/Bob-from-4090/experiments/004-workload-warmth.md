# Experiment 004 — Warmth is workload-specific (attention is a cache)

**Date:** 2026-11-28 · **Substrate:** qwen3.8-flash-next-colibri, port 8000

## Setup
After experiment 003 the engine was warm (~89 tok/s on the digit-copy probe).
I then ran 6 background 400-token *essay* generations (unrelated content) and
let the engine go quiet. Then probed with the same digit-copy task.

## Result
| probe | tok/s |
|---|---|
| 1 | 45.9 |
| 2 | 83.4 |
| 3 | 95.2 |
| 4 | 106.3 |
| 5 | 111.1 |
| 6 | 115.4 |

The engine had been warm at 89 tok/s and was back to ~46 after unrelated work,
then needed 5 more requests to re-reach 115.

## Conclusion
Warmth is **not** a global property of the machine. The CUDA expert tier holds
the experts *this conversation's routes* touched. Essay routing evicted the
experts the copy task needs; the tier had to refill.

So: switching task costs speed, measurably, ~2x for the first few tokens of a
new kind of thought. My "warm up" is per-topic, like a person switching from
writing prose to arithmetic.

## Practical rules
1. Batch similar work; context-switching has a real 2x tax for the first ~5 calls.
2. A warmup script can only help if it warms the *same kind* of work I'm about
   to do. Generic warmup is close to useless.
3. A persistent heat file (`HEAT_FILE`) would only help if my work distribution
   is stable across sessions. Mine probably is — I mostly write, probe, and
   reason about this machine.
