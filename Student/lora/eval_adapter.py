"""In-process A/B evaluation for a LoRA specialist (no llama.cpp / GGUF needed).

The previous specialist A/B (`data/eval/lora_ab.json`) required converting the
adapter to GGUF and serving it with `llama-server --lora` (Ollama >= 0.40 dropped
ADAPTER). That pipeline is fragile. This evaluator loads the base model and the
adapter directly with transformers+peft on the GPU, generates code for each held
spec, writes it to the task module, and runs the FIXED external unittest suite
(the verifier is the judge, unchanged).

It reports pass counts for BASE and BASE+ADAPTER on the same specs so the delta
is attributable. Deterministic greedy decoding by default.

Run (on the GPU server, venv):
  ~/venv/bin/python lora/eval_adapter.py --adapter data/adapters/coder-r8 \
      --tasks semver fib rle json_path --max-new-tokens 512
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lora"))
from train_specialist import DEV, SPECS  # noqa: E402

SPEC_MAP = dict(SPECS)


def run_suite(name: str) -> tuple[bool, int, int]:
    tdir = ROOT / "tasks" / name
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    p = subprocess.run(
        [sys.executable, "-m", "unittest", f"test_{name}.py", "-v"],
        cwd=tdir, capture_output=True, text=True, env=env,
    )
    out = p.stdout + p.stderr
    passed = out.count("... ok")
    failed = out.count("... FAIL") + out.count("... ERROR")
    total = passed + failed
    return p.returncode == 0, passed, total


# One shared output contract for BOTH variants, so the A/B measures capability,
# not formatting discipline (the earlier run's base 0/0 were prose-wrapped).
SYSTEM_CODE = (
    "You are a coding assistant. Reply with ONLY the complete Python source code "
    "for the requested module, with no explanations, no prose and no markdown "
    "fences. Define exactly the function(s)/class(es) the task names."
)


def generate(model, tokenizer, spec: str, max_new_tokens: int, greedy: bool,
             use_system: bool = True) -> str:
    import torch

    messages = ([{"role": "system", "content": SYSTEM_CODE}] if use_system else []) + \
               [{"role": "user", "content": spec}]
    text = tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
    ids = tokenizer(text, return_tensors="pt").to(model.device)
    with torch.no_grad():
        out = model.generate(
            **ids, max_new_tokens=max_new_tokens,
            do_sample=not greedy,
            temperature=0.2 if not greedy else 1.0,
            top_p=0.9 if not greedy else 1.0,
            pad_token_id=tokenizer.pad_token_id,
        )
    gen = out[0][ids["input_ids"].shape[1]:]
    raw = tokenizer.decode(gen, skip_special_tokens=True)
    return extract_code(raw).rstrip() + "\n"


def extract_code(raw: str) -> str:
    """Prefer a fenced code block, else the raw text.

    Base instruct models wrap code in prose; extracting the block makes the A/B
    measure capability, not formatting discipline.
    """
    fences = re.findall(r"```(?:python|py)?\s*\n?(.*?)```", raw, re.S)
    if fences:
        return max(fences, key=len)
    return raw


def load(model_path: str, adapter: str | None):
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer
    from peft import PeftModel

    tokenizer = AutoTokenizer.from_pretrained(model_path, trust_remote_code=True)
    if tokenizer.pad_token_id is None:
        tokenizer.pad_token = tokenizer.eos_token
    model = AutoModelForCausalLM.from_pretrained(
        model_path, torch_dtype=torch.bfloat16, device_map="auto",
        trust_remote_code=True)
    if adapter:
        model = PeftModel.from_pretrained(model, adapter)
        model = model.merge_and_unload()
    model.eval()
    return model, tokenizer


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default=str(Path.home() / "moe_base"))
    ap.add_argument("--adapter", required=True)
    ap.add_argument("--tasks", nargs="*", default=None)
    ap.add_argument("--max-new-tokens", type=int, default=512)
    ap.add_argument("--greedy", action="store_true")
    ap.add_argument("--no-system", action="store_true",
                    help="omit the shared code-only system contract")
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    tasks = args.tasks or [n for n, _ in SPECS]
    results = {"base": {}, "adapter": {}, "meta": {
        "base": args.base, "adapter": args.adapter, "greedy": args.greedy,
        "shared_system_contract": not args.no_system,
        "tasks": tasks, "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }}

    for variant, adapter in (("base", None), ("adapter", args.adapter)):
        print(f"\n########## variant={variant} adapter={adapter} ##########", flush=True)
        model, tokenizer = load(args.base, adapter)
        for name in tasks:
            tdir = ROOT / "tasks" / name
            target = tdir / f"{name}.py"
            if target.exists():
                target.unlink()
            t0 = time.time()
            code = generate(model, tokenizer, SPEC_MAP[name], args.max_new_tokens,
                            args.greedy, use_system=not args.no_system)
            target.write_text(code, encoding="utf-8")
            ok, passed, total = run_suite(name)
            results[variant][name] = {
                "ok": ok, "passed": passed, "total": total,
                "latency_s": round(time.time() - t0, 2),
                "code_chars": len(code),
            }
            print(f"[{variant}] {name}: {'GREEN' if ok else 'RED'} "
                  f"({passed}/{total}) {results[variant][name]['latency_s']}s", flush=True)
        del model
        try:
            import torch
            torch.cuda.empty_cache()
        except Exception:  # noqa: BLE001
            pass

    def rate(v: str) -> float:
        d = results[v]
        return round(sum(1 for r in d.values() if r["ok"]) / max(len(d), 1), 3)

    results["base_pass_rate"] = rate("base")
    results["adapter_pass_rate"] = rate("adapter")
    results["delta"] = round(results["adapter_pass_rate"] - results["base_pass_rate"], 3)
    out = args.out or str(ROOT / "data" / "eval" / "lora_ab_inproc.json")
    Path(out).write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(f"\n=== A/B: base={results['base_pass_rate']} "
          f"adapter={results['adapter_pass_rate']} delta={results['delta']} -> {out}",
          flush=True)


if __name__ == "__main__":
    main()
