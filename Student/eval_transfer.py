"""Thesis 0 experiment (CONCEPT_LONG §2): repetition at building-block level.

Train memory on the 5 base tasks, then measure transfer on 5 NEW tasks that
reuse the same building blocks in disguise:

  hello   -> echo    (dialect variant: 'Hi, X!' instead of 'Hello, X!')
  rle     -> ziprun  (digit-prefix run compression)
  semver  -> ipcmp   (numeric dotted compare, no prerelease)
  json_path -> xget  (dotted path, dicts only)
  lru     -> mru     (SEMANTIC INVERSION: evict most-recent-used)

Run  1: --reset                    -> cold baseline (empty memory)
Run  2: (warm, memory from run 1)  -> transfer; measure pass/latency/hit-rate

Both runs use the 7B reasoner only (fast, isolates the memory effect).
Memory from the base-corpus run lives in data/qmem.jsonl.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "src"))

from llm_reasoner import make_llm_canonicalizer, make_llm_reasoner
from orchestrator import Orchestrator

TRANSFER_TASKS = [
    {
        "name": "echo", "dir": "tasks/echo", "target": "echo.py", "test": "test_echo.py",
        "task": "Implement salute(name: str) -> str returning 'Hi, <name>!' ('Hi, !' for empty string).",
        "stub": 'def salute(name: str) -> str:\n    raise NotImplementedError\n',
        "base": "hello",
    },
    {
        "name": "ziprun", "dir": "tasks/ziprun", "target": "ziprun.py", "test": "test_ziprun.py",
        "task": "Implement compress(s) and decompress(s): digit-prefix run compression (e.g. 'aaaaabbb' <-> '5a3b'), roundtrip-safe, multi-digit counts.",
        "stub": 'def compress(s: str) -> str:\n    raise NotImplementedError\n\ndef decompress(s: str) -> str:\n    raise NotImplementedError\n',
        "base": "rle",
    },
    {
        "name": "ipcmp", "dir": "tasks/ipcmp", "target": "ipcmp.py", "test": "test_ipcmp.py",
        "task": "Implement cmp_ips(a: str, b: str) -> int comparing dotted numeric strings segment-wise (missing segments count as 0), return -1/0/1.",
        "stub": 'def cmp_ips(a: str, b: str) -> int:\n    raise NotImplementedError\n',
        "base": "semver",
    },
    {
        "name": "xget", "dir": "tasks/xget", "target": "xget.py", "test": "test_xget.py",
        "task": "Implement dget(data: dict, path: str, default=None) for dotted dict paths (no list indices); empty path returns the whole data; missing keys return default.",
        "stub": 'from typing import Any\ndef dget(data: dict, path: str, default: Any = None) -> Any:\n    raise NotImplementedError\n',
        "base": "json_path",
    },
    {
        "name": "mru", "dir": "tasks/mru", "target": "mru.py", "test": "test_mru.py",
        "task": "Implement MRUCache(capacity): get and put both count as accesses; on overflow evict the MOST-RECENTLY-USED key (inverse of an LRU cache).",
        "stub": 'class MRUCache:\n    def __init__(self, capacity: int): raise NotImplementedError\n    def get(self, key: int) -> int: raise NotImplementedError\n    def put(self, key: int, value: int) -> None: raise NotImplementedError\n',
        "base": "lru",
    },
]


def run_transfer(tag: str, reset_memory: bool = False, use_router: bool = False) -> dict:
    root = Path(__file__).parent
    data_dir = root / "data"
    if reset_memory:
        for p in (data_dir / "qmem.jsonl", data_dir / "negativ.jsonl"):
            if p.exists():
                p.unlink()

    results = []
    t0 = time.time()
    for item in TRANSFER_TASKS:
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
            "name": item["name"],
            "base": item["base"],
            "status": res.status,
            "n_attempts": res.n_attempts,
            "reframed": res.reframed,
            "from_memory": res.from_memory, "memory_mode": res.memory_mode,
            "latency_s": res.latency_s,
            "passed": res.verify_result.passed if res.verify_result else 0,
            "total": res.verify_result.total if res.verify_result else 0,
        })

    n = len(results)
    confirmed = sum(1 for r in results if r["status"] == "confirmed")
    summary = {
        "tag": tag,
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
    print(f"\n=== TRANSFER EVAL ({tag}) ===")
    print(json.dumps(summary, indent=2))
    return summary


if __name__ == "__main__":
    tag = sys.argv[1] if len(sys.argv) > 1 else "transfer_warm"
    reset = "--reset" in sys.argv
    router = "--router" in sys.argv
    run_transfer(tag=tag, reset_memory=reset, use_router=router)
