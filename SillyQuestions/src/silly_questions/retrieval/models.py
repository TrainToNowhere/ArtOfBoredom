"""Protocols for the embedding and reranking models used by retrieval."""

from collections.abc import Sequence
from typing import Protocol


class Embedder(Protocol):
    """Turns texts into L2-normalised vectors of length ``dim``."""

    dim: int

    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


class Reranker(Protocol):
    """Scores documents against a query; one value in ``[0, 1]`` per document, in input order."""

    def score(self, query: str, docs: Sequence[str]) -> list[float]: ...
