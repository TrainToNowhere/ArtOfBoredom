"""Validate the held-out task set itself (no LLM needed).

For every task in eval_heldout.HELDOUT_TASKS:
  1. the reference solution passes ALL tests (and the executed count equals the
     statically defined count),
  2. the stub FAILS (non-vacuous suite),
  3. the reference passes the verifier guard (the guard does not block honest code),
  4. no reference solution lies inside a task directory (the loop must not see it),
  5. task.json is complete and the family has >= 3 members,
  6. leakage: no distinctive public name of a held-out reference appears in code
     or data that feeds prompts or training (src/, lora/, data/lora, data/corpus,
     tasks/).
Exit code 1 on any problem. `make heldout-check`.
"""

from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from eval_heldout import HELDOUT_TASKS  # noqa: E402
from memory import count_tests  # noqa: E402
from verifier import Verifier, guard_violation  # noqa: E402


def check(item: dict) -> list[str]:
    problems: list[str] = []
    tdir = ROOT / item["dir"]
    test_file = tdir / item["test"]
    ref = ROOT / "heldout" / "reference" / item["target"]
    if not test_file.exists() or not ref.exists():
        return [f"missing test or reference ({test_file.name}, {ref.name})"]
    expected = count_tests(test_file.read_text(encoding="utf-8"))
    cmd = f"python3 -m unittest {item['test']}"
    for label, source, want_ok in (("reference", ref.read_text(encoding="utf-8"), True),
                                   ("stub", item["stub"], False)):
        with tempfile.TemporaryDirectory() as tmp:
            shutil.copy(test_file, Path(tmp) / item["test"])
            (Path(tmp) / item["target"]).write_text(source, encoding="utf-8")
            res = Verifier(cwd=tmp).run(cmd, expected_tests=expected)
            if res.ok != want_ok:
                problems.append(f"{label}: ok={res.ok} ({res.passed}/{res.total})\n"
                                + res.output[-600:])
            if want_ok and res.total != expected:
                problems.append(f"{label}: ran {res.total}, defined {expected}")
    violation = guard_violation(ref)
    if violation:
        problems.append(f"guard blocks reference: {violation}")
    for key in ("name", "family", "kind", "target", "task"):
        if not item.get(key):
            problems.append(f"task.json misses {key}")
    if item.get("kind") not in ("novel", "related", "disguised", "trap"):
        problems.append(f"unknown kind {item.get('kind')}")
    allowed = (item["test"], item["target"], "task.json", "__pycache__")
    stray = [p.name for p in tdir.iterdir() if p.name not in allowed]
    if stray:
        problems.append(f"unexpected files in task dir: {stray}")
    return problems


LEAK_SOURCES = ["src", "lora", "data/lora", "data/corpus", "tasks"]


def distinctive_names(item: dict) -> set[str]:
    """Public top-level names of the reference that are specific enough to grep."""
    import ast
    import re
    ref = ROOT / "heldout" / "reference" / item["target"]
    names = set()
    for node in ast.parse(ref.read_text(encoding="utf-8")).body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and not node.name.startswith("_"):
            if "_" in node.name or re.search(r"[a-z][A-Z]", node.name):
                names.add(node.name)
    return names


def leaks(tasks: list[dict]) -> list[str]:
    import re
    found = []
    files = [f for d in LEAK_SOURCES for f in (ROOT / d).rglob("*")
             if f.is_file() and f.suffix in (".py", ".jsonl", ".json", ".md")]
    texts = {f: f.read_text(encoding="utf-8", errors="ignore") for f in files}
    for item in tasks:
        for name in distinctive_names(item):
            pat = re.compile(rf"\b{re.escape(name)}\b")
            hits = [str(f.relative_to(ROOT)) for f, t in texts.items() if pat.search(t)]
            if hits:
                found.append(f"{item['name']}: '{name}' appears in {hits[:3]}")
    return found


def families(tasks: list[dict]) -> list[str]:
    counts: dict[str, int] = {}
    for t in tasks:
        counts[t.get("family", "")] = counts.get(t.get("family", ""), 0) + 1
    return [f"family '{f}' has only {n} task(s)" for f, n in counts.items()
            if f != "singletons" and n < 3]


def main() -> int:
    bad = 0
    for problem in families(HELDOUT_TASKS) + leaks(HELDOUT_TASKS):
        print("BAD " + problem)
        bad += 1
    for item in HELDOUT_TASKS:
        problems = check(item)
        print(f"{'OK ' if not problems else 'BAD'} {item['name']:10s} {item['kind']}")
        for p in problems:
            print("    " + p.replace("\n", "\n    "))
        bad += bool(problems)
    print(f"{len(HELDOUT_TASKS)} tasks, {bad} problem(s)")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
