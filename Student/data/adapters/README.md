# Specialist layer (CONCEPT_LONG §6) — current implementation

## What is active today

1. **Prompt-specialists via the theme router** (`src/router.py` + orchestrator
   `expert` context): the router picks the theme whose centroid is nearest to the
   task (confidence >= 0.55, else global fallback → base). The theme leader's
   verified `approach` is injected into every reasoner call as EXPERT BACKGROUND.
   No extra weights needed; verified in `transfer_spec` (mem_hit_rate 0.8).

2. **Model-specialists via 2-stage escalation** (`escalate_reasoner`): the 7B fast
   reasoner handles the common case; on red after corrections+reframe, the 30B-A3B
   teacher (temp 0.3, own correction loop) takes over. Adapter-free, uses only
   what Ollama serves.

## Why not LoRA adapters yet

- QLoRA fine-tuning of a 7B–30B coder on this box (2 vCPUs, shared 4090 via
  haishare) is slow and, more importantly, the *specialists that this memory makes
  useful* change with the accumulated question memory — a fixed adapter would go
  stale. The router+prompt and router+model paths adapt at zero training cost.

## How a real LoRA specialist would plug in (blueprint)

1. Collect the confirmed `trace` entries of one theme (canonical key) as
   instruction data: `{"instruction": question, "output": code}`.
2. QLoRA-train (rank 8–16) on the shared base (e.g. `unsloth` + Qwen2.5-Coder-7B
   or 30B-A3B) with a holdout of the theme's tests as eval.
3. Export as `ggml-adapter-*.safetensors`, register in Ollama via `ADAPTER` in a
   Modelfile; router selects the adapter by theme.
4. Fallback to base below the router's confidence threshold (already implemented).

Activation sparsity research (§7.2) remains observational: it needs llama.cpp
layer/output instrumentation that the Ollama runner does not expose; a natural
follow-up on a self-built llama-server + `--completion-token-timings` style
instrumentation.
