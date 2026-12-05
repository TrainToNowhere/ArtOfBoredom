# Metrics — Fragments Learning Machine (CONCEPT_LONG §11)

Status: after all series runs on the RTX-4090 (Ollama `qwen2.5-coder-local:latest`
7B default, `qwen3-coder-30b-a3b:latest` escalation, `qwen3-embedding:0.6b` for
retrieval/router). Detailed JSON: `METRICS.json`.

## Corpus runs (pass-rate and related)

| Run | pass_rate | pass@1 | reframe | mem_hit | avg_s | total_s | Note |
|---|---|---|---|---|---|---|---|
| `final_escalated` (base 5, 7B+30B) | 1.00 | 0.40 | 0.20 | 0.00 | 21.4 | 107.2 | semver once via 7B directly |
| `transfer_speckeys2` (warm, spec keys) | 1.00 | 1.00 | 0.00 | 1.00 | 3.98 | 19.9 | all transfer via memory |
| `abl_full` (cold, control) | 0.80 | 0.60 | 0.40 | 0.00 | 9.3 | 46.6 | semver rejected |
| `abl_no_proof` | 0.80 | 0.80 | 0.40 | 0.00 | 7.7 | 38.6 | |
| `abl_no_decay` | 0.60 | 0.40 | 0.40 | 0.00 | 10.9 | 54.7 | |
| `abl_no_negatives` | 1.00 | 0.20 | 0.00 | 0.00 | 6.5 | 32.5 | semver att=1 |
| `abl_no_speckeys` | 0.80 | 0.20 | 0.20 | 0.00 | 8.4 | 42.2 | |

Ablations: single samples (n=5), exploratory; multi-seed run in
`abl_seeded_*.json` (3 seeds/config) for attribution signals.

## Core quantities

- **proof_share** = 1.0 (6/6 stored base entries test-confirmed; incl. transfer
  memory 10/11 = 0.91, 1 rejected).
- **repetition_rate** = 1.0 in the full memory (all 10 spec keys present);
  0.6 with base-only memory (6 known blocks of the 10 corpus tasks).
- **retrieval_precision@1** (10 labeled query→block mappings, base-only memory):

| Mode | precision@1 | Themes |
|---|---:|---:|
| Router off (BM25 + dense global) | 1.0 (10/10) | – |
| Router on (centroid sub-index + fallback) | 1.0 (10/10) | 6 |

  - Transfer visible: `xget` (dotted-path-lookup) hits `json-path-lookup`
    (canonical cosine 0.765 ≥ 0.72), `mru` hits `cache-eviction` exactly.
  - Scale extension (14 labeled queries, base-only memory = 7 blocks):
    precision@1 = 0.857 (12/14) with router on and off; the 2 misses are
    `palin`/`tempconv`, whose only stored entries are transfer-sourced and are
    excluded from the base-only memory (honest measurement). Router keeps parity
    at 7 themes.
  - Caution: an embedding timeout during one metrics run produced a spurious
    p@1 = 0.0; rerun gave the stable 0.857. Metrics runs need a healthy embedder.

## Scale corpus (2026-12-05 late, `eval_scale.py`)

| Run | pass_rate | pass@1 | mem_hit | reframe | avg_s | total_s |
|---|---|---|---|---|---|---|
| `scale_cold` (9 tasks, empty memory) | 0.889 | 0.778 | 0.00 | 0.222 | 6.92 | 62.31 |
| `scale_warm_router` (9 tasks, memory, router) | **1.00** | 0.889 | **0.889** | **0.00** | 3.91 | 36.75 |

Memory grew 5 → 9 building blocks without hurting precision (8/9 spec-key hits)
and halved average latency; the only non-hit (`semver`, previously rejected)
was solved fresh in 2 attempts.

## Definitions (aligned with §11)

- `pass@1`: verifier green on the 1st attempt (no escalation).
- `pass_rate`: share of confirmed tasks.
- `reframe_rate`: share of tasks that needed the reframe operator.
- `memory_hit_rate`: share of tasks that ended as a memory hit.
- `proof_share`: `confirmed / total` in QMem (test proof, not similarity).
- `repetition_rate`: share of corpus spec keys already present in memory.
- `retrieval_precision@1`: top-1 canonical match embedding-near (≥0.72) to the
  gold building-block canonical.
