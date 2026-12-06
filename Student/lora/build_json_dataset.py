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
from pathlib import Path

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


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default=str(Path.home() / "lora_data"))
    ap.add_argument("--out", default=str(Path.home() / "lora_json"))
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
        (out / f"{split}.jsonl").write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
        print(f"[json-build] {split}: {len(rows)} rows")
        n += len(rows)
    print(f"[json-build] total {n} -> {out}")


if __name__ == "__main__":
    main()
