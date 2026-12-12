"""fragments — use the learning loop as a coding agent on a target file + tests.

The loop's premise (§5, §12) is a cheap verifier: a target module and a test
suite. Point `solve` at them and it runs QUESTION→HYPOTHESIS→TEST→CORRECT→
REFRAME→CONSOLIDATE, writing verified code into the target and storing the
question/answer/procedure in Q-Mem.

    # with an OpenAI-compatible endpoint (Ollama, colibri, OpenRouter, ...)
    TURNS_BASE_URL=http://127.0.0.1:11434/v1 TURNS_MODEL=qwen2.5-coder:7b \
      python3 fragments.py solve "Implement greet(name)" \
        --dir tasks/hello --target hello.py --test test_hello.py

    # reuse an existing memory directory and a teacher for escalation
    ... --data-dir data --escalate qwen3-coder-30b-a3b:latest --router
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from llm_reasoner import (  # noqa: E402
    make_llm_canonicalizer, make_llm_reasoner, make_llm_rephraser)
from orchestrator import Orchestrator  # noqa: E402


def build_orchestrator(
    *,
    task_dir: str | Path,
    target: str,
    test: str | None = None,
    test_cmd: str | None = None,
    data_dir: str,
    model: str | None = None,
    escalate: str | None = None,
    use_router: bool = False,
    use_canonicalizer: bool = True,
    use_embeddings: bool = True,
    max_corrections: int = 3,
    max_reframes: int = 1,
    reasoner=None,
    trust_exit_code: bool = False,
    guard: bool = True,
) -> Orchestrator:
    """Assemble the loop verified by (task_dir/test) or an arbitrary `test_cmd`
    (e.g. `pytest -q`, `make test`) for real repos.

    `test` names the file that DEFINES the spec (hashed and canonicalized). Without
    it there is no spec key; it must never default to the target itself (that
    hashed the code under change instead of the tests).
    """
    task_dir = Path(task_dir)
    target_path = (task_dir / target).resolve()
    test_name = test or ""
    test_path = task_dir / test_name if test_name else None
    test_content = (test_path.read_text(encoding="utf-8")
                    if test_path is not None and test_path.is_file() else "")

    r = reasoner or make_llm_reasoner(str(target_path), test_name,
                                      model_override=model, test_cmd=test_cmd)
    esc = (
        make_llm_reasoner(str(target_path), test_name, model_override=escalate,
                          temperature_override=0.3, test_cmd=test_cmd)
        if escalate else None
    )
    canon = make_llm_canonicalizer() if use_canonicalizer else None
    orch = Orchestrator(
        data_dir=data_dir,
        workspace=task_dir,
        max_corrections=max_corrections,
        max_reframes=max_reframes,
        verify_memory_hits=True,
        use_embeddings=use_embeddings,
        reasoner=r,
        escalate_reasoner=esc,
        target_file=target_path,
        canonicalizer=canon,
        test_content=test_content,
        use_router=use_router,
        trust_exit_code=trust_exit_code,
        guard=guard,
    )
    rephraser = make_llm_rephraser()
    if rephraser is not None:
        orch.reframer.rephrase_fn = rephraser
    return orch


def cmd_solve(args: argparse.Namespace) -> int:
    if args.base_url:
        os.environ["TURNS_BASE_URL"] = args.base_url
    if args.model:
        os.environ["TURNS_MODEL"] = args.model
    os.environ.setdefault("TURNS_PROVIDER", args.provider)
    if args.canonicalizer == "colibri":
        os.environ["TURNS_CANONICALIZER"] = "colibri"

    orch = build_orchestrator(
        task_dir=args.dir, target=args.target, test=args.test, data_dir=args.data_dir,
        model=args.model, escalate=args.escalate, use_router=args.router,
        use_canonicalizer=args.canonicalizer != "none",
        use_embeddings=not args.no_embeddings,
        max_corrections=args.corrections, max_reframes=args.reframes,
    )
    res = orch.solve(args.task)
    summary = {
        "status": res.status,
        "n_attempts": res.n_attempts,
        "reframed": res.reframed,
        "from_memory": res.from_memory,
        "latency_s": res.latency_s,
        "passed": res.verify_result.passed if res.verify_result else 0,
        "total": res.verify_result.total if res.verify_result else 0,
        "canonical": res.canonical,
        "memory": orch.memory.stats(),
    }
    print(json.dumps(summary, indent=2))
    return 0 if res.status == "confirmed" else 1


def cmd_fix(args: argparse.Namespace) -> int:
    """Solve one task in a real repo, verified by an arbitrary test command,
    with a report and an optional revert of the target on failure."""
    if args.base_url:
        os.environ["TURNS_BASE_URL"] = args.base_url
    if args.model:
        os.environ["TURNS_MODEL"] = args.model
    os.environ.setdefault("TURNS_PROVIDER", args.provider)
    if args.canonicalizer == "colibri":
        os.environ["TURNS_CANONICALIZER"] = "colibri"

    cwd = Path(args.cwd).resolve()
    target = cwd / args.target
    backup = target.read_text(encoding="utf-8") if target.exists() else None

    orch = build_orchestrator(
        task_dir=cwd, target=args.target, test=args.test_file or None,
        test_cmd=args.test_cmd, data_dir=args.data_dir,
        trust_exit_code=args.trust_exit_code, guard=not args.no_guard,
        model=args.model, escalate=args.escalate, use_router=args.router,
        use_canonicalizer=args.canonicalizer != "none",
        use_embeddings=not args.no_embeddings,
        max_corrections=args.corrections, max_reframes=args.reframes,
    )
    res = orch.solve(args.task)

    import subprocess
    proc = subprocess.run(args.test_cmd, shell=True, cwd=str(cwd), capture_output=True,
                          text=True, env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
    suite_ok = proc.returncode == 0
    reverted = False
    if not suite_ok and not args.keep and backup is not None:
        target.write_text(backup, encoding="utf-8")
        reverted = True

    report = {
        "task": args.task, "cwd": str(cwd), "target": args.target,
        "test_cmd": args.test_cmd, "status": res.status, "n_attempts": res.n_attempts,
        "reframed": res.reframed, "from_memory": res.from_memory,
        "latency_s": res.latency_s, "suite_ok": suite_ok, "reverted": reverted,
        "canonical": res.canonical,
    }
    if args.report:
        rp = Path(args.report)
        rp.parent.mkdir(parents=True, exist_ok=True)
        rp.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0 if suite_ok else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="fragments",
                                 description="Fragments learning loop as a coding agent")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("solve", help="solve one task against a fixed test suite")
    s.add_argument("task", help="the task/question in one sentence")
    s.add_argument("--dir", required=True, help="task directory containing target + test")
    s.add_argument("--target", required=True, help="target module filename inside --dir")
    s.add_argument("--test", required=True, help="test filename inside --dir")
    s.add_argument("--data-dir", default=str(ROOT / "data"))
    s.add_argument("--provider", default="custom")
    s.add_argument("--base-url", default="")
    s.add_argument("--model", default="")
    s.add_argument("--escalate", default="")
    s.add_argument("--router", action="store_true")
    s.add_argument("--canonicalizer", choices=["llm", "colibri", "none"], default="llm")
    s.add_argument("--no-embeddings", action="store_true")
    s.add_argument("--corrections", type=int, default=3)
    s.add_argument("--reframes", type=int, default=1)
    s.set_defaults(fn=cmd_solve)

    f = sub.add_parser("fix", help="solve in a repo against an arbitrary test command")
    f.add_argument("task")
    f.add_argument("--cwd", required=True, help="repo/working directory")
    f.add_argument("--target", required=True, help="target file, relative to --cwd")
    f.add_argument("--test-cmd", required=True, help="shell command that verifies the repo")
    f.add_argument("--data-dir", default=str(ROOT / "data"))
    f.add_argument("--provider", default="custom")
    f.add_argument("--base-url", default="")
    f.add_argument("--model", default="")
    f.add_argument("--escalate", default="")
    f.add_argument("--router", action="store_true")
    f.add_argument("--canonicalizer", choices=["llm", "colibri", "none"], default="llm")
    f.add_argument("--no-embeddings", action="store_true")
    f.add_argument("--corrections", type=int, default=3)
    f.add_argument("--reframes", type=int, default=1)
    f.add_argument("--test-file", default="",
                   help="test file (relative to --cwd) that defines the spec; enables "
                        "spec-hash memory hits and the expected-test-count check")
    f.add_argument("--trust-exit-code", action="store_true",
                   help="accept a 0 exit code as green when the test output has no "
                        "parseable test count (e.g. `make test`); weaker proof")
    f.add_argument("--no-guard", action="store_true",
                   help="disable the static guard on the target (sys.exit, "
                        "subprocess, ...); needed for CLI-style modules")
    f.add_argument("--keep", action="store_true", help="do not revert the target on failure")
    f.add_argument("--report", default="")
    f.set_defaults(fn=cmd_fix)

    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
