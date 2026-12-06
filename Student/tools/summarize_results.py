"""One-screen summary of every eval JSON under data/eval (recursively).

Handy after a batch of runs: prints tag, pass_rate, pass@1, memory_hit_rate,
reframe_rate and total_time for every result file, newest files last.

    python3 tools/summarize_results.py            # print
    python3 tools/summarize_results.py --md       # also write data/eval/SUMMARY.md
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVAL = ROOT / "data" / "eval"
KEYS = ["pass_rate", "pass_at_1", "memory_hit_rate", "reframe_rate",
        "avg_latency_s", "total_time_s", "base_pass_rate", "adapter_pass_rate",
        "pass_rate_mean", "pass_at_1_mean"]


def collect() -> list[tuple[str, dict]]:
    rows: list[tuple[str, dict]] = []
    for f in sorted(EVAL.rglob("*.json")):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        if not isinstance(d, dict):
            continue
        if not any(k in d for k in KEYS):
            continue
        rows.append((str(f.relative_to(ROOT)), {k: d.get(k) for k in KEYS if k in d}))
    return rows


def fmt(rows: list[tuple[str, dict]]) -> str:
    if not rows:
        return "(no eval results found)"
    name_w = max(len(n) for n, _ in rows)
    cols = ["pass_rate", "pass@1", "mem_hit", "reframe", "avg_s", "total_s",
            "base", "adapter", "pass_mean", "pass@1mean"]
    keymap = {
        "pass_rate": "pass_rate", "pass@1": "pass_at_1", "mem_hit": "memory_hit_rate",
        "reframe": "reframe_rate", "avg_s": "avg_latency_s", "total_s": "total_time_s",
        "base": "base_pass_rate", "adapter": "adapter_pass_rate",
        "pass_mean": "pass_rate_mean", "pass@1mean": "pass_at_1_mean",
    }
    out = [f"{'file':<{name_w}}  " + "  ".join(f"{c:>8}" for c in cols)]
    out.append("-" * len(out[0]))
    for name, d in rows:
        vals = []
        for c in cols:
            v = d.get(keymap[c])
            vals.append(" " * 8 if v is None else f"{v:>8}")
        out.append(f"{name:<{name_w}}  " + "  ".join(vals))
    return "\n".join(out)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--md", action="store_true", help="also write data/eval/SUMMARY.md")
    args = ap.parse_args()
    table = fmt(collect())
    print(table)
    if args.md:
        (EVAL / "SUMMARY.md").write_text(
            "# Eval results — one-screen summary\n\n```\n" + table + "\n```\n",
            encoding="utf-8")
        print("\nwrote data/eval/SUMMARY.md")


if __name__ == "__main__":
    main()
