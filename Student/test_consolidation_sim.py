"""Sanity: measure embedding similarity between paraphrased questions.

Checks whether CLUSTER_SIM_THRESHOLD = 0.85 is reachable by real paraphrases
(short 'mach weiter' style experiment, run on the server where qwen3-embedding lives).
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "src"))

from retrieval import Embedder, _cosine

PAIRS = [
    ("How should the compare_versions function handle version strings with pre-release suffixes like 'alpha' and 'beta'?",
     "How can we implement compare_versions(v1, v2) that correctly handles numeric comparison, missing patch versions, and pre-release suffixes?"),
    ("What is the expected return value of greet('Alice')?",
     "How can the greet function be implemented to return 'Hello, <name>!'?"),
    ("How should get_path handle a path with a non-existent key?",
     "What should get_path return if the path is an empty string?"),
]


def main():
    emb = Embedder(base_url="http://127.0.0.1:11434/v1", model="qwen3-embedding:0.6b")
    for a, b in PAIRS:
        va = emb.embed(a)
        vb = emb.embed(b)
        if va and vb:
            print(f"sim = {_cosine(va, vb):.4f}  |  {a[:48]}...  vs  {b[:48]}...")


if __name__ == "__main__":
    main()
