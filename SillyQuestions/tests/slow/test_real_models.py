import json
import math
from pathlib import Path

import pytest

from silly_questions.retrieval.models_st import load_embedder, load_reranker

SELECTION = json.loads((Path(__file__).parents[2] / "benchmarks/models/selection.json").read_text())


@pytest.mark.slow
def test_selected_embedder_has_expected_dim_and_normalised_vectors() -> None:
    embedder = load_embedder(SELECTION["embedding_model"], "auto")
    assert embedder.dim == SELECTION["vector_dim"]
    vectors = embedder.embed(["Wie setze ich mein Passwort zurück?", "How do I reset my password?"])
    assert [len(v) for v in vectors] == [embedder.dim, embedder.dim]
    for v in vectors:
        assert abs(math.sqrt(sum(x * x for x in v)) - 1.0) < 1e-2
    assert sum(a * b for a, b in zip(*vectors, strict=True)) > 0.5


@pytest.mark.slow
def test_selected_reranker_scores_in_unit_range_and_prefers_relevant_doc() -> None:
    reranker = load_reranker(SELECTION["reranker_model"], "auto")
    scores = reranker.score(
        "Wie setze ich mein Passwort zurück?",
        ["To reset a password, use the reset link.", "Bake bread at 220 degrees."],
    )
    assert len(scores) == 2
    assert all(0.0 <= s <= 1.0 for s in scores)
    assert scores[0] > scores[1]
    assert reranker.score("x", []) == []
