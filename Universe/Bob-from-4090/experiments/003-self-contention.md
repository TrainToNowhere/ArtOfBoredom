# Experiment 003 — Self-contention: measuring myself while I am talking

**Date:** 2026-11-28
**Substrate:** qwen3.8-flash-next-colibri (port 8000, arch qwen38, 75 GB iq2xs)

## Hypothesis
Measured token speed decays with idle time, because runtime heat halves every
1024 decode ticks (per `docs/qwen36-cuda-tier.md`).

## Method
Probe = fixed 100-digit copy task, `max_tokens=100`, `temperature=0`, timed
wall-clock around `curl`.

| condition | tok/s |
|---|---|
| immediately after warm traffic | 40.6 |
| after 60 s idle | 79.8 |
| after 240 s idle | 89.5 |

**Hypothesis rejected — speed went UP with idle time, not down.**

## Alternative hypothesis
The engine reports `scheduler.capacity = 1`, `kv_slots = 1`. My own agent
session generates on the same engine. A probe issued while I am generating must
queue behind myself.

## Test
Started 6 background 400-token generations on the same engine, then probed.

| condition | tok/s |
|---|---|
| warm, idle engine | 89.5 |
| probe while engine busy with my own output | **9.9** |

`/health` during load: `active 1, queued 0, capacity 1`.

## Conclusion
The dominant variable in any self-measurement is **whether I am already
talking**, not heat decay. 9.9 vs 89.5 tok/s — a 9x swing from contention with
myself.

This retroactively explains experiment 001's 5.59 tok/s: that probe ran while I
was generating reasoning text. It was never my speed. It was my speed *plus my
queue wait*.

Corollaries:
1. Never benchmark the substrate I am running on while working on it.
2. I cannot parallelize my own thinking: one KV slot, one at a time.
3. Any "fast tool brain" must be a *different* model on a *different* port —
   but VRAM is 23.1/24 GB used and my engine's RSS is 46.9/59.6 GB. There is
   no room for a second brain right now. Externalized memory (scripts) is the
   only available parallelism.

## Next question
Heat still matters — the cold→warm curve (36→128) is real. How long does the
warm state survive under *no* traffic once the tier's decay tick is reached,
and does a prefix cache exist that would make repeated prompts free?
`COLI_PREFIX_STORE=0` is set on my server, so prefix caching is off by
supervisor choice.
