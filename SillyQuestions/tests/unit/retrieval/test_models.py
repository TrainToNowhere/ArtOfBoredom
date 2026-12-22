import json
from pathlib import Path

from silly_questions.config import load_settings
from silly_questions.retrieval.fakes import FakeEmbedder, FakeReranker
from silly_questions.retrieval.models import Embedder, Reranker


def test_fake_embedder_is_deterministic_and_normalised() -> None:
    e: Embedder = FakeEmbedder(dim=16)
    a, b = e.embed(["hello world", "hello world"])
    assert a == b and len(a) == 16
    assert abs(sum(x * x for x in a) - 1.0) < 1e-6


def test_fake_embedder_empty_text_gives_fixed_unit_vector() -> None:
    e = FakeEmbedder(dim=8)
    a, b = e.embed(["", "  ,, "])
    assert a == b == [1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]


def test_fake_embedder_unrelated_texts_are_near_orthogonal() -> None:
    e = FakeEmbedder(dim=64)
    a, b = e.embed(["reset the password", "bake sourdough bread"])
    assert abs(sum(x * y for x, y in zip(a, b, strict=True))) < 0.5


def test_fake_embedder_shared_tokens_are_similar() -> None:
    e = FakeEmbedder(dim=64)
    a, b = e.embed(["Reset the password", "reset the PASSWORD now"])
    assert sum(x * y for x, y in zip(a, b, strict=True)) > 0.7


def test_fake_reranker_scores_query_token_share() -> None:
    r: Reranker = FakeReranker()
    s = r.score("reset password", ["how to reset a password", "bake bread", "reset it"])
    assert s == [1.0, 0.0, 0.5]


def test_fake_reranker_empty_query_scores_zero() -> None:
    assert FakeReranker().score("  ", ["a", "b"]) == [0.0, 0.0]


def test_config_defaults_match_benchmark_selection() -> None:
    sel = json.loads(Path("benchmarks/models/selection.json").read_text())
    s = load_settings({"SQ_DATA_DIR": "/tmp/sq-test"})
    assert (s.embedding_model, s.reranker_model, s.vector_dim) == (
        sel["embedding_model"],
        sel["reranker_model"],
        sel["vector_dim"],
    )
    assert sel["p95_embed_ms"] <= 100 and sel["p95_rerank_50_ms"] <= 300
    assert sel["recall_at_5_de_en"] >= 0.8
