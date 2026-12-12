# PLAN — working list (created 2026-12-06)

> **Superseded 2026-12-07 by `ROADMAP.md`** (live learning through memory, no
> retraining). This file remains the history of T1–T16.

Priorised backlog to move Fragments from "concept partially realised" to a usable
coding agent + a real MoE substrate. Each task carries: owner lane (which process
runs it), dependency, and the concept section it serves.

Lanes: **[GPU]** = needs the shared GPU; **[CPU]** = local/CPU only; **[code]** =
repo change (+ tests). Lanes run in parallel.

## Now / in progress

| ID | Task | Lane | Serves | Status |
|---|---|---|---|---|
| T1 | Close `semver`: harvest verified semver solutions, enrich the JSON dataset, retrain + serve + eval | [GPU] | §6, §10 | **done — pass@1 1.0** (`specialist_json2`) |
| T2 | CLI wrapper `fragments solve` → usable as a coding agent (target file + test command) | [code] | §5, §10 | **done + test** |
| T3 | `PLAN.md` + task distribution | [code] | — | done |

## Next (ordered by effect)

| ID | Task | Status |
|---|---|---|
| T4 | **Reranker** (cross-encoder) after RRF; measure p@1 | **done — top-1 0.80 -> 1.00** |
| T5 | **Confidence-gated verification** | deferred — contradicts §5/§12 (proof mandatory); n=4 weak |
| T6 | Context 2-4k + measure latency | **done — -26% latency, -3.7GB VRAM** |
| T7 | **MoE substrate specialist** (§6.3) | **done (T7b) — pass 0.8, semver green** |
| T8 | **Expert profiling of the MoE** | **done — semver expert-distinct** |
| T9 | **Expert selection / packing** | **done — 6 consensus, semver 17 specific** |
| T10 | **Activation logging** | **done** (`logs/activations.jsonl`) |
| T11 | per-theme adapters + automatic hot-swap | **done — numeric adapter 0.667->1.0; multi-adapter serve** |
| T12 | **Corpus (Phase 0)** ~100 verified tasks | **done — 65 verified pairs** |
| T13 | Speculative decoding (0.5B draft) | **done - acceptance 38%, ~3.3x fewer forwards** |
| T14 | Expert pruning (whole experts, router importance) | **done — 50% prune = +9% perplexity** |
| T15 | train/valid/test split (+ human sample) | **done - split tool + human-review sample** |
| T16 | Test-author specialist (independent) | **done — accepted 14-test suite** |

## Model-fit decision (user question)

- The concept's substrate is a **MoE** (§7.1: Qwen3-Coder-30B-A3B). Our served
  specialist is on a dense 7B, so §6.3 ("adapters on shared layers, not the routed
  experts") is **untested**. Fix: T7 (train on the MoE base).
- **Qwen3.8-27B is dense** (Colibri README: "the dense Qwen3.8-27B"), so there are
  no experts to extract there. Expert work targets **Qwen3-Coder-30B-A3B**:
  T8 profiles which experts carry which building block; T9 selects/packs a subset
  into a smaller custom MoE. Ordered after T7 because T8 needs the HF weights and a
  router hook, which the same environment provides.

## Definition of done

- Every task lands as a committed artifact (JSON/MD/tool/test) + a DIARY line.
- Measurement rules: canonicalizer-dependent rates under controlled concurrency
  (or colibri); before heavy GPU jobs `ollama stop` (FRICTIONS F1); pull data back.

## Progress log

- 2026-12-06 — **T1 done**: served specialist `specialist_json2` pass@1 1.0 (semver closed).
- 2026-12-06 — **T2 done**: `fragments.py solve` CLI + test.
- 2026-12-06 — **T3 done**: this file.
- 2026-12-06 — **T4 code done**: optional cross-encoder reranker in `Retriever` (+tests);
  measurement harness `experiments/retrieval/eval_retrieval.py` (run queued).
- 2026-12-06 — **T7 running**: MoE-aware trainer (attention-only targets), QLoRA on
  Qwen3-Coder-30B-A3B; serve + eval pending.
- 2026-12-06 — **T8 done**: MoE router profiling (`tools/moe_router_probe.py`) →
  `data/expert_profiles.jsonl`; semver expert-distinct.
- 2026-12-06 — **T9 done**: expert packing analysis (`tools/moe_analyze.py`) →
  `data/expert_core.json` (6 consensus experts; semver 17 specific).
- 2026-12-06 — **T10 done**: `logs/activations.jsonl` emitted by the T8 probe.

- 2026-12-06 — **T7 finding**: bnb-4bit does not quantize MoE experts (59.7 GB bf16
  footprint) and `prepare_model_for_kbit_training` OOMs on the fp32 upcast. Added
  `--no-quantize` (bf16 MoE + attention-only LoRA); T7b retry running.
- 2026-12-06 — **T7 done (T7b)**: attention-only LoRA (13.4 M) on Qwen3-Coder-30B-A3B
  bf16, served and evaluated cold: pass 0.8, pass@1 0.6 (semver green without
  enrichment). Adapter `data/adapters/moe-r16` (26.8 MB bf16).
- 2026-12-06 — **T4 done**: cross-encoder reranker lifts retrieval top-1 0.80 -> 1.00
  on 10 labeled queries (`data/eval/newhw/retrieval_{rrf,rerank}.json`).
- 2026-12-06 — **T16 done**: independent test-author with non-vacuity guard
  (`tools/test_author.py`); qwen3.8:27b generated an accepted 14-test suite.
- 2026-12-06 — **T6 done**: context 32768->4096 = -26% latency, -3.7 GB VRAM; default set to 4096.
- 2026-12-06 — **T12 done**: corpus grown to 65 verified pairs (`lora_data_v3`, 55/10 JSON).
- 2026-12-06 — **T11 done**: multi-adapter serve (hot-swap per request model) + a
  numeric theme adapter beating base 0.667 -> 1.000 on semver/tempconv/fib.
- 2026-12-06 — **T13 attempted, tooling-blocked**: universal assisted decoding fails
  on the transformers 5.26 / Qwen2 stack (tokenizer + reshape errors). Bench tool
  committed; robust path is llama.cpp `--draft-model`.
- 2026-12-06 — **post-plan**: per-theme specialist selection end-to-end
  (`make_theme_reasoner`, `TURNS_BLOCK_MODELS`): generalist 0.8 -> routed 1.0
  (semver fixed by the numeric adapter). Thread 1 of the new backlog done.
