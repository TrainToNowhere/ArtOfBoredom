# PLAN — working list (created 2026-12-06)

Priorised backlog to move Fragments from "concept partially realised" to a usable
coding agent + a real MoE substrate. Each task carries: owner lane (which process
runs it), dependency, and the concept section it serves.

Lanes: **[GPU]** = needs the shared GPU; **[CPU]** = local/CPU only; **[code]** =
repo change (+ tests). Lanes run in parallel.

## Now / in progress

| ID | Task | Lane | Serves | Status |
|---|---|---|---|---|
| T1 | Close `semver`: harvest verified semver solutions, enrich the JSON dataset, retrain + serve + eval | [GPU] | §6, §10 | running (chain `semver_chain`) |
| T2 | CLI wrapper `fragments solve` → usable as a coding agent (target file + test command) | [code] | §5, §10 | todo |
| T3 | `PLAN.md` + task distribution | [code] | — | done |

## Next (ordered by effect)

| ID | Task | Lane | Serves | Note |
|---|---|---|---|---|
| T4 | **Reranker** (cross-encoder) after RRF; measure p@1 | [GPU] | §4.5 | §4.5 calls it the largest precision lever |
| T5 | **Confidence-gated verification** (only verify when similarity/confidence is low) | [code] | §5, §10 | n=4 ablation: `no_proof 0.90 ≥ full 0.80` |
| T6 | Context 2–4k + measure latency vs 32k | [code] | §8 | concept §8 item 4 |
| T7 | **MoE substrate specialist**: QLoRA on Qwen3-Coder-30B-A3B **shared layers** + router | [GPU] | §6.1/§6.3, §7.1 | the real §6.3 test; 7B is dense |
| T8 | **Expert profiling of the MoE** on our task suite (hook router logits in HF transformers) | [GPU] | §7.2, MoE idea | basis for the user's "extract/pack experts" |
| T9 | **Expert selection / herding**: pick the per-block expert subset from T8 → pruned/custom MoE candidate | [GPU] | §8, §7.2 | follow-on to T8; deeper research |
| T10 | **Activation logging** (`logs/activations.jsonl`) via the HF hook | [GPU] | §9, §7.2 | reuses T8's hook |
| T11 | per-theme adapters + automatic hot-swap in the loop | [GPU]+[code] | §6.1 | needs a few trained adapters |
| T12 | **Corpus (Phase 0)**: grow to ~100 tasks via self-distillation (verified) | [GPU] | §10 | makes training meaningful |
| T13 | Speculative decoding (0.5B draft) | [GPU] | §8 | perf |
| T14 | Expert pruning (whole experts, router importance) | [GPU] | §8 | heavy; after T8/T9 |
| T15 | Self-distillation countermeasures: proper train/valid/test split + human sample | [code] | §12, §10 | anti-collapse |
| T16 | Test-author specialist (independent from code generator) | [GPU] | §6, §12 | reward-hacking care |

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
