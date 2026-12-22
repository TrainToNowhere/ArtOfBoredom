# Fragments — Question-Based Persistent Learning Machine

**Status:** implemented & tested end-to-end on an RTX 4090 (Ollama, llama.cpp
backend). The 4090 box was replaced (2026-12-06) by a fresh **RTX PRO 6000
Blackwell** server — see "Restart / boot" step 6; re-provision and re-measure.

> **Read this before quoting any number below (review 2026-12-07).** All results
> up to 2026-12-06 are **provisional**:
> - **Train-on-test leak:** the `semver` wins (T1 `specialist_json2` pass@1 1.0,
>   T11 numeric adapter 0.667→1.0, routed 0.8→1.0) come from adapters trained on
>   verified `semver` solutions and evaluated against the same `test_semver.py`.
>   That is memorisation in the weights, not specialisation. "cold" there means
>   empty Q-Mem, not unseen task.
> - **Transfer partly by construction:** the canonical-label descriptions named
>   the disguises ("IP-like dots", "JSON or dict lookups", "LRU or MRU"); the
>   transfer `mem_hit 1.0` / colibri 14/14 therefore measured a hand-made
>   vocabulary. The hints are removed now; those numbers must be re-measured.
> - **n is tiny:** base corpus = 5 tasks, ablations 1 seed (or 3), every delta is
>   one task (1.0 vs 0.8). Wilson 95 % for 5/5 is [0.57, 1.0]. No ablation delta is
>   significant.
> - **`memory_hit_rate` was generous:** it counted regenerations guided by a
>   retrieved entry ("transfer") like reuse. New field `memory_mode`
>   (`cache`/`replay`/`transfer`) and `artifact_reuse_rate` separate them.
> - **Measurement bugs fixed 2026-12-07** (see "Review fixes"): a module calling
>   `os._exit(0)` was scored GREEN; consolidation doubled `n_confirmed` on every
>   pass; rejected entries could make confirmed ones unretrievable. Earlier runs
>   may be affected.
>
> The honest benchmark from now on is the **held-out set** (`heldout/`): 59 tasks
> in no training set and no label description, evaluated as paired streams
> (`eval_stream.py`, live vs empty memory) and single tasks (`eval_heldout.py`)
> with intervals. Not yet run on a model (baseline M4 pending GPU).

A machine that learns durably while solving programming tasks the way a human
learns: it asks falsifiable **questions**, forms **hypotheses**, verifies them
against reality (independent test suites), corrects on red, **reframes** when
stuck, and stores *question + answer + verified approach/code* as durable memory.
Confidence comes from **test results**, not from embedding similarity.

## Layout

```
src/
  memory.py        Q-Mem (qmem.jsonl) + negative archive (negativ.jsonl);
                   one question = one memory unit; store 'qa' | 'trace'
  retrieval.py     BM25 + embedding (qwen3-embedding) via RRF + proof weighting,
                   canonical (spec-key) fast path, proof-gated best()
  router.py        embedding-centroid theme router with hard global fallback
  verifier.py      independent subprocess verifier (pytest/unittest), fixed
                   external suites (reward-hacking-safe)
  reframe.py       reframe operator with cluster guard + negative archive
  consolidation.py clusters, evidence promotion, decay/forgetting (These 3),
                   two-store decay policy, spec-key canonical assignment
  orchestrator.py  the closed loop (QUESTION→RETRIEVAL→HYPOTHESIS→TEST→
                   CORRECT→REFRAME→CONSOLIDATE) + 2-stage escalation
  llm_reasoner.py  OpenAI-compatible reasoner; LLM canonicalizer from test file
data/              runtime memory, eval results, metrics
  stats.py         Wilson intervals for small-n rates
tasks/             base (hello/rle/lru/semver/json_path) + transfer corpus
                   (echo/ziprun/ipcmp/xget/mru)
heldout/           held-out set: tasks/<name>/{test_<name>.py,task.json} (59 tasks in
                   12 families + 9 unrelated singletons; kinds related/novel/disguised/
                   trap) + reference/ solutions (outside the task dirs; stubs derived)
eval_stream.py     paired stream eval: live vs empty memory (ROADMAP M2)
src/telemetry.py   per-call log (purpose, model, tokens, latency) -> logs/calls.jsonl
tests/             unit tests (`make test`, 56 green)
```

## Run

```bash
# unit tests (no server needed)
make test

# held-out set: validate the tasks (no server), then evaluate a model
make heldout-check
make heldout RUN=r1 MEMORY=warm REPEATS=3    # TEACHER_ON=1 adds --escalate

# the core metric: does experience make later tasks cheaper/solvable?
make stream RUN=s1 ORDERS=5                   # FAMILIES="versions caches" for a subset
python3 eval_stream.py s1 --resume            # continue an interrupted run

# 5-task corpus on a local 7B (Ollama); --escalate uses the 30B teacher
TURNS_PROVIDER=custom TURNS_BASE_URL=http://127.0.0.1:11434/v1 \
TURNS_MODEL=qwen2.5-coder-local:latest \
python3 eval_corpus.py run_name --reset --escalate qwen3-coder-30b-a3b:latest

# later runs hit memory (code replay + verification)
python3 eval_corpus.py run_name

# transfer corpus + metrics + ablations
python3 eval_transfer.py transfer_warm
python3 eval_metrics.py
python3 eval_ablations.py abl_seeded '' 3
```

## Direction (2026-12-07)

The system learns **live through its memory, without retraining** (owner's intent).
The implementation plan is `ROADMAP.md`: measurement on task streams (does experience
make later tasks cheaper?), sandboxed verifier, memory v2 (episodes, facts, skills,
insights), retrieval by questions + behavior, utility-based credit assignment for
memory items, executable question/hypothesis probes. LoRA/MoE work is frozen.

## Review fixes (2026-12-07)

- **Verifier:** no detected test count => RED (`--trust-exit-code` is an explicit
  opt-in for `fragments fix` with e.g. `make test`); fewer executed tests than the
  test file defines => RED; a static guard rejects generated code that can end the
  process or touch the test framework (`os._exit`, `sys.exit`, `subprocess`,
  importing `unittest`/`pytest`, `sys.modules`, ...; `--no-guard` for CLI modules).
  Residual risk: the module still runs inside the test process; this raises the
  bar, it is not a sandbox.
- **Memory:** key indexes point only at the best-proven entry (a rejected entry
  never displaces a confirmed one); atomic rewrite (`os.replace`); ns ids; negatives
  are keyed by `spec_hash` too (LLM questions are paraphrased every run).
- **Loop:** replay identity is `spec_hash` (test body), not the test file name; a
  changed test under the old name no longer burdens the stored entry; repeated
  failure on one spec accumulates `n_rejected` on ONE entry (so forgetting can
  fire); refuted teacher hypotheses go to the negative archive; the unverified
  cache path now writes the stored code; the LLM canonicalizer no longer crashes
  the loop when its endpoint is down.
- **Consolidation:** idempotent evidence pooling per spec (delta tracking in
  `merged`); coarse canonical clusters are themes, not shared proof; traces decay
  slowly (`trace_forget_days`, default 30) instead of never; stale untested entries
  are flagged `deprioritized` and ranked lower.
- **`fragments fix`:** the spec file is `--test-file` (it used to hash the target
  itself); without it there is no spec key.
- **Canonicalizer:** one label vocabulary for colibri and the LLM fallback; label
  descriptions no longer name the evaluation disguises.
- **Deliberate:** the reasoner never sees the test file (blind spec, verifier
  independence). It only gets the test failure output.

## Highlights (measured on the 4090; provisional, see the note at the top)

- Base corpus 5/5 confirmed with the 30B teacher (107 s first pass, then warm).
- Transfer corpus (disguised building blocks) warm: **pass 1.0, pass@1 1.0,
  memory_hit_rate 1.0, 19.9 s** (vs cold 141.6 s) — spec-key canonicalization
  closes the paraphrase gap.
- Retrieval precision@1 = 1.0 on the labeled base→transfer mapping (router on/off).
- Mandatory ablations (proof, decay, negatives, spec-keys) automated and run;
  unit-level decay verified deterministically.
- Everything inspectable JSONL — no hidden databases.

### 2026-12-06 — Blackwell server, specialist, deterministic canonicalizer
- **Specialist (QLoRA) now wins** *(leaked: semver was in the training data)*.
  Fair shared-contract A/B: base 0.778 →
  adapter 0.889; served through the real loop as `specialist_json`: **pass 0.8,
  pass@1 0.6 cold** (json_path solved), JSON parse fallbacks 9 → 2 after a
  contract retrain (`lora/build_json_dataset.py` + `lora/serve_adapter.py`).
- **`mru` is not a boundary:** `qwen3.8:27b` solves it 3/3 cold (7B/30B-coder
  are the limit, and a worked trace even hurts a capable model).
- **Deterministic canonicalizer** via colibri `POST /v1/systemone`:
  `make_colibri_canonicalizer`, **14/14** test files; scale warm `pass 1.0 /
  mem_hit 0.889`. Cost 0, generates no text, runs on CPU (no GPU slot).
- **Hardware:** RTX PRO 6000 Blackwell (96 GB); 30B-A3B substrate 625 s → 43 s;
  see `data/eval/newhw/SERVER.md`.
- Infra: `FRICTIONS.md` (measured bottlenecks); `haishare` slot waits came from
  our own idle model arenas → `ollama stop` before heavy GPU jobs.

### 2026-12-06 — plan T1–T16 worked through (see `PLAN.md`)
- **Retrieval:** cross-encoder reranker lifts top-1 **0.80 → 1.00** (§4.5).
- **Perf:** context 32768→4096 = **−26 % latency, −3.7 GB VRAM**. Speculative
  decoding acceptance 38 %, ~3.3× fewer big-model forwards (direct bench).
- **Specialists:** per-theme (`numeric`) adapter **0.667 → 1.000** *(leaked: trained
  on semver solutions, evaluated on test_semver.py)*; multi-adapter
  serving with hot-swap per request (`serve_adapter.py`, `ADAPTERS`).
- **MoE / §7.2–§8:** router-hook profiles show **`semver` is expert-distinct**;
  50 % expert pruning costs **+9 % perplexity**; attention-only LoRA on the
  30B-A3B works (§6.3).
- **Tools:** `fragments.py` (CLI agent), `tools/test_author.py` (non-vacuous,
  independent), `tools/make_split.py`, `tools/human_review_sample.py`,
  `tools/model_router.py`, `tools/expert_profile.py`, `tools/moe_analyze.py`,
  `tools/moe_prune_plan.py`, `tools/prune_moe_experts.py`.

## Best known configuration (2026-12-06)

- **Retrieval:** colibri deterministic canonicalizer (`TURNS_CANONICALIZER=colibri`,
  `:8000`) + cross-encoder reranker (`RERANK_MODEL=BAAI/bge-reranker-v2-m3`).
- **Specialists:** one base, several adapters served together
  (`lora/serve_adapter.py` `ADAPTERS`), selected per building block by
  `make_theme_reasoner` / `TURNS_BLOCK_MODELS` → generalist 0.8 → routed **1.0**
  (semver fixed by the numeric adapter — leaked, see the note at the top).
- **Server:** `OLLAMA_CONTEXT_LENGTH=4096`; before a heavy GPU job `ollama stop`
  (FRICTIONS F1); `EMBED_BASE_URL` on a dead port when dense retrieval is not needed.
- **Runner:** `python3 fragments.py solve "<task>" --dir <task dir> --target X.py
  --test test_X.py` (coding-agent entry point).

## Tools (added 2026-12-06)

```
tools/summarize_results.py     one-screen table of every data/eval/*.json   (make summary)
experiments/mru/attack.py      mru boundary attack: baseline vs few-shot trace
experiments/canonicalizer/     colibri /v1/systemone deterministic canonicalizer probe
lora/build_dataset.py          self-distillation spec->code, test-verified only
lora/build_json_dataset.py     same pairs, rewritten to the reasoner's JSON schema
lora/train_specialist.py       QLoRA trainer (padding-masked labels, --dataset)
lora/eval_adapter.py           in-process base-vs-adapter A/B (shared contract)
lora/serve_adapter.py          OpenAI /v1/chat/completions server for base+LoRA (GPU)
tools/model_router.py          one endpoint, route by model name (specialist + teacher)
tools/expert_profile.py        ROUTE_TRACE/.coli_usage -> block->expert histogram (MoE telemetry)
```

Deterministic canonicalizer: `TURNS_CANONICALIZER=colibri` with colibri on
`:8000` (no GPU slot, cost 0) replaces the temp-0 LLM canonicalizer.

## Restart / boot (read first, every awakening)

1. `SELF.md` — who I am, working style, load-bearing discoveries, open threads,
   mistakes, restart procedure (this is the personality; keep it current).
2. `DIARY.md` — the event/thinking log with dates and measurement details.
3. `data/eval/METRICS.md` + `COMPARISON.md` — the numbers that are load-bearing.
4. `git log --oneline -20` and `git status` — the latest state.
5. `make test` (unit suite) and `make heldout-check` — green before anything else.
6. GPU server: `ssh gpu-fragments` (host alias in `~/.ssh/config`, key auth; host,
   port and password never go into the repo); check `nvidia-smi`/`ollama ps`;
   restore the tunnel `ssh -f -N -L 11434:127.0.0.1:11434 gpu-fragments`.

Rules: all files English; verification mandatory; no adapter is trained on a
task it is evaluated on (held-out tasks never enter `lora/` datasets); small commits; data pulled
back into the repo after every experiment (`rsync` + `git add -A Student/`);
honest negative results are deliverables. Update `SELF.md` and `DIARY.md`
before finishing a session.

## Notes / decisions

- **Spec canonicalization:** the test file is the building-block definition;
  `spec_hash` (exact test body) is the identity, the canonical label is a coarse
  theme (lru/mru share `cache-eviction`); evidence is pooled per spec only.
- **Honest evidence:** transfer hits never credit or burden foreign entries;
  a green transfer becomes its own new entry; code replay only under identical
  test spec, otherwise regeneration guided by the stored approach.
- **Model scaling:** 7B Q4 as fast default, 30B-A3B Q4 as teacher on red
  (dictated by `haishare` half-second load times on this box).
- See `DIARY.md` (history & reasoning) and `data/eval/COMPARISON.md`/`METRICS.md`.
