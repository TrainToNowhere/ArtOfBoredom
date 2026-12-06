"""T8/T10 — profile which MoE experts a task's tokens activate (router hook).

Loads a Qwen3-style MoE with transformers, hooks every router (`layers.N.mlp.gate`),
and records the top-k experts chosen per layer for a prompt. Output:
  - one `block -> expert histogram` row per prompt (schema of tools/expert_profile.py)
  - optional `logs/activations.jsonl` records (per-prompt, per-layer top-k counts)

This is the empirical basis for §7.2 (activation sparsity) and the user's
"record expert patterns / extract-and-pack experts" idea. It needs the HF weights
(env MOE_DIR, default ~/qwen3_moe) and a GPU.

Run:
  MOE_DIR=~/qwen3_moe python3 tools/moe_router_probe.py \
      --spec facts.jsonl --out data/expert_profiles.jsonl --activations logs/activations.jsonl
where facts.jsonl is {"block": <name>, "prompt": <text>} lines.
"""

from __future__ import annotations

import argparse
import json
import os
from collections import defaultdict
from pathlib import Path

import torch
from transformers import AutoModelForCausalLM, AutoTokenizer

MOE_DIR = os.environ.get("MOE_DIR", str(Path.home() / "qwen3_moe"))
TOPK = int(os.environ.get("MOE_TOPK", "8"))


class RouterRecorder:
    """Forward hooks on every `...mlp.gate` module; keeps top-k expert ids."""

    def __init__(self, topk: int):
        self.topk = topk
        self.handles: list = []
        self.rows: list[dict] = []          # per (call, layer, position)
        self.counts: dict[int, dict[int, int]] = defaultdict(lambda: defaultdict(int))
        self._layer: dict[int, int] = {}    # module id -> layer index

    def attach(self, model) -> int:
        n = 0
        for name, mod in model.named_modules():
            if name.endswith(".mlp.gate"):
                layer = int(name.split("layers.")[1].split(".")[0])
                self._layer[id(mod)] = layer
                self.handles.append(mod.register_forward_hook(self._hook))
                n += 1
        return n

    def _hook(self, module, inputs, output):
        layer = self._layer.get(id(module), -1)
        logits = output[0] if isinstance(output, tuple) else output
        logits = logits.detach().float()
        k = min(self.topk, logits.shape[-1])
        ids = torch.topk(logits, k, dim=-1).indices.cpu().tolist()
        for pos, row in enumerate(ids):
            self.rows.append({"layer": layer, "pos": pos, "experts": row})
            for e in row:
                self.counts[layer][e] += 1

    def detach(self):
        for h in self.handles:
            h.remove()
        self.handles.clear()


def block_row(block: str, counts: dict[int, dict[int, int]], source: str) -> dict:
    layers = []
    for layer in sorted(counts):
        c = dict(sorted(counts[layer].items(), key=lambda kv: kv[1], reverse=True))
        layers.append({"layer": layer, "n_experts": len(c), "counts": c})
    return {"block": block, "source": source, "n_layers": len(layers),
            "n_distinct_experts": sum(l["n_experts"] for l in layers), "layers": layers}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--spec", required=True, help="jsonl of {block, prompt}")
    ap.add_argument("--out", default="data/expert_profiles.jsonl")
    ap.add_argument("--activations", default="")
    ap.add_argument("--max-new-tokens", type=int, default=0,
                    help="if >0, run a short generation so every layer sees several tokens")
    args = ap.parse_args()

    print(f"[moe] loading {MOE_DIR}", flush=True)
    tok = AutoTokenizer.from_pretrained(MOE_DIR, trust_remote_code=True)
    model = AutoModelForCausalLM.from_pretrained(
        MOE_DIR, torch_dtype=torch.bfloat16, device_map="auto", trust_remote_code=True)
    model.eval()

    specs = [json.loads(l) for l in Path(args.spec).read_text(encoding="utf-8").splitlines() if l.strip()]
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    if args.activations:
        Path(args.activations).parent.mkdir(parents=True, exist_ok=True)
    act_f = open(args.activations, "a", encoding="utf-8") if args.activations else None

    rows_out = []
    for spec in specs:
        rec = RouterRecorder(TOPK)
        n = rec.attach(model)
        ids = tok(spec["prompt"], return_tensors="pt").to(model.device)
        with torch.no_grad():
            if args.max_new_tokens > 0:
                model.generate(**ids, max_new_tokens=args.max_new_tokens, do_sample=False)
            else:
                model(**ids)
        rec.detach()
        row = block_row(spec["block"], rec.counts, source=f"{MOE_DIR} (router hook)")
        rows_out.append(row)
        with out.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        if act_f:
            act_f.write(json.dumps({"block": spec["block"], "router_calls": len(rec.rows),
                                    "layers_with_hooks": n,
                                    "activations": rec.rows}, ensure_ascii=False) + "\n")
        print(f"[moe] {spec['block']}: {len(rec.counts)} layers, "
              f"{row['n_distinct_experts']} distinct experts", flush=True)

    if act_f:
        act_f.close()
    print(f"[moe] wrote {len(rows_out)} profiles -> {out}", flush=True)


if __name__ == "__main__":
    main()
