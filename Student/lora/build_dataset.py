"""Self-distillation dataset builder for Fragments specialists (CONCEPT_LONG §6).

The negative LoRA A/B (`data/eval/lora_ab.json`) used only 7 examples and
padding-in-label loss. This builder attacks the data side: it grows the
instruction set by *paraphrasing* verified specs and keeping ONLY (paraphrase ->
code) pairs whose code passes the fixed external test suite. No reward hacking:
the model never grades itself; the suite is the judge.

Output: JSONL of {"messages": [user, assistant], "task": name} rows, plus a
manifest counting attempts vs verified per task (honest yield accounting).

Run (on the GPU server, venv):
  ~/venv/bin/python lora/build_dataset.py --per-task 4 --out data/lora
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from llm_reasoner import LLMClient, _env, make_llm_reasoner  # noqa: E402
from orchestrator import Orchestrator  # noqa: E402

# The 9 verified building blocks (name -> spec). Dev = semver/fib held out.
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

PARAPHRASE = (
    "Rewrite the following software task specification in different words. "
    "Preserve ALL required behavior exactly (same function/class names, same "
    "edge cases). Reply with ONLY the rewritten specification text.\n\nSPEC:\n"
)


def _reset(data_dir: Path, target: Path) -> None:
    for name in ("qmem.jsonl", "negativ.jsonl", "clusters.json"):
        p = data_dir / name
        if p.exists():
            p.unlink()
    if target.exists():
        target.unlink()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--per-task", type=int, default=4)
    ap.add_argument("--out", default=str(ROOT / "data" / "lora"))
    ap.add_argument("--seed-temp", type=float, default=0.8)
    ap.add_argument("--escalate", default="",
                    help="teacher model for red tasks (Ollama tag); raises verified yield")
    args = ap.parse_args()

    base_url = _env("TURNS_BASE_URL", "http://127.0.0.1:11434/v1")
    model = _env("TURNS_MODEL", "qwen2.5-coder-local:latest")
    client = LLMClient(base_url=base_url, model=model, timeout=240.0)

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    data_dir = out_dir / "_build_data"
    data_dir.mkdir(parents=True, exist_ok=True)

    train_rows: list[dict] = []
    dev_rows: list[dict] = []
    manifest: dict[str, dict] = {}
    t0 = time.time()

    for name, spec in SPECS:
        tdir = ROOT / "tasks" / name
        target = tdir / f"{name}.py"
        test = f"test_{name}.py"
        (tdir / test).read_text(encoding="utf-8")  # fail fast if missing
        manifest[name] = {"attempts": 0, "verified": 0, "dev": name in DEV}
        print(f"[build] {name}: target={target.name} test={test}", flush=True)
        for i in range(args.per_task):
            manifest[name]["attempts"] += 1
            paraphrase = client.chat(
                [{"role": "user", "content": PARAPHRASE + spec}],
                temperature=args.seed_temp, max_tokens=256,
            ).strip().splitlines()
            paraphrase = next((ln.strip() for ln in paraphrase if ln.strip()), spec)
            _reset(data_dir, target)
            reasoner = make_llm_reasoner(str(target), test)
            esc = (
                make_llm_reasoner(str(target), test, model_override=args.escalate,
                                  temperature_override=0.3)
                if args.escalate else None
            )
            orch = Orchestrator(
                data_dir=data_dir,
                workspace=tdir,
                max_corrections=3,
                max_reframes=0,
                use_embeddings=False,
                reasoner=reasoner,
                escalate_reasoner=esc,
                esc_max_corrections=2,
                target_file=target,
                canonicalizer=None,
                test_content="",
                decay=False,
            )
            res = orch.solve(paraphrase)
            ok = res.status == "confirmed" and target.exists()
            if ok:
                code = target.read_text(encoding="utf-8")
                if "NotImplementedError" not in code and code.strip():
                    row = {"messages": [
                        {"role": "user", "content": paraphrase},
                        {"role": "assistant", "content": code},
                    ], "task": name}
                    (dev_rows if name in DEV else train_rows).append(row)
                    manifest[name]["verified"] += 1
            print(f"[build] {name} #{i+1}: {'VERIFIED' if ok else res.status} "
                  f"({res.latency_s}s)", flush=True)

    def dump(rows: list[dict], fname: str) -> None:
        (out_dir / fname).write_text(
            "".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")

    dump(train_rows, "train.jsonl")
    dump(dev_rows, "dev.jsonl")
    summary = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "per_task": args.per_task,
        "train_rows": len(train_rows),
        "dev_rows": len(dev_rows),
        "total_attempts": sum(m["attempts"] for m in manifest.values()),
        "total_verified": sum(m["verified"] for m in manifest.values()),
        "manifest": manifest,
        "wall_s": round(time.time() - t0, 1),
    }
    (out_dir / "build_manifest.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print("[build] summary:", json.dumps(summary, indent=2), flush=True)


if __name__ == "__main__":
    main()
