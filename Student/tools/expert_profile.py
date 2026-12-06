"""Turn a Colibri ROUTE_TRACE / .coli_usage dump into `block -> expert profile`.

This is the project glue for the MoE idea (record which experts a task activates,
then key it by the canonical building block so the RAG can warm/prefetch them).

Colibri emits this telemetry from engines/tiers that support it:
  - `ROUTE_TRACE=<path>`: one line per (moe call, batch row): "<call> <row> <layer> <id>:<gate.4f> ..."
    (colibri/GLM engine; NOT qwen36 on a CPU-only build).
  - `.coli_usage`: "<layer> <expert> <count>" sparse, plus two negative header lines.
Both formats are accepted here.

Output: data/expert_profiles.jsonl, one object per source file:
  {"block": <name>, "source": <file>, "layers": [{layer: n, "counts": {expert: n}}]}

Usage:
  python3 tools/expert_profile.py --trace ~/coli_trace.txt --block string-formatting
  python3 tools/expert_profile.py --usage ~/colibri-models/.../.coli_usage --block cache-eviction
"""

from __future__ import annotations

import argparse
import json
import re
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "expert_profiles.jsonl"


def parse_route_trace(path: Path) -> dict[int, "defaultdict[int, int]"]:
    """ROUTE_TRACE: '<call> <row> <layer> <id>:<gate> <id>:<gate> ...'"""
    layers: dict[int, defaultdict[int, int]] = defaultdict(lambda: defaultdict(int))
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        parts = line.split()
        if len(parts) < 4:
            continue
        try:
            layer = int(parts[2])
        except ValueError:
            continue
        for tok in parts[3:]:
            m = re.match(r"(\d+):", tok)
            if m:
                layers[layer][int(m.group(1))] += 1
    return layers


def parse_coli_usage(path: Path) -> dict[int, "defaultdict[int, int]"]:
    """'.coli_usage': '<layer> <expert> <count>' (negative layer = header)."""
    layers: dict[int, defaultdict[int, int]] = defaultdict(lambda: defaultdict(int))
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        f = line.split()
        if len(f) != 3:
            continue
        try:
            layer, expert, count = int(f[0]), int(f[1]), int(f[2])
        except ValueError:
            continue
        if layer < 0:  # -1 <n_layers> <n_experts> | -2 <version> <engine_id>
            continue
        layers[layer][expert] += count
    return layers


def summarize(layers) -> dict:
    out = []
    for layer in sorted(layers):
        counts = dict(sorted(layers[layer].items(), key=lambda kv: kv[1], reverse=True))
        out.append({"layer": layer, "n_experts": len(counts), "counts": counts})
    return {"n_layers": len(out), "n_distinct_experts": sum(l["n_experts"] for l in out), "layers": out}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--trace", default="")
    ap.add_argument("--usage", default="")
    ap.add_argument("--block", required=True, help="canonical building-block name to key this profile by")
    ap.add_argument("--out", default=str(OUT))
    args = ap.parse_args()

    src = Path(args.trace or args.usage)
    if not src.exists():
        raise SystemExit(f"no such file: {src}")
    layers = parse_route_trace(src) if args.trace else parse_coli_usage(src)
    prof = {"block": args.block, "source": str(src), **summarize(layers)}

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("a", encoding="utf-8") as f:
        f.write(json.dumps(prof, ensure_ascii=False) + "\n")
    print(f"block={args.block} layers={prof['n_layers']} "
          f"distinct_experts={prof['n_distinct_experts']} -> {out}")
    if prof["layers"]:
        top = max(prof["layers"], key=lambda l: sum(l["counts"].values()))
        print("hottest layer:", top["layer"], "experts:",
              list(top["counts"].items())[:6])


if __name__ == "__main__":
    main()
