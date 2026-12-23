"""sentence-transformers backed implementations (excluded from unit coverage; see tests/slow)."""

import math
from collections.abc import Sequence
from typing import Any

import torch
from sentence_transformers import CrossEncoder, SentenceTransformer

from silly_questions.retrieval.models import Embedder, Reranker


def resolve_device(device: str) -> str:
    """Map ``auto`` to ``cuda`` when available, else ``cpu``."""
    if device == "auto":
        return "cuda" if torch.cuda.is_available() else "cpu"
    return device


def _model_kwargs(device: str) -> dict[str, Any]:
    return {"torch_dtype": torch.float16} if device.startswith("cuda") else {}


class _StEmbedder:
    def __init__(self, name: str, device: str, prefix: str = "") -> None:
        self._prefix = prefix
        self._model = SentenceTransformer(
            name, device=device, trust_remote_code=False, model_kwargs=_model_kwargs(device)
        )
        dim = self._model.get_embedding_dimension()
        if dim is None:
            raise RuntimeError(f"embedding model {name!r} reports no dimension")
        self.dim: int = dim

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        vectors = self._model.encode(
            [self._prefix + t for t in texts], normalize_embeddings=True, convert_to_numpy=True, batch_size=32
        )
        return [[float(x) for x in v] for v in vectors]


class _StReranker:
    def __init__(self, name: str, device: str) -> None:
        self._model = CrossEncoder(name, device=device, trust_remote_code=False, model_kwargs=_model_kwargs(device))

    def score(self, query: str, docs: Sequence[str]) -> list[float]:
        if not docs:
            return []
        # Raw logits (CrossEncoder applies the model's own activation, a sigmoid, by default): the sigmoid below is the
        # only one, whatever the library default is.
        logits = self._model.predict(
            [(query, d) for d in docs], batch_size=16, convert_to_numpy=True, activation_fn=torch.nn.Identity()
        )
        return [1.0 / (1.0 + math.exp(-max(-60.0, min(60.0, float(x))))) for x in logits]


def load_embedder(name: str, device: str, prefix: str = "") -> Embedder:
    return _StEmbedder(name, resolve_device(device), prefix)


def load_reranker(name: str, device: str) -> Reranker:
    return _StReranker(name, resolve_device(device))
