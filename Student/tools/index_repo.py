"""#4 — index a repo's own tests into Q-Mem, so the loop starts warm (§4).

On a new repo the question memory is empty, so every task runs cold. This scans a
repo for test files, runs them, and for each GREEN test stores a Q-Mem entry whose:
  - question/spec is the test file (the building-block definition, §4.1),
  - canonical is the deterministic block name (colibri canonicalizer when
    TURNS_CANONICALIZER=colibri),
  - code is the module under test,
  - tests is the command that verifies it.
A later task on the same block then hits memory instead of regenerating.

    TURNS_CANONICALIZER=colibri COLI_BASE_URL=http://127.0.0.1:8000 \
      python3 tools/index_repo.py --repo ~/fixdemo --data-dir data_repo
"""

from __future__ import annotations

import argparse
import ast
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from llm_reasoner import make_llm_canonicalizer  # noqa: E402
from memory import QEntry, QuestionMemory  # noqa: E402


def find_tests(repo: Path) -> list[Path]:
    out = []
    for p in repo.rglob("*.py"):
        if p.name.startswith("test_") or p.name.endswith("_test.py") or "tests" in p.parts:
            if p.name.startswith("test_") or p.name.endswith("_test.py"):
                out.append(p)
    return sorted(set(out))


def imported_modules(test_src: str) -> list[str]:
    mods: list[str] = []
    try:
        tree = ast.parse(test_src)
    except SyntaxError:
        return mods
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            mods += [a.name.split(".")[0] for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            mods.append(node.module.split(".")[0])
    return sorted(set(mods))


def locate_module(repo: Path, name: str) -> Path | None:
    for cand in (repo / f"{name}.py", repo / name / "__init__.py"):
        if cand.exists():
            return cand
    for p in repo.rglob(f"{name}.py"):
        return p
    return None


def run_test(repo: Path, test: Path) -> tuple[bool, str]:
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    rel = test.relative_to(repo)
    cmd = f"python3 -m unittest {rel} -v"
    p = subprocess.run(cmd, shell=True, cwd=str(repo), capture_output=True, text=True, env=env)
    if p.returncode == 0:
        return True, cmd
    p2 = subprocess.run(f"python3 -m pytest -q {rel}", shell=True, cwd=str(repo),
                        capture_output=True, text=True, env=env)
    return (p2.returncode == 0 and p2.stdout.strip() != ""), f"python3 -m pytest -q {rel}"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--max-bytes", type=int, default=20000)
    args = ap.parse_args()

    repo = Path(args.repo).resolve()
    mem = QuestionMemory(args.data_dir)
    canon = make_llm_canonicalizer()
    stored = 0
    tests = find_tests(repo)
    print(f"[index] repo={repo} tests={len(tests)}")
    for test in tests:
        src = test.read_text(encoding="utf-8", errors="replace")
        ok, cmd = run_test(repo, test)
        if not ok:
            print(f"[index] SKIP (red) {test.relative_to(repo)}")
            continue
        block = canon(src) if canon else ""
        code = ""
        for m in imported_modules(src):
            mp = locate_module(repo, m)
            if mp and mp.is_file():
                code = mp.read_text(encoding="utf-8", errors="replace")[: args.max_bytes]
                break
        e = QEntry(
            id=f"q_index_{int(time.time()*1000)}",
            question=f"Building block defined by {test.relative_to(repo)}",
            canonical=block or f"block-{test.stem}",
            hypothesis=f"The module verified by {test.name} satisfies its suite.",
            answer=code[:200],
            approach=[f"run: {cmd}"],
            tests=[cmd],
            verifier=cmd,
            status="confirmed",
            n_confirmed=1,
            source="repo-index",
            store="trace",
        )
        e.code = code
        mem.add(e)
        stored += 1
        print(f"[index] OK {test.relative_to(repo)} -> canonical={e.canonical} "
              f"code={len(code)}B")
    print(f"[index] stored {stored}/{len(tests)} entries into {args.data_dir} "
          f"(memory total: {mem.count()})")


if __name__ == "__main__":
    main()
