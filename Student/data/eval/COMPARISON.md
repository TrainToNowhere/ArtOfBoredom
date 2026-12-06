# Evaluation Overview — Fragments Learning Machine

Measurement series on the RTX-4090 server (Ollama; `qwen2.5-coder-local:latest`
as 7B default, `qwen3-coder-30b-a3b:latest` as escalation,
`qwen3-embedding:0.6b` for retrieval). Corpus: 5 tasks (`hello`, `rle`, `lru`,
`semver`, `json_path`); verifier = fixed external `unittest` suites per task.

| Run | Tag | pass_rate | pass@1 | mem_hit | reframe | avg_lat_s | total_s | Note |
|---|---|---|---|---|---|---|---|---|
| Cold (7B, no code store) | `server_cold` | 0.80 | 0.40 | 0.00 | 0.40 | 16.77 | 83.87 | semver rejected |
| Warm (7B, memory hits verified) | `server_warm` | 0.80 | 0.60 | 0.40 | 0.40 | 15.79 | 78.94 | hits = regeneration, no code replay |
| Escalation 7B→30B (1st run) | `server_escalated` | 1.00 | 0.60 | 0.00 | 0.20 | 12.55 | 62.77 | 5/5; semver via 30B |
| Cold (code store + replay) | `codegen_cold` | 0.60 | 0.60 | 0.00 | 0.40 | 13.22 | 66.12 | semver+json_path rejected (variance) |
| Warm (code replay, wide recall) | `codegen_warm2/3` | 0.80 | 0.80 | 0.80 | — | 9.81–10.17 | 50.86 | hello/rle/lru/json_path from memory; n_confirmed accumulates |
| Escalation with teacher loop + temp 0.3 | `final_escalated` | **1.00** | 0.40 | 0.00 | 0.20 | **21.44** | **107.18** | 5/5; semver even by 7B directly (att=1) |

## Main levers (in implementation order)

1. **Proof-based canonicalization (§4.4):** the verified solution (code) is stored
   in the Q-Mem entry; on a memory hit the code is written and re-verified against
   the tests ("a memory hit is a hypothesis, not a fact").
2. **Anisotropy (§4.5, measured):** `qwen3-embedding:0.6b` paraphrase similarities
   lie at 0.73–0.87. Recall thresholds generous (dense ≥ 0.72, Jaccard ≥ 0.30,
   cluster-merge ≥ 0.78); precision is filtered by verification.
3. **Building-block merge in consolidation:** entries verified against the same
   test file belong to one cluster (the test file is the block's specification).
4. **Reward-hacking protection (§12):** the model cannot choose its own tests; the
   verifier forces the fixed external suite.
5. **Two-stage escalation with teacher correction loop:** 7B (fast) → 30B-A3B
   (deterministic, temp 0.3) with its own correction loop (default 2) incl. error
   feedback.

## Findings

- `semver` is hardest for 7B-Q4 (rejected several times), solvable via the
  30B escalation (2/2 on the 1st teacher attempt) and occasionally directly by 7B
  (sampling variance at temp 0.7).
- Warm runs are robust: code replay → verified green → `n_confirmed` grows,
  latency drops (4/5 tasks from memory).
- **Thesis 0 (transfer, `eval_transfer.py`):** the test file as building-block
  specification canonicalizes (`make_llm_canonicalizer`, deterministic temp 0) and
  makes disguised re-uses exactly retrievable:
  `transfer_speckeys2` (warm) `pass_rate 1.0`, `pass@1 1.0`, `memory_hit_rate 1.0`,
  `avg 3.98 s`, `total 19.92 s` — vs cold `pass@1 0.2`, `total 141.6 s`.
- Result files for this table: `server_*.json`, `codegen_*.json`,
  `final_escalated.json`, `base_v7.json`, `transfer_speckeys2.json`.

## Substrate & router runs (2026-12-05, late night)

| Run | Model | pass_rate | pass@1 | mem_hit | reframe | total_s | note |
|---|---|---|---|---|---|---|---|
| `30b_substrate` (cold, base 5) | 30B-A3B alone | **1.00** | **0.80** | 0.00 | **0.00** | 625.2 | no reframes needed; 6x slower than 7B+esc. 107 s |
| `transfer_router` (warm, router) | 30B (env carry-over) | 0.80 | 0.80 | 0.40 | 0.20 | 790.8 | echo/ziprun hits; mru rejected even by 30B |
| `transfer_r7b` (warm, router) | 7B | 0.80 | 0.80 | **0.80** | 0.20 | 62.7 | echo/ziprun/ipcmp/xget hits; only mru fails |

Trade-off (per §13): the 30B substrate alone gives the best single-pass quality
(pass@1 0.8, zero reframes) at ~6x the wall time of the 7B+escalation pipeline
(pass 1.0 in 107 s). `mru` (MRU inversion) is the only unsolved block across all
configurations.

| `final_v2` (cold, everything on) | 7B + 30B esc. | **1.00** | 0.60 | 0.00 | 0.20 | 6.93 | **34.64** | fastest full cold run; semver att=3, json_path reframed |

Specialist note: the router+prompt specialist helps normal transfer (mem_hit 0.8)
but *hurts* `mru` (the LRU expert prior reinforces the wrong eviction policy;
`mru` was rejected in every configuration). Specialist priors must be weakened on
reframe.

---

## 2026-12-06 — RTX PRO 6000 Blackwell: specialist wins, `mru` falls, canonicalization solved

Full tables in `METRICS.md` ("New server" + "Specialist") and
`newhw/SERVER.md`. Headlines:

- **Hardware:** 30B-A3B 5-task cold 625 s → **43 s**; 7B warm **14 s**.
- **Specialist (QLoRA) turned positive.** Fair shared-contract A/B base 0.778 →
  adapter **0.889** (+0.111). Served through the real loop: raw-code adapter
  pass 0.6 (9 JSON fallbacks) → **JSON-contract-trained adapter pass 0.8,
  pass@1 0.6 cold, fallbacks 2**; `json_path` solved. Best pass@1 of any cold run
  so far (7B+esc 0.4; 30B 0.8 at ~6× the time).
- **`mru` is not a boundary.** `qwen3.8:27b` solves the MRU inversion **3/3 cold**;
  the 7B/30B-coder rejections were a model-scale limit, and a worked trace even
  hurts the capable model. The earlier "genuine boundary" reading is retired.
- **Canonicalization solved (Thread #6).** A deterministic `choice` via colibri
  `POST /v1/systemone` (`make_colibri_canonicalizer`) classifies **14/14** test
  files at confidence 1.00, with descriptions that map disguised reuses to their
  base block (`ipcmp → version-compare`, `xget → json-path-lookup`). Scale warm:
  **pass 1.0, mem_hit 0.889** — deterministic, one hit more than the LLM run.
- **Attribution (n=4):** `no_proof 0.90` ≥ `full 0.80`; `no_decay 0.75` is the
  clearest negative.
- **Method note:** the temp-0 LLM canonicalizer drifts under GPU concurrency
  (`transfer_warm_first` mem_hit 0.20 vs 0.80 in three clean replications).
  Measure canonicalizer-dependent rates with controlled concurrency, or use the
  colibri canonicalizer.
