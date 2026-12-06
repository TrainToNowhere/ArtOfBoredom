"""Convert the verified spec->code dataset into the reasoner's JSON contract.

The served raw-code adapter only partially followed the reasoner's JSON schema
(9 parse fallbacks). This builder rewrites each verified pair so the assistant
target is the JSON the loop expects
(question/canonical/hypothesis/answer/approach/tests/code), keeping the SAME
verified code as the `code` field. Only test-verified code is used.

Run (on the server, venv or system python):
  python3 lora/build_json_dataset.py --src ~/lora_data --out ~/lora_json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from train_specialist import SPECS as _SPECS  # noqa: E402

SPEC_TEXT = dict(_SPECS)

CANON = {
    "hello": "string-formatting",
    "rle": "run-length-compression",
    "lru": "cache-eviction",
    "semver": "version-compare",
    "json_path": "json-path-lookup",
    "palin": "palindrome-check",
    "tempconv": "temperature-conversion",
    "anagram": "anagram-check",
    "fib": "fibonacci",
}


def to_contract(row: dict) -> dict:
    user = row["messages"][0]["content"]
    code = row["messages"][1]["content"]
    task = row["task"]
    target = {
        "question": f"How do I implement this task: {user[:120]}?",
        "canonical": CANON.get(task, task),
        "hypothesis": f"A direct implementation of the {CANON.get(task, task)} block, verified by its external test suite.",
        "answer": "The implementation below; verified against the task's unittest suite.",
        "approach": [
            "Read the task and its test suite to fix the exact spec.",
            "Write the implementation.",
            "Verify with the external suite; fix until green.",
        ],
        "tests": [f"python3 -m unittest test_{task}.py -v"],
        "code": code,
    }
    return {"messages": [
        {"role": "user", "content": user},
        {"role": "assistant", "content": json.dumps(target, ensure_ascii=False)},
    ], "task": task}


def extra_row(task: str, code_path: str) -> dict | None:
    p = Path(code_path)
    if not p.exists():
        print(f"[json-build] extra {task}: missing {p}"); return None
    code = p.read_text(encoding="utf-8")
    if "raise NotImplementedError" in code or not code.strip():
        print(f"[json-build] extra {task}: still a stub ({p})"); return None
    spec = SPEC_TEXT.get(task, task)
    row = to_contract({"messages": [{"role": "user", "content": spec},
                                    {"role": "assistant", "content": code}], "task": task})
    print(f"[json-build] extra {task}: +1 verified from {p}")
    return row


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default=str(Path.home() / "lora_data"))
    ap.add_argument("--out", default=str(Path.home() / "lora_json"))
    ap.add_argument("--extra", action="append", default=[],
                    help="name=path of an additionally verified module to add to train")
    args = ap.parse_args()
    src = Path(args.src)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    n = 0
    for split in ("train", "dev"):
        rows = []
        fp = src / f"{split}.jsonl"
        if fp.exists():
            for line in fp.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    rows.append(to_contract(json.loads(line)))
        # verified extras go to TRAIN (self-distillation enrichment)
        if split == "train":
            for spec in args.extra:
                name, _, path = spec.partition("=")
                row = extra_row(name, path)
                if row is not None:
                    rows.append(row)
        (out / f"{split}.jsonl").write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
        print(f"[json-build] {split}: {len(rows)} rows")
        n += len(rows)
    print(f"[json-build] total {n} -> {out}")


if __name__ == "__main__":
    main()
