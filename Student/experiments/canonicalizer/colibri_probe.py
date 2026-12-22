"""Deterministic canonicalization via colibri `POST /v1/systemone`.

Open thread #6 (canonicalizer nondeterminism): the temp-0 LLM canonicalizer
drifts under GPU concurrency. colibri's decision channel answers a `choice`
question over a fixed label set with a softmax and a confidence — no text is
generated, so it is cheap and, given the same state, stable.

This probe asks colibri which building block each unit-test file defines and
prints the choice + confidence, so we can compare it to the LLM canonicalizer.

Run (with colibri serving on :8000):
    python3 experiments/canonicalizer/colibri_probe.py
"""

from __future__ import annotations

import json
import os
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASE = os.environ.get("COLI_BASE_URL", "http://127.0.0.1:8000")

# The canonical vocabulary = BUILDING BLOCKS, not surface features. A disguised
# reuse (ipcmp is semver in disguise; xget is json_path in disguise) must land on
# the SAME label as its base, so descriptions talk about the block's semantics.
LABELS = {
    "string-formatting": "build a small formatted string from inputs, e.g. a greeting",
    "run-length-compression": "encode/decode runs of repeated characters with digit run counts",
    "cache-eviction": "fixed-capacity key-value cache with a recency-based eviction policy (LRU or MRU)",
    "version-compare": "compare dotted numeric/version strings segment by segment (version numbers or IP-like dots)",
    "json-path-lookup": "resolve a dotted path into nested dict/list data (JSON or dict lookups)",
    "palindrome-check": "test whether a string reads the same forwards and backwards",
    "temperature-conversion": "convert between Celsius and Fahrenheit",
    "anagram-check": "test whether two strings are anagrams",
    "fibonacci": "compute Fibonacci numbers",
    "sorting": "sort a collection",
    "arithmetic": "basic numeric arithmetic",
    "other": "none of the above",
}

# (task, dir, test file, expected BUILDING-BLOCK canonical)
CASES = [
    ("hello", "hello", "test_hello.py", "string-formatting"),
    ("rle", "rle", "test_rle.py", "run-length-compression"),
    ("lru", "lru", "test_lru.py", "cache-eviction"),
    ("semver", "semver", "test_semver.py", "version-compare"),
    ("json_path", "json_path", "test_json_path.py", "json-path-lookup"),
    ("echo", "echo", "test_echo.py", "string-formatting"),
    ("ziprun", "ziprun", "test_ziprun.py", "run-length-compression"),
    ("ipcmp", "ipcmp", "test_ipcmp.py", "version-compare"),
    ("xget", "xget", "test_xget.py", "json-path-lookup"),
    ("mru", "mru", "test_mru.py", "cache-eviction"),
    ("palin", "palin", "test_palin.py", "palindrome-check"),
    ("tempconv", "tempconv", "test_tempconv.py", "temperature-conversion"),
    ("anagram", "anagram", "test_anagram.py", "anagram-check"),
    ("fib", "fib", "test_fib.py", "fibonacci"),
]


def ask(test_text: str, question: dict) -> dict:
    payload = {"state": test_text[:6000], "questions": question}
    req = urllib.request.Request(
        BASE + "/v1/systemone",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=300) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main() -> None:
    q = {"block": {
        "type": "choice",
        "instructions": ("Which single reusable coding building block does this "
                         "unit-test file define? Judge by behavior, not by the "
                         "words in the test (a disguised reuse must land on its "
                         "base block's name)."),
        "criteria": LABELS,
    }}
    n_correct = 0
    for name, d, test, expected in CASES:
        text = (ROOT / "tasks" / d / test).read_text(encoding="utf-8")
        try:
            ans = ask(text, q)["answers"]["block"]
        except Exception as exc:  # noqa: BLE001
            print(f"{name:10s} ERROR {exc}", flush=True)
            continue
        choice = ans.get("choice")
        conf = ans.get("confidence")
        probs = ans.get("probabilities", {})
        top = sorted(probs.items(), key=lambda kv: kv[1], reverse=True)[:2]
        ok = "OK " if choice == expected else "MISS"
        n_correct += choice == expected
        print(f"{name:10s} {ok} choice={choice:24s} conf={conf:.3f} "
              f"top2={[(k, round(v, 3)) for k, v in top]} expected={expected}", flush=True)
    print(f"\naccuracy: {n_correct}/{len(CASES)}", flush=True)


if __name__ == "__main__":
    sys.exit(main())
