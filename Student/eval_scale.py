"""Scale experiment: memory growth from 5 to 10 building blocks.

Cold: solve all 10 base tasks with empty memory (pass/latency reference).
Warm: solve them again against the accumulated memory, count spec-key hits and
latency; growth checks: retrieval precision@1 over the whole labeled set and
router theme count (anisotropy starts to matter as memory grows, §4.5).
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "src"))

from llm_reasoner import make_llm_canonicalizer, make_llm_reasoner
from orchestrator import Orchestrator

# the original 5 base tasks + 5 NEW building blocks
SCALE_TASKS = [
    {"name": "hello", "dir": "tasks/hello", "target": "hello.py", "test": "test_hello.py",
     "task": "Implement greet(name: str) -> str returning 'Hello, <name>!' ('Hello, !' for empty string).",
     "stub": 'def greet(name: str) -> str:\n    raise NotImplementedError\n'},
    {"name": "rle", "dir": "tasks/rle", "target": "rle.py", "test": "test_rle.py",
     "task": "Implement encode(s) and decode(s) for run-length encoding (e.g. 'aaabbc' <-> '3a2b1c', multi-digit counts like '12a3b', empty string).",
     "stub": 'def encode(s: str) -> str:\n    raise NotImplementedError\n\ndef decode(s: str) -> str:\n    raise NotImplementedError\n'},
    {"name": "lru", "dir": "tasks/lru", "target": "lru.py", "test": "test_lru.py",
     "task": "Implement LRUCache(capacity) with get(key) -> int (-1 if missing) and put(key, value), refreshing recency on both.",
     "stub": 'class LRUCache:\n    def __init__(self, capacity: int): raise NotImplementedError\n    def get(self, key: int) -> int: raise NotImplementedError\n    def put(self, key: int, value: int) -> None: raise NotImplementedError\n'},
    {"name": "semver", "dir": "tasks/semver", "target": "semver.py", "test": "test_semver.py",
     "task": "Implement compare_versions(v1, v2) -> int: numeric compare (1.10.0 > 1.2.0), missing patch (1.2 == 1.2.0), pre-release (1.0.0-alpha < 1.0.0).",
     "stub": 'def compare_versions(v1: str, v2: str) -> int:\n    raise NotImplementedError\n'},
    {"name": "json_path", "dir": "tasks/json_path", "target": "json_path.py", "test": "test_json_path.py",
     "task": "Implement get_path(data, path, default=None): dotted dict keys + integer list indices; default on missing/out-of-bounds; data on empty path.",
     "stub": 'from typing import Any\ndef get_path(data: Any, path: str, default: Any = None) -> Any:\n    raise NotImplementedError\n'},
    # ---- new building blocks ----
    {"name": "palin", "dir": "tasks/palin", "target": "palin.py", "test": "test_palin.py",
     "task": "Implement is_palindrome(s) -> bool ignoring case and non-alphanumeric characters; empty string is a palindrome.",
     "stub": 'def is_palindrome(s: str) -> bool:\n    raise NotImplementedError\n'},
    {"name": "tempconv", "dir": "tasks/tempconv", "target": "tempconv.py", "test": "test_tempconv.py",
     "task": "Implement c_to_f(c) and f_to_c(f) for temperature conversion with correct floats (0C=32F, 100C=212F).",
     "stub": 'def c_to_f(c: float) -> float:\n    raise NotImplementedError\n\ndef f_to_c(f: float) -> float:\n    raise NotImplementedError\n'},
    {"name": "anagram", "dir": "tasks/anagram", "target": "anagram.py", "test": "test_anagram.py",
     "task": "Implement is_anagram(a, b) -> bool ignoring case and spaces (e.g. 'listen'/'silent' true, 'aab'/'abb' false).",
     "stub": 'def is_anagram(a: str, b: str) -> bool:\n    raise NotImplementedError\n'},
    {"name": "fib", "dir": "tasks/fib", "target": "fib.py", "test": "test_fib.py",
     "task": "Implement fib(n) -> int, the 0-indexed nth Fibonacci number (fib(0)=0, fib(1)=1), iterative, must handle n=50; raise ValueError for negative n.",
     "stub": 'def fib(n: int) -> int:\n    raise NotImplementedError\n'},
]


def run_scale(tag: str, mode: str = "cold", use_router: bool = False) -> dict:
    root = Path(__file__).parent
    data_dir = root / "data"
    if mode == "cold":
        for p in (data_dir / "qmem.jsonl", data_dir / "negativ.jsonl", data_dir / "clusters.json"):
            if p.exists():
                p.unlink()

    results = []
    t0 = time.time()
    for item in SCALE_TASKS:
        tdir = root / item["dir"]
        target = tdir / item["target"]
        target.write_text(item["stub"], encoding="utf-8")
        reasoner = make_llm_reasoner(str(target), item["test"])
        orch = Orchestrator(
            data_dir=data_dir,
            workspace=tdir,
            max_corrections=3,
            max_reframes=1,
            verify_memory_hits=True,
            use_embeddings=True,
            reasoner=reasoner,
            target_file=target,
            canonicalizer=make_llm_canonicalizer(),
            test_content=(tdir / item["test"]).read_text(encoding="utf-8"),
            use_router=use_router,
        )
        res = orch.solve(item["task"])
        results.append({
            "name": item["name"], "status": res.status, "n_attempts": res.n_attempts,
            "reframed": res.reframed, "from_memory": res.from_memory, "memory_mode": res.memory_mode,
            "latency_s": res.latency_s,
            "passed": res.verify_result.passed if res.verify_result else 0,
            "total": res.verify_result.total if res.verify_result else 0,
        })
        if orch.retriever.router is not None:
            print(f"[scale] themes now = {orch.retriever.router.stats()['n_themes']}", flush=True)

    n = len(results)
    confirmed = sum(1 for r in results if r["status"] == "confirmed")
    summary = {
        "tag": tag, "mode": mode, "use_router": use_router,
        "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "n_tasks": n,
        "pass_rate": round(confirmed / n, 3),
        "pass_at_1": round(sum(1 for r in results if r["status"] == "confirmed" and r["n_attempts"] <= 1) / n, 3),
        "memory_hit_rate": round(sum(1 for r in results if r["from_memory"]) / n, 3),
        # replay/cache only: a stored artifact was reused (transfer = regeneration)
        "artifact_reuse_rate": round(sum(1 for r in results if r["memory_mode"] in ("cache", "replay")) / n, 3),
        "reframe_rate": round(sum(1 for r in results if r["reframed"]) / n, 3),
        "avg_latency_s": round(sum(r["latency_s"] for r in results) / n, 3),
        "total_time_s": round(time.time() - t0, 2),
        "tasks": results,
    }
    out = data_dir / "eval" / f"{tag}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"[scale {tag}] pass={summary['pass_rate']} pass@1={summary['pass_at_1']} "
          f"mem_hit={summary['memory_hit_rate']} avg={summary['avg_latency_s']}s "
          f"total={summary['total_time_s']}s", flush=True)
    return summary


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "cold"
    router = "--router" in sys.argv
    tag = f"scale_{mode}" + ("_router" if router else "")
    run_scale(tag, mode=mode, use_router=router)
