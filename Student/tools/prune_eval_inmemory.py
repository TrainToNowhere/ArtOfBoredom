"""T14 — in-memory expert-prune evaluation (no disk write).

Loads Qwen3-Coder-30B-A3B on the GPU, measures language-model loss on the verified
corpus, then prunes each MoE layer to its top-N experts (router importance from T8)
IN PLACE and measures loss again. This tests the §8 pruning lever without saving a
~30 GB model (the pod's disk is tight).

    MOE_DIR=~/qwen3_moe python3 tools/prune_eval_inmemory.py \
        --plan data/expert_prune_plan.json --ratio 50 --corpus data/lora/train.jsonl
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

import torch
from transformers import AutoModelForCausalLM, AutoTokenizer

ROOT = Path(__file__).resolve().parents[1]


def keep_ids(plan_path: Path, ratio_pct: int) -> list[list[int]]:
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    per_layer = [sorted(l["keep"][f"{ratio_pct}%"]["experts"]) for l in plan["layers"]]
    n = min(len(s) for s in per_layer)
    return [s[:n] for s in per_layer]


def prune_inplace(model, per_layer: list[list[int]], n_keep: int) -> int:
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
    return pruned


def lm_loss(model, tok, texts: list[str]) -> float:
    tot, n = 0.0, 0
    for t in texts:
        ids = tok(t, return_tensors="pt", truncation=True, max_length=1024).to(model.device)
        with torch.no_grad():
            out = model(**ids, labels=ids["input_ids"])
        k = int(ids["input_ids"].numel())
        tot += float(out.loss) * k
        n += k
    return tot / max(n, 1)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--moe", default=os.environ.get("MOE_DIR", str(Path.home() / "qwen3_moe")))
    ap.add_argument("--plan", default=str(ROOT / "data" / "expert_prune_plan.json"))
    ap.add_argument("--ratio", type=int, default=50, choices=[25, 50, 75])
    ap.add_argument("--corpus", default=str(ROOT / "data" / "lora" / "train.jsonl"))
    ap.add_argument("--out", default=str(ROOT / "data" / "eval" / "newhw" / "prune_loss.json"))
    args = ap.parse_args()

    texts = []
    p = Path(args.corpus)
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                texts.append(" ".join(m["content"] for m in row["messages"]))
    if not texts:
        texts = [json.loads(l)["prompt"] for l in (ROOT / "data" / "moe_spec.jsonl").read_text().splitlines() if l.strip()]

    print(f"[prune-eval] loading {args.moe}", flush=True)
    tok = AutoTokenizer.from_pretrained(args.moe, trust_remote_code=True)
    model = AutoModelForCausalLM.from_pretrained(
        args.moe, torch_dtype=torch.bfloat16, device_map="auto", trust_remote_code=True)
    model.eval()

    loss_full = lm_loss(model, tok, texts)
    per_layer = keep_ids(Path(args.plan), args.ratio)
    n_keep = min(len(x) for x in per_layer)
    pruned = prune_inplace(model, per_layer, n_keep)
    loss_pruned = lm_loss(model, tok, texts)

    res = {"ratio_pct": args.ratio, "n_experts_full": 128, "n_experts_kept": n_keep,
           "layers_pruned": pruned, "n_texts": len(texts),
           "loss_full": round(loss_full, 4), "perplexity_full": round(float(torch.exp(torch.tensor(loss_full))), 3),
           "loss_pruned": round(loss_pruned, 4), "perplexity_pruned": round(float(torch.exp(torch.tensor(loss_pruned))), 3),
           "loss_delta": round(loss_pruned - loss_full, 4)}
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(res, indent=2), encoding="utf-8")
    print(json.dumps(res, indent=2), flush=True)


if __name__ == "__main__":
    main()
