# Concept: Question-Based Specialist System (long version)

**Working title:** *Fragments*
**Status:** 2026-12-05
**State:** Implemented & tested end-to-end on a local RTX 4090. Deviations from this
concept are documented in `DIARY.md` (2026-12-05 entries) and `README.md` — most
notably: the spec-key canonicalizer (test file = building-block definition) is the
actual retrieval step; verification-of-memory-hits runtime cost is paid by the
fixes; specialists are approximated by a 2-stage 7B→30B escalation instead of
LoRA adapters for now. All mandatory ablations (§10) are automated in
`eval_ablations.py`; metrics in `data/eval/METRICS.md`.

---

## 0. Short Summary

A local system that solves programming tasks by asking itself **questions**, forming hypotheses, testing them against reality (tests, compiler, lint), and correcting until they hold. The linked questions form a **question memory** — not a vector of knowledge, but a vector of questions whose payload is answer and procedure.

The substrate is a **MoE model** (Qwen3-Coder-30B-A3B), whose sparse activation serves as a natural structure for the question memory. Specialization happens via **LoRA adapters on a shared base**, not via N separate models. A **router** selects the expert, a **verifier** provides grounding in reality, and a **consolidation process** keeps the memory sharp.

---

## 1. Starting Point: Self-Observation

The concept does not come from the literature, but from an observation of my own learning:

> I learn by asking myself questions and forming hypotheses while I solve tasks. I link question, answer, and procedure. I check the insights directly against reality, with tests. If they fail, I correct until it works. If it does not work at all, the loop starts over.

This is the structure of the concept. The literature provides the building blocks; self-observation provides the order and the connections.

---

## 2. Theses

**A system that stores knowledge in the form of questions, whose confidence comes from test results *in addition to* similarity, and whose memory accumulates evidence rather than confirmation, learns differently than a retrieval system — closer to how humans learn when solving tasks.**

Five claims that make the concept testable:

**These 0 — Repetition Thesis (base rate).** The work is repetitive, but at the level of building blocks, not at the level of tasks: the task is new, its components are not. *Measurement:* share of tasks that can be decomposed into at least one known building block. *Without this measurement, everything else is meaningless.*

**These 1 — Distribution Thesis** (replaces the earlier Symmetry Thesis). A bi-encoder forms query and document per construction in the same space; "two spaces" was wrong. The real asymmetry is the role/length difference (question vs. answer). When keys are questions, this difference becomes *smaller* — not zero. *Measurement:* retrieval precision@5 against a document RAG baseline.

**These 2 — Proof Thesis** (reframed). Similarity answers "which entry do I retrieve?", test results answer "is the answer correct?". One does not replace the other — you need both. Confidence from tests is an *additional* signal. *Measurement:* retrieval with/without test confidence.

**These 3 — Consolidation Thesis.** A memory with decay and cluster promotion beats a purely accumulating memory, because forgetting strengthens the remaining links. *Measurement:* with/without decay.

**These 4 — Non-Confirmation Thesis.** Storing refuted hypotheses as well reduces the repetition of wrong answers. *Measurement:* share of repeated errors with/without negative archive.

These five sentences are the hypothesis. Everything else is implementation.

---

## 3. Architecture Overview

```
                    ┌──────────────────────────┐
   Task   ───────►│  Reasoner (MoE, 30B)     │
                    │  → Question → Hypothesis │
                    └────────────┬─────────────┘
                                 │
                    ┌────────────▼─────────────┐
                    │  Question Memory (Q-Mem) │  Vector on QUESTION
                    │  Question → Answer       │  Payload: Answer + Procedure
                    │        + Procedure       │  Confidence from proof
                    └────────────┬─────────────┘
                                 │  (Miss → Fallback)
                    ┌────────────▼─────────────┐
                    │  Specialist (LoRA)       │  Router: Embedding centroid
                    │  + Shared Base           │  Confidence < threshold → Base
                    └────────────┬─────────────┘
                                 │
                    ┌────────────▼─────────────┐
                    │  Verifier                │  Tests / Lint / Compiler
                    └────────────┬─────────────┘
                                 │
              ┌──────────────────┴──────────────────┐
              │  green                                │  red
              ▼                                       ▼
    Consolidation: promote link              Reframe operator
    (proof +1, cluster)                      (change question, do not repeat)
                                                 │
                                                 └──► back to Reasoner
```

---

## 4. Building Block A — The Question Memory

### 4.1 Inversion

Classic RAG: embed document, match query. Both lie in the same vector space — the asymmetry is not "two spaces", but the role/length difference: a short question meets a long answer that does not contain the question.

Here: **embed question, match question.** The distribution of key and query is the same; the difference becomes smaller, not zero. The payload is the answer.

**Memory unit.** Repetition does not lie at the task level, but at the building-block level. An entry is therefore a question at the granularity of what repeats — not the whole task. The "disguise" of a task is exactly the paraphrase; stripping the disguise (canonicalization) is the actual retrieval step, not a footnote.

### 4.2 Schema

```json
{
  "q_id": "q_0142",
  "question": "How do I render a lazy-loading image in Jetpack Compose?",
  "canonical": "compose lazy image loading",
  "hypothesis": "AsyncImage with SubcomposeAsyncImage solves the flicker",
  "answer": "SubcomposeAsyncImage with ...",
  "approach": ["1. Check Compose version", "2. Use AsyncImage", "3. Secure with test"],
  "verifier": "test",
  "source": "exp-A | user | web",
  "n_confirmed": 12,
  "n_refuted": 1,
  "world_version": "compose-1.7",
  "ts": "2026-12-05T15:00:00Z"
}
```

The vector goes on `canonical`, not on `question`. `n_confirmed` and `n_refuted` are separate fields: an untested entry (0/0) is not the same as a refuted one (0/n).

### 4.3 Two Stores

| Store | Content | Decay |
|---|---|---|
| **QA-Pairs** | declarative knowledge (`answer`) | fast |
| **Traces** | procedural procedure (`approach`) | slow, transferable |

The `approach` field is the more valuable part. Declarative knowledge ages, procedural knowledge is stable.

### 4.4 Consolidation

A dedicated process, not a side effect:

1. Form clusters (paraphrase threshold) → canonical question
2. Increase `n_confirmed` or burden `n_refuted`
3. Degrade only **refuted** — never untested (0/0)
4. Forget (delete) after time + lack of use

**Unconfirmed is not false.** An untested entry and a refuted entry lie in different categories. Without this distinction, consolidation deletes correct but rarely retrieved knowledge — the same error as "inactive ≠ dispensable" in pruning.

Forgetting is functional, not a defect. Without decay, the memory drowns in its own noise.

### 4.5 Thematic Partitioning and Precision

Against vector fuzziness, thematic partitioning helps only partially. Three causes:

1. **Anisotropy** — embeddings occupy a narrow cone; all similarities lie between 0.6 and 0.9. Separability is inherently low.
2. **Theme contamination** — a Compose question matches a performance answer.
3. **Paraphrase collision** — two different questions, nearly identical vector.

Partitioning solves only (2). Against (1) and (3) help:

| Measure | Effect |
|---|---|
| Cross-Encoder reranker (bge-reranker-v2-m3) | largest precision gain; embedding only for recall |
| Fine-tune own embeddings | own space instead of generic space |
| Hybrid (BM25 + Dense) with RRF | exact identifiers, error messages, API names |
| Canonical question as hash key | exact hit without vector |
| Metadata filter (`world_version`, `verifier`) | hard constraints instead of similarity |

**The partition emerges as a side effect of consolidation:** clusters are themes. No separate partitioning step needed.

Retrieval chain:

```
Question
 ├─ canonical question? ── exact hash lookup ──► hit
 └─ no
     ├─ L1 router (theme) ── confidence < threshold ──► global index
     ├─ sub-index (theme)
     ├─ Dense top-50 + BM25 top-50 → RRF fusion
     ├─ Cross-Encoder reranker → top-5
     └─ Verifier
```

Pitfalls: router becomes ceiling (fallback to global index needed), too many partitions → each too small (from ~20 themes hierarchy), partitions drift (move with consolidation), overlapping topics (multi-assignment instead of hard separation).

**Order by effect:** reranker → own embeddings → hybrid + canonical lookup → thematic partitioning.

---

## 5. Building Block B — The Learning Loop

```
1. QUESTION      Reasoner generates a falsifiable question
2. HYPOTHESIS    Reasoner formulates a testable hypothesis
3. RETRIEVAL     Question memory delivers answer + procedure (or miss)
4. TEST          Verifier checks against reality
5. CORRECTION    on red: incremental correction until green
6. REFRAME       on total failure: CHANGE THE QUESTION, do not repeat
7. CONSOLIDATION on green: promote link, update cluster
```

Step 6 is what systems skip. Models fixate; a retry operator without a reframe operator is a hamster wheel.

**Reframe operator (step 6) — concretely:**

1. Was the question already asked in the cluster? → do not repeat.
2. Which hypothesis was refuted? → load from negative archive.
3. Reformulate the question along the axis on which the test turned red (API, version, data type, assumption).
4. The new question must differ from the old by **one** testable element.

Without a negative archive, step 6 is blind; without a cluster guard, it repeats itself.

---

## 6. Building Block C — Specialists

### 6.1 LoRA instead of N models

One shared base, multiple LoRA adapters (rank 8–16). Hot-swap. Fallback to the base model is built in.

### 6.2 Router

Not an LLM. Embedding similarity to category centroids + threshold. `qwen3-embedding:0.6b` suffices. Deterministic, cheap, fails in a hard way — with fallback instead of silently.

### 6.3 Adaptation to the substrate

Adapters on **attention/shared layers**, not on the routed experts. The experts are already specialized and migrate into the cache.

---

## 7. Building Block D — The Substrate

### 7.1 Model

**Qwen3-Coder-30B-A3B** (30B total, 3B active, 128 experts, 8 active per token).

On the 4090 (24 GB), Q5_K_M (~20 GB) fits entirely in VRAM. Expert streaming becomes obsolete, PCIe irrelevant. Realistic speed: 40–70 tok/s.

### 7.2 Activation sparsity

The sparse activation of the MoE is the natural structure for the question memory. Additionally:

1. ReLU instead of GELU → 50–90% zeros
2. Fine-grained MoE → finer patterns
3. Mixture-of-Depths → sparsity in depth
4. Activation logging per token → empirical basis

### 7.3 Offloading (laptop only)

On the laptop (4 GB VRAM), hot experts in VRAM, rest in RAM. PCIe 4.0 x8 ≈ 16 GB/s → ~15 tok/s ceiling, with hot-set cache 20–30 tok/s. On the server unnecessary.

---

## 8. Building Block E — Compression & Operation

Order by effect:

1. Quantization (Q5 → Q4)
2. Speculative Decoding (0.5B draft)
3. KV-/prompt-caching
4. Keep context small (2–4k)
5. Distillation teacher → student
6. Expert pruning (whole experts, Wanda score, recovery)

Expert pruning is the clean version of the original pruning idea: no GPU-unfriendly sparse mask, importance signals come from the router.

---

## 9. Data Model

```
~/.fragmente/
  qmem/
    qa_pairs.jsonl        # declarative knowledge
    traces.jsonl          # procedural procedure
    negativ.jsonl         # refuted hypotheses (negative archive)
    clusters.json         # paraphrase clusters
  corpus/
    train.jsonl           # 60 %
    valid.jsonl           # 20 %, for policy choice (abort threshold, cluster threshold)
    test.jsonl            # 20 %, never touched until final evaluation
  adapters/
    <category>/           # LoRA per specialist
  logs/
    activations.jsonl     # per token, which units fire
    inference_log.jsonl   # task, question, answer, verifier, n_confirmed/n_refuted
  eval/
    baseline.json         # the numbers against which everything is measured
```

---

## 10. Roadmap

| Phase | Content | Result |
|---|---|---|
| **0** | Corpus: 100–300 real tasks, 20% held-out | Training data |
| **1** | Baseline: Qwen3-Coder-30B-A3B Q5, router, metrics | Reference numbers |
| **2** | Question memory: schema, retrieval, consolidation | Q-Mem v1 |
| **3** | Learning loop: hypothesis, verifier, reframe | closed loop |
| **4** | Specialists: LoRA + router + fallback | experts |
| **5** | Compression: Q4, speculative decoding, optional pruning | faster operation |

**Ablations (mandatory, not optional):**

| Ablation | Tests |
|---|---|
| Document RAG instead of question RAG | Thesis 1 (distribution) |
| Similarity confidence instead of test confidence | Thesis 2 (proof) |
| with/without decay | Thesis 3 (consolidation) |
| with/without negative archive | Thesis 4 (non-confirmation) |
| Task instead of building block as memory unit | Thesis 0 (base rate) |

Without these controls, every "improvement" is unattributable.

**Experiment A** (specialists) and **Experiment B** (question memory) run in parallel and couple: B generates the corpus for A.

---

## 11. Metrics

| Quantity | Definition |
|---|---|
| `pass@1` | verifier green on first attempt |
| `repetition rate` | share of tasks that can be decomposed into known building blocks (Thesis 0) |
| `retrieval_precision@k` | share of relevant questions among top-k |
| `proof` | share of links that passed under test |
| `reframe_rate` | share of tasks that required a reframe |
| `latency` | seconds per task, against `maximum_allowed_time` |
| `tok_s` | throughput, against baseline |

The baseline from Phase 1 is the only reference. Without it, every "improvement" is noise.

---

## 12. Risks and Countermeasures

| Risk | Countermeasure |
|---|---|
| **Inactive ≠ dispensable** (pruning) | Held-out + general regression, never used for pruning |
| **Coverage gap** (Q-Mem) | fallback to base/web, miss explicitly made |
| **Paraphrase explosion** | cluster + canonical question |
| **Aging** | `world_version` + provenance |
| **Wrong stored answers** | verifier channel is mandatory, not optional |
| **Plan-execution mismatch** | feedback channel with error trace, not original task |
| **No cheap verifier** (open design) | hard boundary — no taste here |
| **Sparsity ≠ speed** | only structured (experts, layers) |
| **Model choice outdated** | `world_version` per answer |
| **Reward hacking** (agent writes own tests) | verifier independent from code generator |
| **Self-distillation** (corpus from same loop) | test split + human sample |
| **Two models, one 24-GB budget** | one model for both roles or smaller reasoner |

---

## 13. Hardware

| | Laptop | 4090 Server |
|---|---|---|
| GPU | RTX 500 Ada, 4 GB | RTX 4090, 24 GB |
| Model | Qwen3-Coder-30B-A3B Q4 + offloading | Qwen3-Coder-30B-A3B Q5, fully in VRAM |
| Speed | 8–12 tok/s | 40–70 tok/s |
| RAM | 30 GB, 6.7 free, 4.3 swap | server-typical |
| Tooling | llama.cpp + `--n-cpu-moe` | llama.cpp CUDA, QLoRA |

The server is the actual unlock. The laptop remains for operation and fallback.

---

## 14. Open Questions

1. **Persistent activation state.** No LLM has temporally coherent patterns. A recurrent or top-down component would be the architecturally most interesting step — and is open.
2. **Taste without verifier.** Where no test exists, the system has no value judgment. That is a hard boundary, not an implementation detail.
3. **Consolidation metric.** When is a link "ripe"? Threshold empirically determined.
4. **Introspection as spec.** It is a lossy report of the brain. Build, then check whether it *works* — not whether it *feels right*.
5. **Verifier independence.** Whoever generates tests and code from the same hand creates reward hacking. Open how an independent verifier looks in local operation.
6. **Self-distillation.** If the question memory generates the corpus for the specialists, the corpus is self-referential. Countermeasures (test split, human sample) are named, not implemented.

---

## 15. Origin and Canonical Building Blocks

Raw protocols (ideas from the conversation of 2026-12-05):

- **#1689** — Reasoner/Coder split with verifier
- **#1690** — Specialist program: task suite + distillation + structured pruning
- **#1691** — MoE expert offloading, question-indexed RAG, 4090 server
- **#1692** — Dynamic, fine-grained activation sparsity

Canonical building blocks (NOTE entries in GUPPI):

| ID | Building Block | Concept Reference |
|---|---|---|
| #1694 | Question-Indexed RAG | §4 |
| #1695 | MoE Expert Offloading | §7.3 |
| #1696 | Vector Fuzziness | §4.5 |
| #1697 | Activation Sparsity | §7.2 |
| #1698 | Plan/Execute Split | §5 |
| #1699 | Structured Pruning | §8 |
| #1700 | Learning Loop | §5 |
| #1701 | Model Choice (Research) | §13 |

**#1693** is the pointer to this document, **#1701** the research appendix.

The connecting axis is the self-observation from section 1.

**Note:** All numbers in this document (tok/s, GB, hit rates, prices, indices) are unverified as of 2026-12-05 unless otherwise noted. Re-check before each use.