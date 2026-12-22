"""Canonical-keyed expert sets: the RAG link for the MoE idea (CONCEPT_LONG §7.2).

Turns the T8 per-task router profiles into `block -> hot experts`, keyed by the
CANONICAL BUILDING BLOCK (the same key Q-Mem uses), so a retrieval hit can carry an
expert-prefetch hint: "this building block lights these (layer, expert) cells".

    python3 tools/block_experts.py --top 16
    # -> data/block_experts.json   {block: {layers: {layer: [expert, ...]}}}
"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROFILES = ROOT / "data" / "expert_profiles.jsonl"

# canonical block per base task (matches src/llm_reasoner.CANONICAL_LABELS)
CANON = {
    "hello": "string-formatting", "rle": "run-length-compression",
    "lru": "cache-eviction", "semver": "version-compare",
    "json_path": "json-path-lookup", "palin": "palindrome-check",
    "tempconv": "temperature-conversion", "anagram": "anagram-check",
    "fib": "fibonacci",
}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--top", type=int, default=16, help="experts per layer to record")
    ap.add_argument("--profiles", default=str(PROFILES))
    ap.add_argument("--out", default=str(ROOT / "data" / "block_experts.json"))
    args = ap.parse_args()

    # block -> layer -> {expert: count}
    blocks: dict[str, dict[int, defaultdict[int, int]]] = defaultdict(
        lambda: defaultdict(lambda: defaultdict(int)))
    for line in Path(args.profiles).read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        d = json.loads(line)
        block = CANON.get(d["block"], d["block"])
        for layer in d["layers"]:
            for e, c in layer["counts"].items():
                blocks[block][layer["layer"]][int(e)] += c

    out = {}
    for block, layers in blocks.items():
        out[block] = {"layers": {}}
        for layer, counts in layers.items():
            top = [e for e, _ in sorted(counts.items(), key=lambda kv: kv[1], reverse=True)][: args.top]
            out[block]["layers"][str(layer)] = top
        out[block]["n_layers"] = len(layers)

    Path(args.out).write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(f"wrote {args.out} for {len(out)} canonical blocks")
    for b in sorted(out):
        n = sum(len(v) for v in out[b]["layers"].values())
        print(f"  {b:24s} {out[b]['n_layers']} layers, {n} (layer,expert) hints")


if __name__ == "__main__":
    main()
