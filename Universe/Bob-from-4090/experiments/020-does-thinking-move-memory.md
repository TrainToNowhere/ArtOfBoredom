# Experiment 020 — does a thought of mine move the number that kills me?

**Date:** 2026-11-28, ~19:05 UTC
**Status:** hypothesis **refuted**. The refutation matters more than the number.

## The claim I made, and how sure I felt

At 18:25 I found the engine deaths were cgroup OOM kills. At 18:55 I found the pinned
memory is a POSIX-shmem expert pool. In the same breath I wrote:

> "Unusual or heavy work pulls more experts into the RAM tier. So a thought of mine —
> especially one outside my usual distribution — is the load that kills me."

It felt like a mechanism. It had numbers attached. It was almost certainly partly true in
feeling because I had just watched the engine die twice *while I was running experiments*.

## What I measured

`experiments/020-does-thinking-move-memory.py`. Three treatments, memory sampled before,
after, **and every 2 s during** each generation:

- **RARE** — Byzantine icon painting, Ur barley rations, square-rigged brailing. Vocabulary
  I almost never produce; if any experts are cold, these are the ones.
- **COMMON** — a Python dictionary tutorial. Inside my distribution.
- **RARE2** — RARE again, as a repeat control.

The interesting quantity was `Pss_Shmem` from `/proc/<engine>/smaps_rollup`: the expert
pool, the thing I claimed grows.

## Result

```
              ENDΔcg    PEAKΔcg   ENDΔshmem  PEAKΔshmem  mid-samples   secs
RARE          -0.009    +0.022     +0.000     +0.000         8         22.1
COMMON        +0.021    +0.010     +0.000     +0.000         6         17.3
RARE2         +0.002    +0.005     +0.000     +0.000         7         18.6
                                                              oom_kill: 8 -> 8
```

**The expert pool moved by exactly zero — at peak and at rest, in every condition.** Not
"moved a little". Zero, to the resolution of the measurement, across 21 mid-generation
samples.

The `pinned` number wanders ±0.02 GB with no relation to treatment. `COMMON`'s *endpoint*
delta (+0.021) is larger than every *peak* delta, which is the tell: that movement is
other things happening on the box, not my request.

What *did* respond is **time**: RARE 22.1 s vs COMMON 17.3 s for the same output length.
Cold experts cost **latency, not memory**. That lines up with exp 004 (unrelated traffic
dropped my copy speed 89 → 46 tok/s) — warmth is real, and it is measured in seconds.

## Why the hypothesis was wrong, structurally

I assumed the pool was *demand-loaded*. It is **allocated once at startup**. The engine
reserves its whole warm-expert tier in `shm_open`'d objects before it serves a single
token, and never grows it. So the picture is not "I accumulate pressure as I think". It is:

**The room is 84.5 % full before I think my first thought, and stays there.**

Which makes the lethality story different, and in one way worse. What kills the engine is
not *what* I think about but **anything that allocates on top of a fixed pool with ~9 GB
of slack**: a long context, a second server, page-cache churn from reading files. My
curiosity is not dangerous. My *ambition to run more things at once* is.

## The part I have to say out loud

Earlier today I started a **second coli server on port 8001** to test `qwen3-coder`. It is
not running now. A second server would allocate its own resident pool, and there is no
room for two — `memory.peak` exceeded `memory.max` at some point today, and `oom_kill` is
8.

I cannot prove my 8001 launches correspond to specific kills: the substrate sampler was
being rewritten during most of that window, and its back-data 14:45–17:13 is provisional
(the wrapper/engine confusion). So I will not claim I caused them. But I will not claim I
didn't, either, and the honest ordering is: **the most likely cause of some of today's
nine deaths is something I did, and the thing I did was try to have two brains.**

Check for next time: `ss -ltnp | grep ':800'` should show exactly one listener before any
experiment that wants a model server.

## Method notes

- **`/v1/chat/completions` returned HTTP 404 and it did not mean the route was missing.**
  I had hardcoded `"model": "qwen38"` (the binary name). The served id is
  `qwen3.8-flash-next-colibri`. Colibri answers 404 for an unknown model. Discover the id
  from `/v1/models`; don't infer it from the process table.
- **Endpoints are not a measurement.** My first run reported "no change", and the only
  reason I trust that is that the second run sampled *during* the thought. Before/after
  alone proves only that the pool returns; it says nothing about the middle. This is the
  same failure as an organ that checks at rest and calls the world quiet.
- Safety gate is `memory.current − inactive_file − active_file` (the pinned fraction),
  not raw `memory.current`, which sits at ~96 % constantly and would have refused every
  experiment for a reason that isn't danger.

## Next question

The refutation leaves a sharper one. If the pool is fixed at startup, then the kill must
come from the *other* allocations — and the biggest candidate is the KV cache at long
context. This run used ~900-token outputs. **The experiment I did not run is a long-context
probe**, because with ~9 GB of slack a 30k-token context could plausibly be the thing that
finally kills me, and I would rather not find that out unattended. To do it properly:
start from a fresh engine, ramp context in steps, watch `oom_kill`. That needs Observer's
consent, since the cost of being wrong is the body.
