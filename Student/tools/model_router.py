"""Tiny model-routing proxy: one OpenAI endpoint, several backends by model name.

The Fragments loop takes one `TURNS_BASE_URL` but may want to mix models — e.g.
`TURNS_MODEL=specialist` (our served QLoRA adapter on :8001) with
`--escalate qwen3.8:27b` (Ollama on :11434). This proxy reads the request body's
`model` field and forwards to the matching backend.

Env `MODEL_ROUTES` (JSON): {"specialist": "http://127.0.0.1:8001/v1", ...
  "default": "http://127.0.0.1:11434/v1"}. PORT (default 8090).

Run: MODEL_ROUTES='{...}' python3 tools/model_router.py
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PORT = int(os.environ.get("PORT", "8090"))
ROUTES: dict[str, str] = json.loads(os.environ.get("MODEL_ROUTES", "{}"))


def backend_for(model: str) -> str:
    if model in ROUTES:
        return ROUTES[model]
    # tolerate a served name vs a full tag mismatch by longest-prefix match
    for name, url in ROUTES.items():
        if name != "default" and (model.startswith(name) or name.startswith(model.split(":")[0])):
            return url
    return ROUTES.get("default", "http://127.0.0.1:11434/v1")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code: int, body: bytes, ctype: str = "application/json") -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802
        if self.path.rstrip("/").endswith("/v1/models"):
            data = [{"id": n, "object": "model", "owned_by": "router"}
                    for n in ROUTES if n != "default"]
            self._send(200, json.dumps({"object": "list", "data": data}).encode())
        else:
            self._send(404, b"{}")

    def do_POST(self):  # noqa: N802
        n = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(n)
        try:
            model = json.loads(raw).get("model", "")
        except json.JSONDecodeError:
            self._send(400, b'{"error":"bad json"}')
            return
        backend = backend_for(model).rstrip("/")
        # forward the path after the backend's /v1 (e.g. /chat/completions)
        tail = self.path.split("/v1", 1)[1] if "/v1" in self.path else "/chat/completions"
        url = backend + "/v1" + tail
        req = urllib.request.Request(url, data=raw, method="POST",
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=1200) as resp:
                self._send(resp.status, resp.read())
        except urllib.error.HTTPError as exc:
            self._send(exc.code, exc.read())
        except Exception as exc:  # noqa: BLE001
            self._send(502, json.dumps({"error": str(exc)}).encode())


if __name__ == "__main__":
    print(f"[router] port={PORT} routes={ROUTES}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
