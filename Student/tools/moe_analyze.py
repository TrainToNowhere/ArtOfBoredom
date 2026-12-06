"""Analyse MoE expert profiles (§7.2): do building blocks have distinct expert sets?

Reads `data/expert_profiles.jsonl` (from tools/moe_router_probe.py) and answers:
  - how many experts each block touches in total,
  - the per-block TOP experts (most selected),
  - pairwise Jaccard overlap of each block's top-N expert set,
  - a shared core (in every block) vs block-specific experts.

If the top sets barely overlap, tasks have an expert signature (supports routing
priors / expert packing); if everything overlaps, activation is not task-selective.

    python3 tools/moe_analyze.py --top 20
"""

from __future__ import annotations

import argparse
import json
from itertools import combinations
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROFILES = ROOT / "data" / "expert_profiles.jsonl"


def load(path: Path) -> dict[str, dict[tuple[int, int], int]]:
    """block -> {(layer, expert): count}"""
    out: dict[str, dict[tuple[int, int], int]] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        d = json.loads(line)
        counts: dict[tuple[int, int], int] = {}
        for layer in d["layers"]:
            for e, c in layer["counts"].items():
                counts[(layer["layer"], int(e))] = c
        out[d["block"]] = counts
    return out


def top_set(counts: dict[tuple[int, int], int], n: int) -> set:
    return {k for k, _ in sorted(counts.items(), key=lambda kv: kv[1], reverse=True)[:n]}


def jaccard(a: set, b: set) -> float:
    return len(a & b) / max(len(a | b), 1)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--top", type=int, default=20)
    ap.add_argument("--profiles", default=str(PROFILES))
    args = ap.parse_args()
    prof = load(Path(args.profiles))
    blocks = sorted(prof)
    print(f"{len(blocks)} blocks, {args.top} top experts each (layer,expert)\n")
    print(f"{'block':12s} {'selections':>11s} {'distinct':>9s}  top experts (layer:expert)")
    tops: dict[str, set] = {}
    for b in blocks:
        c = prof[b]
        tops[b] = top_set(c, args.top)
        top = sorted(c.items(), key=lambda kv: kv[1], reverse=True)[:4]
        print(f"{b:12s} {sum(c.values()):11d} {len(c):9d}  "
              + " ".join(f"{l}:{e}({n})" for (l, e), n in top))

    print("\npairwise Jaccard of the top sets:")
    pairs = sorted(combinations(blocks, 2),
                   key=lambda ab: jaccard(tops[ab[0]], tops[ab[1]]), reverse=True)
    for a, b in pairs[:5]:
        print(f"  most similar: {a:10s} {b:10s} {jaccard(tops[a], tops[b]):.3f}")
    for a, b in pairs[-3:]:
        print(f"  least similar: {a:10s} {b:10s} {jaccard(tops[a], tops[b]):.3f}")
    mean = sum(jaccard(tops[a], tops[b]) for a, b in pairs) / max(len(pairs), 1)
    print(f"  mean Jaccard = {mean:.3f}")

    core = set.intersection(*tops.values())
    union = set.union(*tops.values())
    print(f"\ncore (in every top set): {len(core)}   union: {len(union)}   "
          f"core/union = {len(core)/max(len(union),1):.3f}")
    print("=> high overlap means experts are not task-selective; low overlap means a signature")


if __name__ == "__main__":
    main()
