"""T14 — prune whole experts from a Qwen3 MoE by router importance (CONCEPT_LONG §8).

Keeps a UNIFORM top-N experts per layer (uniform because the MoE forward uses one
`num_experts`; per-layer counts would fight that). The keep set comes from the T8
router-importance plan (`data/expert_prune_plan.json`) or is computed on the fly.
Surgery: rebuild `mlp.experts` (ModuleList) and `mlp.gate` (Linear) with only the
kept experts, and set `config.num_experts = N`.

    MOE_DIR=~/qwen3_moe python3 tools/prune_moe_experts.py \
        --plan data/expert_prune_plan.json --ratio 50 --out ~/qwen3_moe_pruned50

Then serve it with lora/serve_adapter.py (base=~/qwen3_moe_pruned50) and compare the
9 building-block specs to the full model.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

import torch
from transformers import AutoModelForCausalLM, AutoTokenizer

ROOT = Path(__file__).resolve().parents[1]


def keep_ids_uniform(plan_path: Path, ratio_pct: int) -> list[int]:
    """Union-safe per-layer top-N, then intersect to a uniform count (smallest N)."""
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    key = f"{ratio_pct}%"
    per_layer = [set(l["keep"][key]["experts"]) for l in plan["layers"]]
    n = min(len(s) for s in per_layer)  # uniform count
    # keep each layer's own top-N (ids differ per layer); return per-layer lists
    return [sorted(s)[:n] for s in per_layer]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--moe", default=os.environ.get("MOE_DIR", str(Path.home() / "qwen3_moe")))
    ap.add_argument("--plan", default=str(ROOT / "data" / "expert_prune_plan.json"))
    ap.add_argument("--ratio", type=int, default=50, choices=[25, 50, 75])
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    per_layer = keep_ids_uniform(Path(args.plan), args.ratio)
    n_keep = min(len(x) for x in per_layer)
    print(f"[prune] keeping {n_keep} experts/layer (ratio {args.ratio}%)", flush=True)
    tokenizer = AutoTokenizer.from_pretrained(args.moe, trust_remote_code=True)
    # The full MoE is ~60 GB; the pod has 32 GB RAM, so the model must sit on the
    # GPU (91 GB usable) for the surgery. Save afterwards, then serve.
    model = AutoModelForCausalLM.from_pretrained(
        args.moe, torch_dtype=torch.bfloat16, device_map="auto", trust_remote_code=True)
    model.eval()

    # transformers >= 5.x: Qwen3MoeExperts stores experts as 3D tensors
    # (gate_up_proj [E, 2I, H], down_proj [E, H, I]) and Qwen3MoeTopKRouter has
    # weight [E, H]. Pruning = slice dim 0 of all three and set num_experts.
    pruned = 0
    for i, layer in enumerate(model.model.layers):
        mlp = getattr(layer, "mlp", None)
        if mlp is None or not hasattr(mlp, "experts"):
            continue
        ex, rt = mlp.experts, mlp.gate
        e_cur = getattr(ex, "num_experts", ex.gate_up_proj.shape[0])
        ids = per_layer[i] if i < len(per_layer) else list(range(e_cur))
        ids = [j for j in ids if j < e_cur][:n_keep]
        with torch.no_grad():
            ex.gate_up_proj = torch.nn.Parameter(ex.gate_up_proj.data[ids].contiguous())
            ex.down_proj = torch.nn.Parameter(ex.down_proj.data[ids].contiguous())
            rt.weight = torch.nn.Parameter(rt.weight.data[ids].contiguous())
        ex.num_experts = len(ids)
        rt.num_experts = len(ids)
        pruned += 1
    model.config.num_experts = n_keep
    print(f"[prune] patched {pruned} MoE layers -> num_experts={n_keep}", flush=True)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    model.save_pretrained(out, safe_serialization=True)
    tokenizer.save_pretrained(out)
    print(f"[prune] saved -> {out}", flush=True)


if __name__ == "__main__":
    main()
