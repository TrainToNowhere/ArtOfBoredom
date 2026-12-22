# GPU server — RTX PRO 6000 Blackwell (replaces the RTX 4090 box)

Assigned 2026-12-06. SSH: (host + port in `~/.ssh/config`) (alias `gpu-fragments`,
key auth; the initial password lives only outside the repo).

## Hardware (measured)

| Item | Value |
|---|---|
| GPU | NVIDIA RTX PRO 6000 Blackwell Server Edition |
| VRAM | 96 GB (97 887 MiB), compute capability 12.0 (sm_120) |
| Driver / CUDA | 580.196.07 / CUDA 13.0 runtime, toolkit `nvcc 12.6` |
| CPU | 16 vCPUs |
| RAM | 32 GB, no swap |
| Disk | 268 GB (overlay) |
| OS | Ubuntu 24.04.1 LTS |

## Provisioning (done 2026-12-06)

- `ollama` (bundled CUDA runtime → supports Blackwell; no local CUDA build needed).
- systemd override `/etc/systemd/system/ollama.service.d/override.conf`:
  `OLLAMA_FLASH_ATTENTION=1`, `OLLAMA_KV_CACHE_TYPE=q8_0`,
  `OLLAMA_KEEP_ALIVE=60m`, `OLLAMA_MAX_LOADED_MODELS=3`,
  `OLLAMA_NUM_PARALLEL=4`, `OLLAMA_CONTEXT_LENGTH=32768`.
  - **Load-bearing:** the 30B-A3B model defaults to a 256k context; uncapped it
    loaded **75 GB** VRAM. Capping at 32k dropped it to **25 GB** and freed the
    box for parallel models (7B 9.1 GB, embed 3.0 GB ≈ 36 GB total).
- Models (aliases kept for repo compatibility):
  - `qwen2.5-coder:7b` → aliased `qwen2.5-coder-local:latest`
  - `qwen3-coder:30b` → aliased `qwen3-coder-30b-a3b:latest`
  - `qwen3-embedding:0.6b`
- venv `~/venv`: `torch 2.11.0+cu128` (CUDA ok, capability (12,0)),
  `transformers 5.26.0`, `peft 0.22.0`, `bitsandbytes 0.50.2`, `datasets`.
- HF base for QLoRA: `~/moe_base` = `Qwen/Qwen2.5-Coder-7B-Instruct`.

## Speed vs the old 4090 (same code)

| Run | 4090 (old) | PRO 6000 (new) | speedup |
|---|---|---|---|
| 30B-A3B substrate, 5-task cold | 625.2 s | **43.1 s** | ~14.5× |
| 7B+esc, 5-task cold | 107.2 s | 60.7 s* | ~1.8×* |
| 7B, 5-task warm (all memory hits) | — | **14.0 s** | — |

\* measured while 3 experiments ran concurrently.

## Measurement hygiene finding

Three identical transfer runs reproduce exactly (`pass 0.8, mem_hit 0.8`), but a
first run under **heavy GPU concurrency** (3 processes + an uncapped 256k-context
30B) produced `mem_hit 0.2` with visibly noisy LLM canonicalizer keys
(`ipcmp → dotted-path-lookup`, garbage keys). At temp 0 the canonicalizer is only
deterministic when requests are not perturbed by parallel-slot batching.
**Rule: measure canonicalizer-dependent pass rates with controlled concurrency.**
