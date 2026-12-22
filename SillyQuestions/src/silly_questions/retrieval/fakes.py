"""Deterministic, dependency-free stand-ins for the real models (used in tests)."""

import hashlib
import math
import re
from collections.abc import Sequence

_TOKEN_SPLIT = re.compile(r"[^0-9a-zA-Z]+")


def _tokens(text: str) -> list[str]:
    return [t for t in _TOKEN_SPLIT.split(text.lower()) if t]


class FakeEmbedder:
    """Token-hash embedder: every token maps to one dimension and a sign (stable across processes)."""

    def __init__(self, dim: int) -> None:
        self.dim = dim

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._embed_one(t) for t in texts]

    def _embed_one(self, text: str) -> list[float]:
        vec = [0.0] * self.dim
        for token in _tokens(text):
            digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
            value = int.from_bytes(digest, "big")
            vec[value % self.dim] += 1.0 if (value >> 32) & 1 else -1.0
        norm = math.sqrt(sum(x * x for x in vec))
        if norm == 0.0:
            vec = [0.0] * self.dim
            vec[0] = 1.0
            return vec
        return [x / norm for x in vec]


class FakeReranker:
    """Score = share of lower-cased query tokens that occur in the document."""

    def score(self, query: str, docs: Sequence[str]) -> list[float]:
        query_tokens = _tokens(query)
        if not query_tokens:
            return [0.0 for _ in docs]
        return [sum(1 for t in query_tokens if t in set(_tokens(d))) / len(query_tokens) for d in docs]
