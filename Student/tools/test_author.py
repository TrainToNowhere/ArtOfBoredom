"""T16 — test-author: an INDEPENDENT, non-vacuous unittest suite for a target module.

CONCEPT_LONG §12/§14: "Whoever generates tests and code from the same hand creates
reward hacking." So the author is a separate call from the code generator, and the
suite is validated to be NON-VACUOUS: it must pass on a reference implementation and
FAIL on a stub. This gives the loop a cheap verifier where none exists yet.

    python3 tools/test_author.py --target tasks/fib/fib.py --task "fib(n)" \
        --module fib --classname TestFib --out /tmp/test_fib_gen.py

Env: TURNS_BASE_URL / TURNS_MODEL (OpenAI-compatible; e.g. Ollama).
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from llm_reasoner import LLMClient, _env  # noqa: E402

SYSTEM = ("You write Python unittest suites. Reply with ONLY the test file source, "
          "no prose and no markdown fences. Import from the given module. Cover the "
          "described behavior and its edge cases; do not import the target by path.")


def run_suite(test_path: Path, workspace: Path) -> tuple[bool, int, int]:
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    p = subprocess.run([sys.executable, "-m", "unittest", test_path.name, "-v"],
                       cwd=str(workspace), capture_output=True, text=True, env=env)
    out = p.stdout + p.stderr
    return p.returncode == 0, out.count("... ok"), out.count("... FAIL") + out.count("... ERROR")


def validate_test(test_code: str, module: str, classname: str, reference: str, stub: str) -> dict:
    """Non-vacuity check: pass on `reference`, fail on `stub`. Returns the verdict."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        (tmp / f"{module}.py").write_text(reference, encoding="utf-8")
        (tmp / "test_gen.py").write_text(test_code, encoding="utf-8")
        ok_ref, p_ref, f_ref = run_suite(tmp / "test_gen.py", tmp)
        (tmp / f"{module}.py").write_text(stub, encoding="utf-8")
        ok_stub, _, _ = run_suite(tmp / "test_gen.py", tmp)
    return {"passes_on_reference": ok_ref, "fails_on_stub": not ok_stub,
            "reference_passed": p_ref, "reference_failed": f_ref,
            "non_vacuous": ok_ref and not ok_stub}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", required=True, help="reference implementation file")
    ap.add_argument("--task", required=True)
    ap.add_argument("--module", required=True, help="module name the tests import")
    ap.add_argument("--classname", default="TestGenerated")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    reference = Path(args.target).read_text(encoding="utf-8")
    stub = "raise NotImplementedError\n"
    client = LLMClient(base_url=_env("TURNS_BASE_URL", "http://127.0.0.1:11434/v1"),
                       model=_env("TURNS_MODEL", "qwen2.5-coder-local:latest"), timeout=240)
    prompt = (f"Module `{args.module}` implements: {args.task}\n\n"
              f"REFERENCE SOURCE:\n{reference[:4000]}\n\n"
              f"Write a unittest.TestCase class named `{args.classname}` that verifies "
              f"this behavior and its edge cases. Reply with ONLY the Python source.")
    code = client.chat([{"role": "system", "content": SYSTEM},
                        {"role": "user", "content": prompt}], temperature=0.0, max_tokens=2048)
    if code.strip().startswith("```"):
        code = code.strip().split("\n", 1)[1] if "\n" in code else code
        code = code.rstrip().removesuffix("```")
    Path(str(args.out) + ".candidate.py").write_text(code, encoding="utf-8")
    print("--- candidate preview ---")
    print(code[:300])
    verdict = validate_test(code, args.module, args.classname, reference, stub)
    print(json.dumps(verdict, indent=2))
    if verdict["non_vacuous"]:
        Path(args.out).write_text(code if code.endswith("\n") else code + "\n", encoding="utf-8")
        print(f"wrote non-vacuous test -> {args.out}")
    else:
        print("REJECTED: suite is vacuous or wrong (did not pass reference / pass stub)")
        sys.exit(2)


if __name__ == "__main__":
    main()
