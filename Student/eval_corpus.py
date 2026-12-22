"""Evaluate the Fragments learning loop over a 5-task corpus (CONCEPT_LONG.md §11)."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "src"))

import os as _os

from llm_reasoner import (make_llm_canonicalizer, make_llm_reasoner,
                         make_llm_rephraser, make_theme_reasoner)


def _reasoner_for(target_file: str, test_file: str):
    """Per-theme specialist selection (§6.1) when TURNS_BLOCK_MODELS is set.

    TURNS_BLOCK_MODELS is JSON {canonical_block: served_model}; unlisted blocks use
    TURNS_MODEL. The served models are adapters on one base (lora/serve_adapter.py
    ADAPTERS). Otherwise the plain reasoner is used.
    """
    import json as _json
    spec = _os.environ.get("TURNS_BLOCK_MODELS", "")
    if spec:
        block_to_model = _json.loads(spec)
        return make_theme_reasoner(
            target_file, test_file, block_to_model,
            default_model=_os.environ.get("TURNS_MODEL", ""))
    return make_llm_reasoner(target_file, test_file)
from orchestrator import Orchestrator, save_result

TASKS = [
    {
        "name": "hello",
        "dir": "tasks/hello",
        "target": "hello.py",
        "test": "test_hello.py",
        "task": "Implement greet(name: str) -> str returning 'Hello, <name>!'",
        "stub": 'def greet(name: str) -> str:\n    raise NotImplementedError\n',
    },
    {
        "name": "rle",
        "dir": "tasks/rle",
        "target": "rle.py",
        "test": "test_rle.py",
        "task": "Implement encode(s: str) -> str and decode(s: str) -> str for run-length encoding (e.g. 'aaabbc' <-> '3a2b1c', including multi-digit counts like '12a3b' and empty string).",
        "stub": 'def encode(s: str) -> str:\n    raise NotImplementedError\n\ndef decode(s: str) -> str:\n    raise NotImplementedError\n',
    },
    {
        "name": "lru",
        "dir": "tasks/lru",
        "target": "lru.py",
        "test": "test_lru.py",
        "task": "Implement LRUCache(capacity: int) with get(key: int) -> int (returns -1 if missing) and put(key: int, value: int) -> None, refreshing recency on both get and put.",
        "stub": 'class LRUCache:\n    def __init__(self, capacity: int): raise NotImplementedError\n    def get(self, key: int) -> int: raise NotImplementedError\n    def put(self, key: int, value: int) -> None: raise NotImplementedError\n',
    },
    {
        "name": "semver",
        "dir": "tasks/semver",
        "target": "semver.py",
        "test": "test_semver.py",
        "task": "Implement compare_versions(v1: str, v2: str) -> int returning -1, 0, or 1. Handle numeric comparison (1.10.0 > 1.2.0), missing patch (1.2 == 1.2.0), and pre-release suffixes (1.0.0-alpha < 1.0.0, 1.0.0-alpha < 1.0.0-beta).",
        "stub": 'def compare_versions(v1: str, v2: str) -> int:\n    raise NotImplementedError\n',
    },
    {
        "name": "json_path",
        "dir": "tasks/json_path",
        "target": "json_path.py",
        "test": "test_json_path.py",
        "task": "Implement get_path(data, path: str, default=None) supporting dotted dict keys and integer list indices (e.g. 'users.0.name'), returning default on missing/out-of-bounds/non-container and data on empty path.",
        "stub": 'from typing import Any\ndef get_path(data: Any, path: str, default: Any = None) -> Any:\n    raise NotImplementedError\n',
    },
]


def run_suite(
    tag: str, reset_memory: bool = False, escalate_model: str | None = None
) -> dict:
    root = Path(__file__).parent
    data_dir = root / "data"
    if reset_memory:
        for p in (data_dir / "qmem.jsonl", data_dir / "negativ.jsonl"):
            if p.exists():
                p.unlink()

    results = []
    t_start = time.time()

    for item in TASKS:
        tdir = root / item["dir"]
        target_path = tdir / item["target"]
        target_path.write_text(item["stub"], encoding="utf-8")

        reasoner = _reasoner_for(str(target_path), item["test"])
        esc_reasoner = (
            make_llm_reasoner(
                str(target_path),
                item["test"],
                model_override=escalate_model,
                temperature_override=0.3,
            )
            if escalate_model
            else None
        )
        test_content = (tdir / item["test"]).read_text(encoding="utf-8")
        canon = make_llm_canonicalizer()
        orch = Orchestrator(
            data_dir=data_dir,
            workspace=tdir,
            max_corrections=3,
            max_reframes=1,
            verify_memory_hits=True,
            use_embeddings=True,
            reasoner=reasoner,
            escalate_reasoner=esc_reasoner,
            target_file=target_path,
            canonicalizer=canon,
            test_content=test_content,
        )
        rephraser = make_llm_rephraser()
        if rephraser is not None:
            orch.reframer.rephrase_fn = rephraser
        res = orch.solve(item["task"])
        results.append(
            {
                "name": item["name"],
                "status": res.status,
                "n_attempts": res.n_attempts,
                "reframed": res.reframed,
                "from_memory": res.from_memory, "memory_mode": res.memory_mode,
                "latency_s": res.latency_s,
                "passed": res.verify_result.passed if res.verify_result else 0,
                "total": res.verify_result.total if res.verify_result else 0,
            }
        )

    n = len(results)
    confirmed = sum(1 for r in results if r["status"] == "confirmed")
    pass_at_1 = sum(1 for r in results if r["status"] == "confirmed" and r["n_attempts"] <= 1)
    reframed = sum(1 for r in results if r["reframed"])
    hits = sum(1 for r in results if r["from_memory"])
    avg_lat = round(sum(r["latency_s"] for r in results) / max(n, 1), 3)

    summary = {
        "tag": tag,
        "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "n_tasks": n,
        "pass_rate": round(confirmed / n, 3),
        "pass_at_1": round(pass_at_1 / n, 3),
        "reframe_rate": round(reframed / n, 3),
        "memory_hit_rate": round(hits / n, 3),
        # replay/cache only: a stored artifact was reused (transfer = regeneration)
        "artifact_reuse_rate": round(sum(1 for r in results if r["memory_mode"] in ("cache", "replay")) / n, 3),
        "avg_latency_s": avg_lat,
        "total_time_s": round(time.time() - t_start, 2),
        "tasks": results,
    }

    eval_dir = data_dir / "eval"
    eval_dir.mkdir(parents=True, exist_ok=True)
    out_path = eval_dir / f"{tag}.json"
    out_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"\n=== EVAL ({tag}) saved to {out_path} ===")
    print(json.dumps(summary, indent=2))
    return summary


if __name__ == "__main__":
    tag = sys.argv[1] if len(sys.argv) > 1 else "baseline"
    reset = "--reset" in sys.argv
    esc = None
    if "--escalate" in sys.argv:
        idx = sys.argv.index("--escalate")
        if idx + 1 < len(sys.argv):
            esc = sys.argv[idx + 1]
    run_suite(tag=tag, reset_memory=reset, escalate_model=esc)
