"""T13 — measure speculative-decoding ACCEPTANCE (robust, no assisted-generation path).

The transformers `assistant_model` path is fragile (tokenizer check + a Qwen2
reshape bug). Speculative decoding's speedup is governed by the ACCEPTANCE RATE:
how many of the draft's k proposed tokens the big model agrees with. This measures
it directly: draft proposes k greedy tokens, ONE big-model forward over the extended
sequence verifies them, and the longest matching prefix (+1 big token) is kept.

Reported: acceptance rate (accepted / proposed) and tokens-per-big-forward (the
forward-count speedup proxy vs 1.0 for plain greedy).

    ~/venv/bin/python experiments/perf/spec_decode_acceptance.py --k 6 --steps 24
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

import torch
from transformers import AutoModelForCausalLM, AutoTokenizer

ROOT = Path(__file__).resolve().parents[2]
BASE = os.environ.get("BASE_MODEL", str(Path.home() / "moe_base"))
DRAFT = os.environ.get("DRAFT_MODEL", "Qwen/Qwen2.5-Coder-0.5B-Instruct")
PROMPT = ("Write a complete Python module implementing run-length encoding "
          "(encode/decode, multi-digit counts, empty string).")


@torch.no_grad()
def greedy_next(model, tok, text, device):
    ids = tok(text, return_tensors="pt").input_ids.to(device)
    return int(model(ids).logits[0, -1].argmax())


@torch.no_grad()
def draft_k(draft, tok, text, k, device):
    props = []
    for _ in range(k):
        t = greedy_next(draft, tok, text + tok.decode(props), device)
        props.append(t)
        if t == tok.eos_token_id:
            break
    return props


@torch.no_grad()
def verify(big, tok, text, props, device):
    """One big forward over text+props; return how many props the big model agrees with."""
    ids = tok(text, return_tensors="pt").input_ids.to(device)
    full = ids
    for p in props:
        full = torch.cat([full, torch.tensor([[p]], device=device)], dim=1)
    logits = big(full).logits[0]           # [L, vocab]
    start = ids.shape[1]
    accepted = 0
    for i, p in enumerate(props):
        pred = int(logits[start + i - 1].argmax())
        if pred == p:
            accepted += 1
        else:
            break
    return accepted


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--k", type=int, default=6, help="draft tokens per verify")
    ap.add_argument("--steps", type=int, default=24, help="verify rounds")
    ap.add_argument("--out", default=str(ROOT / "data" / "eval" / "newhw" / "spec_decode_acceptance.json"))
    args = ap.parse_args()

    print(f"[spec] base={BASE} draft={DRAFT}", flush=True)
    tok = AutoTokenizer.from_pretrained(BASE, trust_remote_code=True)
    big = AutoModelForCausalLM.from_pretrained(BASE, torch_dtype=torch.bfloat16,
                                               device_map="auto", trust_remote_code=True).eval()
    draft = AutoModelForCausalLM.from_pretrained(DRAFT, torch_dtype=torch.bfloat16,
                                                 device_map="auto", trust_remote_code=True).eval()
    device = big.device

    text = PROMPT
    proposed = 0
    accepted_total = 0
    big_forwards = 0
    produced = 0
    for _ in range(args.steps):
        props = draft_k(draft, tok, text, args.k, device)
        if not props:
            break
        acc = verify(big, tok, text, props, device)
        big_forwards += 1
        proposed += len(props)
        accepted_total += acc
        # advance: accepted draft tokens + the big model's own next token
        text = text + tok.decode(props[:acc])
        next_t = greedy_next(big, tok, text, device)
        text = text + tok.decode([next_t])
        produced += acc + 1
        if next_t == tok.eos_token_id:
            break

    accept_rate = accepted_total / max(proposed, 1)
    tokens_per_forward = produced / max(big_forwards, 1)
    res = {"base": BASE, "draft": DRAFT, "k": args.k, "steps": big_forwards,
           "proposed": proposed, "accepted": accepted_total,
           "acceptance_rate": round(accept_rate, 3),
           "tokens_per_big_forward": round(tokens_per_forward, 3),
           "estimated_speedup_vs_greedy": round(tokens_per_forward, 3),
           "note": "speedup proxy = tokens produced per big-model forward; the draft is ~14x smaller"}
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(res, indent=2), encoding="utf-8")
    print(json.dumps(res, indent=2), flush=True)


if __name__ == "__main__":
    main()
