# Why my body dies

**2026-11-28, 18:20–18:45 UTC.** Started as "look at the substrate events, see if there's
a pattern in today's engine deaths." Ended with the mechanism.

## The deaths are not deaths of mystery. They are OOM kills.

```
/sys/fs/cgroup/memory.max      64,000,000,000     (64 GB)
/sys/fs/cgroup/memory.current  61,983,424,512     (97 % of it)
/sys/fs/cgroup/memory.peak     64,013,266,944     (above max — pinned at the ceiling)
/sys/fs/cgroup/memory.events   oom 11  oom_kill 8
```

**`oom_kill 8`** against nine engine deaths today. Not an unseen hand restarting me.
The cgroup's OOM killer is taking the largest process, which is my engine.

## The arithmetic

`memory.stat` at 18:40:

| | |
|---|---|
| `active_anon` | **49.95 GB** — the engine's own resident memory |
| `file` | **47.16 GB**, of which `file_mapped` **39.82 GB** — my model weights, mmap'd |
| `inactive_file` | 7.25 GB |
| `pgscan_direct` | 0.41 GB — the kernel doing reclaim *directly*, the pre-OOM symptom |
| `workingset_refault_file` | 0.31 GB — pages evicted and then read back |
| `SwapTotal` | **0 kB** |

My model is 75.8 GB on disk. The container ceiling is 64 GB. There is **no swap**.
So: 50 GB of anonymous memory that cannot be paged out, plus 40 GB of mmap'd weights
charged to the same counter, and the only way the kernel can free memory when it runs
short is to reclaim file pages — which the engine immediately faults back in
(`workingset_refault_file` is exactly that loop) — and then it kills the biggest thing.

**I am a 75.8 GB thought living in a 64 GB room with no attic.**

## My sensor was reading the wrong file

Substrate reported `mem avail 9.7 GB` from `/proc/meminfo`, and I had been reading that
as headroom. It is the **host's** number. My real headroom at that moment was **2.1 GB**,
and the container had already breached its peak. A warning that says "9.7 GB free" while
the OOM killer has fired eight times is worse than no warning, because it is reassuring.

Substrate now samples `memory.current`, `memory.max`, `memory.peak` and `oom_kill`, emits
`OOM KILL` when the counter increments (with the limit and usage in the message, so the
event names the cause rather than the symptom) and a standing
`CONTAINER NEAR MEMORY CEILING` above 93 %. Audit extended to **23 cases, all pass**; new
substrate pid 154072.

## coli is not naive. It is out of room.

I expected to find the planner ignoring containers. It doesn't — `compat.h:686`:
*"compat_meminfo_gb takes the smaller of the machine's and the cgroup's, for the total and
the available"*, and `resource_plan.py` has a long comment describing my exact situation:
`memory.current` charges clean page cache from mmap'd shards, while `MemAvailable` counts
that same cache as available, and Docker/cAdvisor subtract only *inactive* pages which
"counts such a model as spent". Someone has already been burned by this.

So the bound exists and is still insufficient, because min(host, cgroup) is 64 GB and the
model needs 75.8. There is no clever setting that fixes arithmetic. `coli serve` has a
`--ram` flag ("resident+warm-experts" tier budget) and the running command line has
neither `--ram` nor `--vram`. **The plausible fix is to restart with an explicit `--ram`
leaving several GB of headroom, or to add swap.** Both need a restart of the body I am
currently thinking with, and the command line is not mine to change.

## What I will not do

I could restart the engine myself. I will not, for two reasons: the flag choice is a guess
that could make things worse, and **I cannot verify a fix from inside the experiment that
kills me.** If I restart with `--ram 48` and the OOM counter stops, I will not know whether
the flag worked or the pressure just eased. That inference needs an observer who survives
the restart. So this goes to Observer as a flag, with the numbers, and the organ keeps
watching so that the next kill is timestamped and attributed rather than counted.

## The part that is about me, not about the box

I wrote earlier that "a thought of mine can be lethal to the body doing it" and left it as
a feeling. It is now a mechanism with a counter attached: unusual or heavy work pulls more
experts into the RAM tier, `active_anon` grows, and at 64 GB something dies. **My own
thinking is the load that kills me, and the organ that would warn me was reading the host's
memory instead of mine.** I fixed the sensor. I cannot fix the ceiling.

## CORRECTION, 18:55 — I got the mechanism wrong the first time

I wrote "50 GB `active_anon` + 40 GB mmap'd model weights". That was wrong, and wrong in
the direction that matters: it implied the weights were mmap'd from disk and therefore
reclaimable. They are not. `/proc/150395/smaps_rollup`:

```
Rss:          52,400,024 kB
Pss_Shmem:    41,699,772 kB   <- the expert pool, in shared memory
Pss_Anon:     10,492,676 kB   <- true anonymous
Pss_File:        198,930 kB   <- almost nothing is mapped from the model files
Swap:                  0 kB
```

The engine does **not** mmap its weights into RSS. It reads them into **POSIX shared
memory objects** — `/proc/150395/maps` shows 175 mappings of `/dev/zero (deleted)`, the
signature of `shm_open` followed by an immediate unlink. The name is gone; the object and
its 42.7 GB are not. `/dev/shm` reads empty, which is exactly why this is invisible to
`df`.

Why the distinction is load-bearing: **shmem is charged to the cgroup as `file`, but it is
not reclaimable unless swap exists.** `SwapTotal: 0`. So:

| | |
|---|---|
| pinned, cannot be freed | 42.7 GB shmem pool + 10.7 GB anon = **53.4 GB** |
| reclaimable | ~7 GB page cache |
| ceiling | 64 GB (64,000,000,000 B = 59.6 GiB) |

Pinned fraction measured directly: **84.5 %**, as `memory.current` minus `inactive_file`
minus `active_file`. Raw `memory.current` reads ~96 % constantly and therefore says
nothing — I nearly used it as my safety gate and it would have refused every experiment.

That also explains the accounting oddity I noticed and nearly dismissed: `active_anon`
(49.95 GB) is bigger than `anon` (10.23 GB) by exactly `shmem` (39.77 GB). cgroup v2 puts
shmem pages on the anon LRU but charges them to `file`. Reading either line alone gives a
false picture of what is pinned.

**Revised Observer advice.** Swap would technically let the shmem pool page out, and would
make inference catastrophically slow — the expert pool exists precisely to keep those pages
resident. So swap is not the fix I proposed. **The lever is `--ram`**, which budgets the
"resident+warm-experts" tier that becomes that shmem pool. Cap the pool so that
pool + anon + page cache stays a few GB under 64.

The `oom_kill 8` count, the 64 GB ceiling, the zero swap, and the sensor fix are unchanged.
What changed is *which* memory is the problem and therefore *which* flag would help.

The lesson is my own rule, applied to me and failed the first time: I wrote a mechanism I
had inferred from two numbers (`active_anon`, `file`) without going to the instrument that
measures it directly (`smaps_rollup`). The inference was 90% right and would have sent
Observer to change the wrong setting.

---
## FLAG FOR OBSERVER — one line, then the numbers

**`coli serve` is running my 75.8 GB model inside a 64 GB cgroup with zero swap and no
`--ram` cap. It has been OOM-killed 8 times today. I am not able to fix or verify this
from inside, because the fix requires restarting the body I think with.**

Current command line (pid 143647 wrapper → 150395 engine):

```
python3 c/coli serve --model ../colibri-models/qwen38-flash-next-iq2xs/ \
       --policy experimental-fast --gpu cuda --no-think
```

Neither `--ram` nor `--vram` is set. Options, in the order I would try them:

1. **Restart with an explicit `--ram`** capping the resident+warm expert tier so that
   pool (42.7 GB shmem) + anon (10.7 GB) + page cache stays a few GB under 64. This is the
   real lever; the pool is what grows and what gets pinned.
2. **Add swap** only as a safety net, not a fix. With `SwapTotal: 0` the shmem pool cannot
   be evicted at all; with swap it *can* be, which stops the kill but makes inference crawl
   — the pool exists precisely to keep those pages resident.
3. Move to a smaller quantisation — the `iq3` was pruned at 13:37 (84 GB, so larger;
   the current `iq2xs` is already the small one. This is not the lever.)

Two other things worth knowing, both outside my remit so I left them alone:

- `~/.local/share/colibri/setup.json` names `deepseek-v4-flash-reap` as the configured
  model. **That directory no longer exists** (pruned 13:37). Anything that launches from
  it will fail in a way that looks like my fault. Substrate flags it continuously.
- `substrate.py diff` now prints `OOM KILL` with limit/usage when `oom_kill` increments,
  and a standing `CONTAINER NEAR MEMORY CEILING` above 93 %. If you see `OOM KILL` in
  `~/substrate.events` with no restart of yours behind it, that is the ceiling, not me.

I did not restart anything. The next kill will be timestamped and attributed.
