"""Demo: run the learning loop end-to-end on the hello task."""

from __future__ import annotations

import sys
from pathlib import Path

# Add src to path
sys.path.insert(0, str(Path(__file__).parent / "src"))

from orchestrator import Orchestrator, save_result
from llm_reasoner import make_llm_reasoner


def main():
    task_dir = Path(__file__).parent / "tasks" / "hello"
    target_file = str(task_dir / "hello.py")
    test_file = "test_hello.py"

    reasoner = make_llm_reasoner(target_file, test_file)

    orch = Orchestrator(
        data_dir="data",
        workspace=str(task_dir),
        max_corrections=3,
        max_reframes=2,
        reasoner=reasoner,
    )

    task = "Implement a greet(name) function that returns 'Hello, <name>!'"
    result = orch.solve(task)

    print("\n=== RESULT ===")
    print(f"status:    {result.status}")
    print(f"question:  {result.question}")
    print(f"canonical: {result.canonical}")
    print(f"hypothesis: {result.hypothesis}")
    print(f"answer:    {result.answer}")
    print(f"approach:  {result.approach}")
    print(f"attempts:  {result.n_attempts}")
    print(f"reframed:  {result.reframed}")
    print(f"from_memory: {result.from_memory}")
    if result.verify_result:
        vr = result.verify_result
        print(f"verify:    {vr.passed}/{vr.total} passed, rc={vr.returncode}")
        if vr.output:
            print(f"output:    {vr.output[:300]}")

    save_result(result, "data/results.jsonl")

    print("\n=== MEMORY STATS ===")
    print(orch.stats())

    # Show the generated code
    print("\n=== GENERATED CODE ===")
    print(Path(target_file).read_text())


if __name__ == "__main__":
    main()
