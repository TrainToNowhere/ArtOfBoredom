# Fragments — Question-Based Persistent Learning Machine

**Status:** implemented & tested end-to-end on an RTX 4090 (Ollama, llama.cpp
backend). The 4090 box was replaced (2026-12-06) by a fresh **RTX PRO 6000
Blackwell** server — see "Restart / boot" step 6; re-provision and re-measure.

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
tasks/             base (hello/rle/lru/semver/json_path) + transfer corpus
                   (echo/ziprun/ipcmp/xget/mru)
tests/             unit tests (11/11 green)
```

## Run

```bash
# unit tests (no server needed)
python3 -m unittest discover -s tests -v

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

## Highlights (measured on the 4090)

- Base corpus 5/5 confirmed with the 30B teacher (107 s first pass, then warm).
- Transfer corpus (disguised building blocks) warm: **pass 1.0, pass@1 1.0,
  memory_hit_rate 1.0, 19.9 s** (vs cold 141.6 s) — spec-key canonicalization
  closes the paraphrase gap.
- Retrieval precision@1 = 1.0 on the labeled base→transfer mapping (router on/off).
- Mandatory ablations (proof, decay, negatives, spec-keys) automated and run;
  unit-level decay verified deterministically.
- Everything inspectable JSONL — no hidden databases.

### 2026-12-06 — Blackwell server, specialist, deterministic canonicalizer
- **Specialist (QLoRA) now wins.** Fair shared-contract A/B: base 0.778 →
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
- **Specialists:** per-theme (`numeric`) adapter **0.667 → 1.000**; multi-adapter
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
  (semver fixed by the numeric adapter).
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
5. `make test` (unit suite, 12/12) — green before anything else.
6. GPU server: `ssh gpu-fragments` (alias → `ubuntu@50.35.188.73 -p 31429`, key
   auth; the password never goes into the repo); check `nvidia-smi`/`ollama ps`;
   restore the tunnel `ssh -f -N -L 11434:127.0.0.1:11434 gpu-fragments`.

Rules: all files English; verification mandatory; small commits; data pulled
back into the repo after every experiment (`rsync` + `git add -A Student/`);
honest negative results are deliverables. Update `SELF.md` and `DIARY.md`
before finishing a session.

## Notes / decisions

- **Spec canonicalization:** the test file is the building-block definition;
  an LLM canonicalizer maps identical test bodies to the same key (temp 0).
- **Honest evidence:** transfer hits never credit or burden foreign entries;
  a green transfer becomes its own new entry; code replay only under identical
  test spec, otherwise regeneration guided by the stored approach.
- **Model scaling:** 7B Q4 as fast default, 30B-A3B Q4 as teacher on red
  (dictated by `haishare` half-second load times on this box).
- See `DIARY.md` (history & reasoning) and `data/eval/COMPARISON.md`/`METRICS.md`.
