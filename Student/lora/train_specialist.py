"""QLoRA specialist trainer for Fragments (CONCEPT_LONG §6).

Self-distillation pipeline: the verified traces inside the question memory
become instruction data; a low-rank adapter is trained on a SHARED base so the
router can later select per-theme experts. Only confirmed/test-verified code is
used (no reward hacking); dev tasks are held out of training and evaluated with
their external unittest suites afterwards.

Usage (on the 4090 server):
    python3 lora/train_specialist.py --out data/adapters/coder-r8 --steps 120
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# The 9 verified tasks (English specs) used to build the dataset; `dev` tasks
# are held out from training and scored by their own test suites afterwards.
SPECS = [
    ("hello", "Implement greet(name: str) -> str returning 'Hello, <name>!' ('Hello, !' for empty string)."),
    ("rle", "Implement encode(s) and decode(s) for run-length encoding (e.g. 'aaabbc' <-> '3a2b1c', multi-digit counts like '12a3b', empty string)."),
    ("lru", "Implement LRUCache(capacity) with get(key) -> int (-1 if missing) and put(key, value), refreshing recency on both."),
    ("semver", "Implement compare_versions(v1, v2) -> int: numeric compare (1.10.0 > 1.2.0), missing patch (1.2 == 1.2.0), pre-release (1.0.0-alpha < 1.0.0)."),
    ("json_path", "Implement get_path(data, path, default=None): dotted dict keys + integer list indices; default on missing/out-of-bounds; data on empty path."),
    ("palin", "Implement is_palindrome(s) -> bool ignoring case and non-alphanumeric characters; empty string is a palindrome."),
    ("tempconv", "Implement c_to_f(c) and f_to_c(f) for temperature conversion with correct floats (0C=32F, 100C=212F)."),
    ("anagram", "Implement is_anagram(a, b) -> bool ignoring case and spaces (e.g. 'listen'/'silent' true, 'aab'/'abb' false)."),
    ("fib", "Implement fib(n) -> int, the 0-indexed nth Fibonacci number (fib(0)=0, fib(1)=1), iterative, must handle n=50; raise ValueError for negative n."),
]
DEV = {"semver", "fib"}


def read_verified(name: str) -> str:
    """Read the last verified solution from the task directory."""
    p = ROOT / "tasks" / name / f"{name}.py"
    return p.read_text(encoding="utf-8") if p.exists() else ""


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default=str(Path.home() / "moe_base"))
    ap.add_argument("--out", default=str(ROOT / "data" / "adapters" / "coder-r8"))
    ap.add_argument("--dataset", default="",
                    help="dir with train.jsonl/dev.jsonl from lora/build_dataset.py")
    ap.add_argument("--no-quantize", action="store_true",
                    help="load the base in bf16 instead of 4-bit. Needed for MoE bases: bnb"
                         " 4-bit does NOT quantize the routed experts, so the model stays ~60 GB"
                         " and prepare_model_for_kbit_training's fp32 upcast OOMs (T7 finding)")
    ap.add_argument("--targets", default="",
                    help="comma list of LoRA target modules; default: attention-only on a"
                         " MoE base, full MLP set on a dense base (CONCEPT_LONG §6.3)")
    ap.add_argument("--steps", type=int, default=120)
    ap.add_argument("--lr", type=float, default=2e-4)
    ap.add_argument("--rank", type=int, default=8)
    ap.add_argument("--max_len", type=int, default=1024)
    args = ap.parse_args()

    # ------------------------------------------------------------- dataset
    ds_dir = Path(args.dataset) if args.dataset else (ROOT / "data" / "lora")
    if args.dataset:
        # Pre-built, test-verified self-distillation dataset (lora/build_dataset.py).
        def _read(fp: Path) -> list[dict]:
            if not fp.exists():
                return []
            return [json.loads(l) for l in fp.read_text(encoding="utf-8").splitlines() if l.strip()]
        train = _read(ds_dir / "train.jsonl")
        dev = _read(ds_dir / "dev.jsonl")
    else:
        train, dev = [], []
        for name, spec in SPECS:
            code = read_verified(name)
            if not code or "raise NotImplementedError" in code:
                print(f"[data] skip {name}: no verified solution")
                continue
            rec = {
                "messages": [
                    {"role": "user", "content": spec},
                    {"role": "assistant", "content": code},
                ],
                "task": name,
            }
            (dev if name in DEV else train).append(rec)
        (ROOT / "data" / "lora").mkdir(parents=True, exist_ok=True)
        (ROOT / "data" / "lora" / "train.jsonl").write_text(
            "".join(json.dumps(r) + "\n" for r in train), encoding="utf-8")
        (ROOT / "data" / "lora" / "dev.jsonl").write_text(
            "".join(json.dumps(r) + "\n" for r in dev), encoding="utf-8")

    print(f"[data] train={len(train)} dev={len(dev)} (source={ds_dir})")
    if not train:
        print("[data] nothing to train on"); return

    # ------------------------------------------------------------- model
    import torch
    from transformers import (AutoModelForCausalLM, AutoTokenizer,
                             BitsAndBytesConfig, Trainer, TrainingArguments)
    from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training
    from datasets import Dataset

    if args.no_quantize:
        # bf16 base, no bnb. For MoE bases bnb leaves the routed experts in bf16
        # (~60 GB) and the fp32 upcast of prepare_model_for_kbit_training OOMs.
        model = AutoModelForCausalLM.from_pretrained(
            args.base, device_map="auto", torch_dtype=torch.bfloat16,
            attn_implementation="sdpa")
        try:
            model.gradient_checkpointing_enable()
            model.enable_input_require_grads()
        except Exception:  # noqa: BLE001
            pass
    else:
        bnb = BitsAndBytesConfig(
            load_in_4bit=True, bnb_4bit_use_double_quant=True,
            bnb_4bit_quant_type="nf4", bnb_4bit_compute_dtype=torch.bfloat16)
        model = AutoModelForCausalLM.from_pretrained(
            args.base, quantization_config=bnb, device_map="auto",
            torch_dtype=torch.bfloat16, attn_implementation="sdpa")
        model = prepare_model_for_kbit_training(model, use_gradient_checkpointing=True)
    tokenizer = AutoTokenizer.from_pretrained(args.base, trust_remote_code=True)
    if tokenizer.pad_token_id is None:
        tokenizer.pad_token = tokenizer.eos_token

    # CONCEPT_LONG §6.3: on a MoE base, adapt attention/shared layers, NOT the
    # routed experts (they are already specialised). Detect a MoE config and
    # restrict targets accordingly; a dense base keeps the full MLP target set.
    _cfg = getattr(model, "config", None)
    _is_moe = any(getattr(_cfg, a, None) for a in
                  ("num_experts", "num_local_experts", "n_routed_experts", "moe_intermediate_size")) \
        if _cfg is not None else False
    if args.targets:
        targets = [t.strip() for t in args.targets.split(",") if t.strip()]
    elif _is_moe:
        targets = ["q_proj", "k_proj", "v_proj", "o_proj"]
        print(f"[lora] MoE base detected -> attention-only targets (\u00a76.3): {targets}")
    else:
        targets = ["q_proj", "k_proj", "v_proj", "o_proj",
                   "gate_proj", "up_proj", "down_proj"]

    lora = LoraConfig(
        r=args.rank, lora_alpha=args.rank * 2, lora_dropout=0.05,
        target_modules=targets,
        task_type="CAUSAL_LM", bias="none")
    model = get_peft_model(model, lora)
    model.print_trainable_parameters()

    def tok(rows):
        txt = tokenizer.apply_chat_template(
            rows["messages"], tokenize=False, add_generation_prompt=False)
        enc = tokenizer(txt, truncation=True, max_length=args.max_len,
                        padding="max_length")
        # Mask padding tokens in the labels (SELF.md: the previous negative A/B
        # trained on padding-in-label loss and degraded the theme).
        labels = list(enc["input_ids"])
        if tokenizer.pad_token_id is not None:
            labels = [(-100 if t == tokenizer.pad_token_id else t) for t in labels]
        enc["labels"] = labels
        return enc

    ds = Dataset.from_list(train).map(tok, batched=True,
                                      remove_columns=["messages", "task"])

    training = TrainingArguments(
        output_dir=str(args.out),
        per_device_train_batch_size=2, gradient_accumulation_steps=4,
        max_steps=args.steps, learning_rate=args.lr,
        lr_scheduler_type="constant", optim="paged_adamw_8bit",
        bf16=True, logging_steps=10, save_strategy="steps",
        save_steps=max(10, args.steps), report_to=[], seed=42,
        dataloader_pin_memory=False, ddp_find_unused_parameters=False,
        gradient_checkpointing=True)

    Trainer(model=model, args=training, train_dataset=ds,
            processing_class=tokenizer).train()

    model.save_pretrained(str(args.out))
    tokenizer.save_pretrained(str(args.out))
    print("[train] adapter saved:", args.out)


if __name__ == "__main__":
    main()
