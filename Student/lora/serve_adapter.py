"""Minimal OpenAI-compatible server for a base+LoRA specialist (GPU, no llama.cpp).

Purpose: serve the QLoRA specialist so the real Fragments loop can talk to it
through the same `POST /v1/chat/completions` contract as Ollama. This avoids the
GGUF/`llama-server` path (which needs a CUDA toolkit >= 12.8 for Blackwell here).

Env: BASE_MODEL (~/moe_base), ADAPTER, SERVED_NAME (default `specialist`),
PORT (default 8001).

Run (on the GPU server, venv):
  BASE_MODEL=~/moe_base ADAPTER=~/exp/lora/data/adapters/coder-r16-sd \
    ~/venv/bin/python lora/serve_adapter.py
"""

from __future__ import annotations

import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import torch
from transformers import AutoModelForCausalLM, AutoTokenizer
from peft import PeftModel

BASE_MODEL = os.environ.get("BASE_MODEL", str(Path.home() / "moe_base"))
ADAPTER = os.environ.get("ADAPTER", "")
# T11: multiple per-theme adapters on one base, selected per request via `model`.
# ADAPTERS is JSON {"theme": "path", ...}; the served list also exposes "base".
ADAPTERS = json.loads(os.environ.get("ADAPTERS", "{}"))
SERVED_NAME = os.environ.get("SERVED_NAME", "specialist")
PORT = int(os.environ.get("PORT", "8001"))

print(f"[serve] loading {BASE_MODEL} adapter={ADAPTER or '(none)'}", flush=True)
tokenizer = AutoTokenizer.from_pretrained(BASE_MODEL, trust_remote_code=True)
if tokenizer.pad_token_id is None:
    tokenizer.pad_token = tokenizer.eos_token
model = AutoModelForCausalLM.from_pretrained(
    BASE_MODEL, torch_dtype=torch.bfloat16, device_map="auto", trust_remote_code=True)
if ADAPTERS:
    names = list(ADAPTERS)
    model = PeftModel.from_pretrained(model, ADAPTERS[names[0]], adapter_name=names[0])
    for n in names[1:]:
        model.load_adapter(ADAPTERS[n], adapter_name=n)
    print(f"[serve] adapters: {names} (+ 'base')", flush=True)
elif ADAPTER:
    model = PeftModel.from_pretrained(model, ADAPTER)
    model = model.merge_and_unload()
model.eval()
_lock = threading.Lock()
print("[serve] ready", flush=True)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):  # quiet
        pass

    def _json(self, code: int, obj: dict) -> None:
        data = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):  # noqa: N802
        if self.path.rstrip("/").endswith("/v1/models"):
            ids = [SERVED_NAME] + list(ADAPTERS) + (["base"] if ADAPTERS else [])
            self._json(200, {"object": "list", "data": [
                {"id": i, "object": "model", "owned_by": "local"} for i in ids]})
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self):  # noqa: N802
        if not self.path.rstrip("/").endswith("/chat/completions"):
            self._json(404, {"error": "not found"})
            return
        n = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(n).decode("utf-8"))
        messages = body.get("messages", [])
        max_new = int(body.get("max_tokens", 1024))
        # T11 hot-swap: pick the per-theme adapter named by the request's `model`.
        if ADAPTERS:
            req_model = body.get("model", "")
            if req_model in ADAPTERS:
                model.set_adapter(req_model)
                model.enable_adapter_layers()
            else:
                model.disable_adapter_layers()
        text = tokenizer.apply_chat_template(
            messages, tokenize=False, add_generation_prompt=True)
        ids = tokenizer(text, return_tensors="pt").to(model.device)
        with _lock, torch.no_grad():
            out = model.generate(
                **ids, max_new_tokens=max_new, do_sample=False,
                pad_token_id=tokenizer.pad_token_id)
        content = tokenizer.decode(
            out[0][ids["input_ids"].shape[1]:], skip_special_tokens=True)
        self._json(200, {
            "id": f"chatcmpl-{int(time.time())}",
            "object": "chat.completion",
            "model": SERVED_NAME,
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant", "content": content}}],
            "usage": {"completion_tokens": int(out.shape[1] - ids["input_ids"].shape[1])},
        })


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
