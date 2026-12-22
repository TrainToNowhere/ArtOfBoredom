"""T14 — expert pruning plan from router importance (CONCEPT_LONG §8).

§8: "Expert pruning (whole experts, Wanda score, recovery). Importance signals
come from the router." Using the router-importance profiles from T8
(`data/expert_profiles.jsonl`), this computes per layer, over a calibration corpus
(our 9 building blocks), how much activation MASS the top-N experts carry. If a
small N keeps most of the mass, those layers can drop the rest.

Output `data/expert_prune_plan.json`:
  per layer: n_experts, kept at each ratio, mass retained, the keep list.

This quantifies the opportunity; actually rebuilding a pruned MoE is a follow-up.
"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROFILES = ROOT / "data" / "expert_profiles.jsonl"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--profiles", default=str(PROFILES))
    ap.add_argument("--ratios", default="0.25,0.5,0.75",
                    help="fractions of each layer's experts to keep")
    ap.add_argument("--out", default=str(ROOT / "data" / "expert_prune_plan.json"))
    args = ap.parse_args()
    ratios = [float(x) for x in args.ratios.split(",")]

    mass: dict[int, defaultdict[int, int]] = defaultdict(lambda: defaultdict(int))
    n_experts = 0
    for line in Path(args.profiles).read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        d = json.loads(line)
        for layer in d["layers"]:
            n_experts = max(n_experts, max(int(e) for e in layer["counts"]) + 1)
            for e, c in layer["counts"].items():
                mass[layer["layer"]][int(e)] += c

    plan = {"n_experts_per_layer": n_experts, "ratios": ratios, "layers": []}
    print(f"{'layer':>5} {'used':>5} {'total':>6}  " +
          "  ".join(f"keep{int(r*100)}%:mass" for r in ratios))
    for layer in sorted(mass):
        counts = mass[layer]
        total = sum(counts.values())
        ordered = sorted(counts.items(), key=lambda kv: kv[1], reverse=True)
        row = {"layer": layer, "used": len(counts), "selections": total, "keep": {}}
        line = f"{layer:5d} {len(counts):5d} {n_experts:6d}  "
        for r in ratios:
            n = max(1, int(round(n_experts * r)))
            kept = ordered[:n]
            kept_mass = sum(c for _, c in kept)
            row["keep"][f"{int(r*100)}%"] = {
                "n": n, "mass_retained": round(kept_mass / max(total, 1), 3),
                "experts": [e for e, _ in kept],
            }
            line += f"{kept_mass/max(total,1):.3f}          "
        plan["layers"].append(row)
        print(line)

    # aggregate: mean mass retained per ratio, and how many experts are unused
    for r in ratios:
        key = f"{int(r*100)}%"
        mean = sum(l["keep"][key]["mass_retained"] for l in plan["layers"]) / max(len(plan["layers"]), 1)
        print(f"keep {key}: mean mass retained = {mean:.3f}")
    unused = sum(n_experts - l["used"] for l in plan["layers"])
    print(f"experts never seen in the calibration corpus: {unused} "
          f"({unused / (n_experts*len(plan['layers'])):.1%})")

    Path(args.out).write_text(json.dumps(plan, indent=2), encoding="utf-8")
    print(f"wrote {args.out}")


if __name__ == "__main__":
    main()
