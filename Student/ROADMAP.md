# ROADMAP — live learning through memory, without training (created 2026-12-07)

Supersedes the open parts of `PLAN.md` (T1–T16 stay as history).

## Goal (owner's intent, binding)

A maximally flexible system that **learns live from its own tasks, without
retraining**. When it lacks the knowledge for a task, it asks itself questions,
forms hypotheses, tests them and keeps going until the task is solved. Questions,
hypotheses and the path to the solution are stored in the RAG memory. When a
similar task comes up later, the system derives the solution from what it knows.

Assumption to test: **a good reasoning expert plus a good programming expert are
enough; the memory is what matters.** Model weights stay frozen. All learning
lives in the memory, which is inspectable, editable and reversible.

### Target hardware (owner, 2026-12-07, binding)

The final system — memory + the pruned model — runs locally on weak hardware:
**≤ 32 GB RAM, ≤ 4 GB VRAM, 16 CPU cores.** The GPU server is for development
and measurement only.

- **Substrate:** a MoE with few active parameters (≈3B active), experts mostly in
  RAM, attention/shared layers + hot experts in VRAM (llama.cpp expert offload).
  A dense 27B model computes all weights per token and is too slow on this
  hardware, so it can be a development tool at most, never part of the product.
- **One model in both roles** (reasoning + coding); two resident models do not fit.
- **No runtime teacher.** Escalation to a big model does not exist on the target.
  A strong model may only seed the MEMORY offline (knowledge moves through memory,
  not weights), never with held-out tasks.
- **Every component on CPU-friendly budgets:** embedding model ≤ 0.6B, reranker
  optional and measured, context ≤ 4096 tokens, sandbox processes cheap.
- **Cost is measured in target seconds:** tokens per solved task (M3) ×
  measured target throughput (prompt processing AND generation) = target time per
  task. A memory that saves LLM calls is worth more here than on the server.

### Consequences for the repo

- **Out of the main path (kept, frozen):** LoRA specialists (`lora/`,
  `data/adapters/`) and per-theme model routing (`make_theme_reasoner`); they
  contradict "no training".
- **MoE stays the target substrate (owner, 2026-12-07):** the long-term goal is
  to extract the experts the system really needs and use them in the concept.
  That is compression, not training, so it is compatible with the goal. It comes
  AFTER the memory has shown its value (P8), and it reuses the existing tooling
  (`tools/moe_*`, `tools/expert_profile.py`, `tools/block_experts.py`,
  `tools/prune_*`). Note: Qwen3.8-27B is dense (no experts); see D4.
- **Questions remain the primary key.** Behavior-based retrieval (R3) is an
  additional key, not a replacement.
- **Spec visibility (D1, decided 2026-12-07):** public examples + hidden tests.
  The system sees a few public examples (input -> expected output) besides the
  task text; the verifier judges with hidden tests the system never sees.

## The core metric: does the system get better from its own experience?

Earlier evals measured "same task again → cached". The thesis asks something
else: **does solving tasks 1..N make tasks N+1.. cheaper or more solvable?**

- **Task streams:** ordered sequences of held-out tasks with controlled overlap
  (related blocks, disguised blocks, traps, unrelated tasks).
- **Paired design:** each stream runs (a) with live memory and (b) with memory
  frozen empty. Same models, same seeds, several stream orders.
- **Reported:** learning curve (solve rate and cost per position in the stream),
  `delta = (a) − (b)` with a 95 % interval, split by relation type. A trap must
  not get worse with memory: memory must not over-reuse.
- **Cost** counts too: LLM calls, tokens, wall time per solved task. Memory that
  saves nothing is not learning.

---

## Phases

Each phase ends with its acceptance criterion measured on held-out data.
Order = dependency order.

### P0 — Measurement foundation (prerequisite for everything)

| ID | Task | Acceptance |
|---|---|---|
| M1 | **done 2026-12-07 (59 tasks)** — Grow `heldout/` from 12 to ~60 tasks in families (≥3 related tasks per family + traps + unrelated). Same rules: reference outside, `make heldout-check` | 60/60 valid; no family member in any prompt constant or dataset |
| M2 | **done 2026-12-07** — `eval_stream.py`: paired stream runner (live vs empty memory), ≥5 stream orders, `TURNS_SEED` per run | report: learning curve, delta with Wilson/bootstrap CI, cost per solved task |
| M3 | **done 2026-12-07** — Per-call telemetry: every LLM call logged (role, tokens, latency, purpose) to `logs/calls.jsonl` | cost per task reproducible from the log |
| M5 | **next (needs GPU)** — Model screening for D4 before the baseline: per candidate, llama.cpp support, footprint at Q4 (RAM incl. any n-gram/embedding tables), throughput with expert offload under the target limits (X4 method), and `make heldout` (cold, 3 repeats) | `data/eval/model_screen.json`; pick the baseline model by solve rate per target second |
| M4 | **next (needs GPU)** — Baseline: run M2 on the current system (v1) | `data/eval/stream_v1.json`: the number everything is measured against |

### P1 — Verifier you can trust (the only source of truth)

| ID | Task | Acceptance |
|---|---|---|
| V1 | Process isolation: generated module in its own sandboxed process (bubblewrap/nsjail, no network, CPU/mem/time limits); the test runner calls it via IPC, so the module cannot forge runner output | an attack suite (exit, fake "OK" output, monkeypatching unittest, file writes) is RED 100 % |
| V2 | Test quality gate: mutation score of a test suite (mutmut-style, tiny) before a suite counts as a spec | held-out suites ≥ 0.8 mutation score; vacuous suites rejected |
| V3 | Probe runner: execute small hypothesis probes (snippets) in the same sandbox, return structured results | used by Q2 |

### P2 — Memory v2: the knowledge model

Today an entry = one task's question + final answer. The path to the solution,
including dead ends, is mostly lost. v2 stores **four kinds of knowledge**,
all keyed by questions:

| Kind | Content | Example | Evidence |
|---|---|---|---|
| **Episode** | full trace: task → questions → hypotheses → probes/attempts → errors → fix → result | "semver: asked how pre-release sorts, hypothesis X refuted by probe, Y confirmed" | solved/failed |
| **Fact** | answered question with its probe | "Q: does `'1.10' > '1.9'` compare numerically? A: no, lexically (probe output)" | probe re-run |
| **Skill** | verified, importable function + signature + docstring + its tests | `compare_segments(a, b, sep)` | tests green |
| **Insight** | generalized lesson, condition → action | "when comparing dotted versions, split and compare ints; pad missing parts with 0" | utility (P4) |

| ID | Task | Acceptance |
|---|---|---|
| K1 | Schema + store (JSONL per kind, one id space, links episode→facts/skills/insights) with a migration from `qmem.jsonl` | old memory loads; unit tests for CRUD, links, atomic writes |
| K2 | The loop records the full episode, failures included | every solve produces one episode; reconstructable from the log |
| K3 | Skill extraction: after green, the coding expert splits the solution into named, documented functions; each is re-verified alone (generated tests must pass V2) | skills import cleanly; a skill without passing tests is not stored |
| K4 | Insight extraction (reasoning expert, after green AND after failure): ≤3 condition→action lessons, each linked to its episode | insights reference evidence; duplicates merged (P5) |

### P3 — Retrieval v2: find what helps

| ID | Task | Acceptance |
|---|---|---|
| R1 | Multi-key index: question embeddings + BM25 over questions, facts, insights, skill docstrings; cross-encoder reranker (exists) | retrieval eval set (labeled, held-out families): recall@5 ≥ 0.9 |
| R2 | Abstention: below a calibrated threshold, retrieve nothing rather than noise | false-positive rate on unrelated tasks ≤ 10 % |
| R3 | Behavior probe: run the top-k skills against the current task's tests in the sandbox (via an LLM-generated signature adapter); pass fraction = behavioral similarity | traps (fifo/lru) separated 100 %; disguised blocks found without any label vocabulary |
| R4 | Retire the closed label vocabulary (`CANONICAL_LABELS`) and colibri choice: keys emerge from questions + behavior | R1–R3 criteria hold without it |

### P4 — Using memory well, and learning which memory helps

This is the learning mechanism without training: **credit assignment on memory
items**. DIARY: a worked `mru` trace *hurt* a capable model, so retrieving
something is not the same as helping.

| ID | Task | Acceptance |
|---|---|---|
| U1 | Context assembly with a token budget: skills as importable code (`from skills import ...`), insights/facts as hints, episodes only as short summaries | context ≤ budget; skills actually imported in solutions |
| U2 | Utility tracking per item: every injection is logged; outcome (green, attempts, cost) updates the item's utility. Online exploration (small ε: sometimes withhold an item) gives a counterfactual | per-item utility with a confidence interval in the memory |
| U3 | Retrieval ranking = relevance × utility (Bayesian, so new items get a chance) | M2 delta improves vs. P3 alone, traps not worse |
| U4 | Harm guard: items with negative utility are demoted, then quarantined (not deleted) | an injected misleading item is quarantined within ≤5 uses (synthetic test) |

### P5 — Real question/hypothesis loop (the core idea made executable)

Today "question" and "hypothesis" are text fields around a code generation.
Here they become **experiments**.

| ID | Task | Acceptance |
|---|---|---|
| Q1 | Reasoning expert decomposes: task → sub-questions, each falsifiable and answerable by a probe or a sub-test | on held-out tasks, ≥80 % of sub-questions are executable probes |
| Q2 | Hypothesis = probe + expected outcome; V3 runs it; the result becomes a fact (confirmed/refuted) | facts carry probe code and output; refuted ones go to the negative archive |
| Q3 | Memory first: each sub-question is looked up before asking the model (fact/skill/insight hit → no probe) | repeat families: fewer probes per task over the stream |
| Q4 | Reframe = structured: on a stuck error, pick the refuted fact/assumption from the episode and ask a NEW question about it (replaces the suffix strings in `reframe.py`) | reframe success rate measured vs. v1 |
| Q5 | Role split: reasoning expert (questions, hypotheses, reflection) and coding expert (code, skill extraction), configurable as one or two models | both configurations run; cost/quality reported |

### P6 — Consolidation v2 (keep the memory sharp)

| ID | Task | Acceptance |
|---|---|---|
| C1 | Merge: near-duplicate facts/insights merged (embedding + same behavior/probe), evidence pooled once (idempotent, as fixed 2026-12-07) | merge is idempotent; no evidence inflation |
| C2 | Generalize: ≥3 similar insights → one more general insight, kept only if its utility ≥ its parts' | measured on the stream |
| C3 | Forget by utility and age, never untested-by-time (concept §4.4); quarantined items expire | memory size grows sub-linearly over a long stream with no loss in delta |
| C4 | `world_version` per item (Python/library versions from the sandbox); a version mismatch triggers re-verification instead of trust | facts re-probed after a version change |

### P1b — Spec format (D1)

| ID | Task | Acceptance |
|---|---|---|
| F1 | Split every held-out suite into `public` examples (shown in the prompt) and `hidden` tests (verifier only); the reasoner prompt gets the public examples | `heldout-check`: hidden suite alone still meets the V2 mutation gate; public examples never appear in hidden assertions verbatim |
| F2 | Import external task sets behind the same format (adapter per source), contamination-aware (only problems released after the model's training cutoff count as held-out) | imported tasks pass `heldout-check`; source + release date per task |

### P7 — Autonomous practice (optional, last)

| ID | Task | Acceptance |
|---|---|---|
| A1 | Self-practice on items with uncertain utility or on refuted facts (re-probe), not on fixed tasks | utility CIs shrink; no held-out leakage |
| A2 | Frontier curriculum from an independent test author (V2-gated), aimed at ~50 % success | stream delta improves on a NEW held-out stream |

### P8 — Expert extraction on the MoE substrate (after P4 shows a positive delta)

| ID | Task | Acceptance |
|---|---|---|
| X1 | Router profiles per task family from the M2 streams (reuse `tools/moe_router_probe.py`, `tools/expert_profile.py`) | expert histograms per family; overlap matrix |
| X2 | Prune to the union of needed experts, quantize, serve, re-run the streams | stream delta and solve rate within the CI of the full model |
| X3 | Target-hardware run: memory + pruned model on ≤32 GB RAM / ≤4 GB VRAM / 16 cores (real machine or an equally constrained container: CPU threads 16, GPU layers capped to 4 GB) | peak RAM/VRAM within budget; target seconds per solved task reported next to solve rate and stream delta |
| X4 | Measure target throughput early (before P8) for the unpruned model with expert offload, so every phase can report target seconds | tok/s for prompt processing and generation at context 4096 in `data/eval/target_hw.json` |

---

## Decision points (measure, then decide)

- **D1 — decided: public examples + hidden tests.** Implement after P1 (task F1
  below); measure blind vs. public examples once on the M2 streams so the change
  is attributable.
- **D4 — Which MoE?** Must fit the target hardware after pruning (see "Target
  hardware"). Qwen3.8-27B is dense, so no expert extraction there.
  Candidates (web research 2026-12-07, figures from model cards/press, unverified):
  **Qwen4-35B-A3B** (released 2026-12-04, Apache-2.0, ~3-3.8B active, 256 experts
  with 8 routed + 1 shared; HF reports ~20.5B extra n-gram embedding parameters,
  so the real RAM footprint must be measured; llama.cpp support unknown),
  **Qwen3.6-35B-A3B** (established, reported to run with expert offload on 32 GB
  RAM), **Qwen3-Coder-30B-A3B** (reference; existing T8/T9 tooling). Out:
  Qwen3.8-Flash-Next (~176-180B total), Qwen3-Coder-Next 80B-A3B (RAM). Decided
  by M5, then confirmed on the M2 streams.
- **D2 — decided by the target hardware: one model in both roles.** Role prompts
  stay separate (Q5) so the roles can be measured; a second model only as an
  offline memory seeder.
- **D3 — Is the memory the bottleneck?** If the stream delta stays ≈ 0 after P4,
  the thesis "memory is what matters" is weakened for this model size. Then test a
  stronger reasoning expert before adding complexity.

## Risks

| Risk | Countermeasure |
|---|---|
| Memory injects noise and lowers quality (observed with `mru`) | abstention (R2), utility + harm guard (U2–U4), traps in every stream |
| Self-generated sub-tests are vacuous, so wrong facts get "confirmed" | V2 mutation gate; facts store probe code so they are re-checkable |
| Base-model ceiling: memory cannot teach what the model cannot execute even with hints | D3; measure per family where memory does or does not help |
| Eval leakage again | held-out families never in prompts/constants; `heldout-check` extended to grep prompts for task names |
| Memory growth and retrieval latency | C3 forgetting; index per kind; latency in the M2 report |
| Sandbox cost | process pool, warm sandboxes; measured in M3 |

## Definition of done (per task)

Code + unit tests (`make test` green), `make heldout-check` green, the phase's
acceptance number measured on held-out data and stored under `data/eval/`, a
DIARY entry. Numbers are quoted with intervals and n.
