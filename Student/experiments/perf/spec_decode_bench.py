"""T13 — speculative decoding bench: 7B alone vs 7B + a 0.5B draft (CONCEPT_LONG §8).

Assisted generation: a small draft model proposes tokens the big model verifies, so
one big-model forward covers several tokens. Measures greedy tok/s with and without
the draft on the same prompt.

    ~/venv/bin/python experiments/perf/spec_decode_bench.py --max-new-tokens 256
"""

from __future__ import annotations

import argparse
import os
import time
from pathlib import Path

import torch
from transformers import AutoModelForCausalLM, AutoTokenizer

BASE = os.environ.get("BASE_MODEL", str(Path.home() / "moe_base"))
DRAFT = os.environ.get("DRAFT_MODEL", "Qwen/Qwen2.5-Coder-0.5B-Instruct")
PROMPT = ("Write a complete Python module implementing run-length encoding "
          "(encode/decode, multi-digit counts, empty string) with docstrings and a "
          "unittest suite.")


def bench(model, tok, assistant, n: int, assistant_tok=None) -> dict:
    ids = tok(PROMPT, return_tensors="pt").to(model.device)
    kwargs = ({"assistant_model": assistant, "tokenizer": tok,
               "assistant_tokenizer": assistant_tok}
              if assistant is not None else {})
    t = time.time()
    with torch.no_grad():
        out = model.generate(**ids, max_new_tokens=n, do_sample=False,
                             pad_token_id=tok.pad_token_id, **kwargs)
    dt = time.time() - t
    gen = int(out.shape[1] - ids["input_ids"].shape[1])
    return {"seconds": round(dt, 2), "tokens": gen, "tok_s": round(gen / max(dt, 0.001), 1)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-new-tokens", type=int, default=256)
    ap.add_argument("--out", default=str(Path(__file__).resolve().parents[2] / "data" / "eval" / "newhw" / "spec_decode.json"))
    args = ap.parse_args()

    print(f"[spec] base={BASE}", flush=True)
    tok = AutoTokenizer.from_pretrained(BASE, trust_remote_code=True)
    if tok.pad_token_id is None:
        tok.pad_token = tok.eos_token
    model = AutoModelForCausalLM.from_pretrained(
        BASE, torch_dtype=torch.bfloat16, device_map="auto", trust_remote_code=True)
    model.eval()

    base = bench(model, tok, None, args.max_new_tokens)
    print("base:", base, flush=True)

    print(f"[spec] draft={DRAFT}", flush=True)
    draft = AutoModelForCausalLM.from_pretrained(
        DRAFT, torch_dtype=torch.bfloat16, device_map="auto", trust_remote_code=True)
    draft.eval()
    draft_tok = AutoTokenizer.from_pretrained(DRAFT, trust_remote_code=True)
    spec = bench(model, tok, draft, args.max_new_tokens, assistant_tok=draft_tok)
    print("spec:", spec, flush=True)

    res = {"base": base, "spec": spec,
           "speedup": round(spec["tok_s"] / max(base["tok_s"], 0.001), 3),
           "draft": DRAFT, "max_new_tokens": args.max_new_tokens}
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(__import__("json").dumps(res, indent=2), encoding="utf-8")
    print("speedup:", res["speedup"], flush=True)


if __name__ == "__main__":
    main()
