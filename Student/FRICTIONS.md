# Frictions — measured system-level costs worth removing

> A friction is a first-class finding (like a negative result). Waiting is a
> cost, not normal. Log it, quantify it, then remove it. Newest first.

## F1 — `haishare` GPU time-sharing: our OWN idle models steal the slots (fixed)

**Symptom.** Long torch jobs stall with
`haishare: waiting for a GPU slot, expected in about N s` (39 waits in one
300-step QLoRA run; each 40–180 s).

**What it is.** `haishare` is a multi-tenant vGPU proxy: CUDA calls are
intercepted (`/etc/ld.so.preload` → `/opt/haishare/libhaishare.so`) and
multiplexed through a scheduler at `10.100.182.93:49600` across pods of pool
`143`. Each GPU context owns a `hostarena_<id>` segment in `/dev/shm/haishare`
and a `live_<id>` heartbeat.

**Measured root cause (2026-12-06).** All 4 GPU contexts belonged to **us**:
3 idle `llama-server` (Ollama 7B / 30B / embed) + the training python. The
scheduler fair-shares time across contexts, so the *idle resident models* took
~3/4 of the slices. After `ollama stop` of all models: VRAM 51 GB → 15 GB, the
training rate rose to ~9 steps/min, and only 2 transition waits remained
(constant stalls before). **The friction is our own idle arenas, not pool
admission.**

**Fix (measured, safe).**
1. Before a dedicated GPU job (train/eval), `ollama stop` the models to free our
   arenas; reload afterwards.
2. Keep `OLLAMA_KEEP_ALIVE` **short** (e.g. 5 m) so idle models self-unload
   instead of holding slices forever. (Do **not** set `KEEP_ALIVE=-1`.)
3. Multiplexing inference through one Ollama is good, but resident models cost
   slots — unload them when a heavy job needs the GPU.
4. Never hog slots across tenants; we only need to stop competing with ourselves.

**Second occurrence (2026-12-06, live).** The eval scripts build a Retriever with
`use_embeddings=True`, so any run reloads `qwen3-embedding:0.6b` into Ollama — an
arena that then time-shares against a served torch model. Two runs against the
served specialist stalled for ~10 min in `haishare` waits for this reason.
**Fix:** set `EMBED_BASE_URL=http://127.0.0.1:9/v1` (a dead port) for runs that do
not need dense retrieval — the `Embedder` disables itself after one refused
connection, and the colibri canonicalizer + BM25 carry retrieval. GPU utilisation
drops to a single torch context and the run proceeds at full speed.

**Status.** Confirmed by before/after measurement; keep-alive config change pending.

## F0 — template

**Symptom.** **Cost (measured).** **Root cause.** **Fix.** **Status.**
