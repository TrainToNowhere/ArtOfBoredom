"""Retrieval over the question memory.

Order (per CONCEPT_LONG.md §4.5):
1. Exact match on `canonical` (hash lookup).
2. Hybrid: BM25 (exact API names, identifiers) + Dense Embeddings on `canonical`
   combined via Reciprocal Rank Fusion (RRF).
3. Proof weighting: confirmed entries outrank unconfirmed/refuted ones.
   Similarity answers "which entry?", test results answer "is it valid?".
"""

from __future__ import annotations

import json
import math
import os
import re
import urllib.error
import urllib.request
from collections import Counter
from typing import Any

from memory import QEntry, QuestionMemory, canonical_hash, make_canonical
from router import Router


def _tokenize(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower())


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


class Embedder:
    """Optional OpenAI-compatible embedding client (e.g. local Ollama qwen3-embedding:0.6b)."""

    def __init__(
        self,
        base_url: str | None = None,
        model: str | None = None,
        timeout: float = 5.0,
    ):
        self.base_url = (base_url or os.environ.get("EMBED_BASE_URL", "http://127.0.0.1:11434/v1")).rstrip("/")
        self.model = model or os.environ.get("EMBED_MODEL", "qwen3-embedding:0.6b")
        self.timeout = timeout
        self._cache: dict[str, list[float]] = {}
        self._available: bool | None = None

    def embed(self, text: str) -> list[float] | None:
        if self._available is False:
            return None
        if text in self._cache:
            return self._cache[text]
        payload = json.dumps({"model": self.model, "input": text}).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}/embeddings",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            vec = body["data"][0]["embedding"]
            self._cache[text] = vec
            self._available = True
            return vec
        except Exception:  # noqa: BLE001
            # Disable further calls if endpoint is unreachable
            if self._available is None:
                self._available = False
            return None


class Reranker:
    """Optional cross-encoder reranker (CONCEPT_LONG §4.5: the largest precision
    lever). Loaded lazily from sentence-transformers; OFF unless RERANK_MODEL is
    set, so the core stays dependency-free.

    Rerank only the RRF candidates (embedding is for recall, the cross-encoder for
    precision). Returns None when unavailable, so the caller keeps the RRF order.
    """

    def __init__(self, model_name: str | None = None, device: str | None = None):
        self.model_name = model_name or os.environ.get("RERANK_MODEL", "")
        self.device = device or os.environ.get("RERANK_DEVICE") or None
        self._model = None
        self._available: bool | None = None

    def rerank(self, query: str, docs: list[str]) -> list[float] | None:
        if not self.model_name or not docs or self._available is False:
            return None
        try:
            if self._model is None:
                from sentence_transformers import CrossEncoder  # lazy, optional
                self._model = CrossEncoder(self.model_name, device=self.device)
            scores = self._model.predict([(query, d) for d in docs])
            self._available = True
            return [float(s) for s in scores]
        except Exception:  # noqa: BLE001  (model missing/broken -> keep RRF order)
            self._available = False
            return None


class BM25:
    """Tiny BM25 implementation over a list of documents."""

    def __init__(self, documents: list[list[str]]):
        self.docs = documents
        self.n = len(documents)
        self.doc_freqs: list[Counter] = [Counter(doc) for doc in documents]
        self.doc_len = [len(doc) for doc in documents]
        self.avgdl = sum(self.doc_len) / max(self.n, 1)
        self.idf: dict[str, float] = {}
        df: Counter[str] = Counter()
        for doc in documents:
            for term in set(doc):
                df[term] += 1
        for term, freq in df.items():
            self.idf[term] = math.log((self.n - freq + 0.5) / (freq + 0.5) + 1.0)
        self.k1 = 1.5
        self.b = 0.75

    def score(self, query_terms: list[str], doc_idx: int) -> float:
        score = 0.0
        doc_freq = self.doc_freqs[doc_idx]
        doc_len = self.doc_len[doc_idx]
        if self.avgdl == 0:
            return 0.0
        for term in query_terms:
            if term not in doc_freq:
                continue
            tf = doc_freq[term]
            idf = self.idf.get(term, 0.0)
            numerator = tf * (self.k1 + 1)
            denominator = tf + self.k1 * (1 - self.b + self.b * doc_len / self.avgdl)
            score += idf * numerator / denominator
        return score

    def top_k(self, query: str, k: int = 10) -> list[tuple[int, float]]:
        query_terms = _tokenize(query)
        scored = [(i, self.score(query_terms, i)) for i in range(self.n)]
        scored.sort(key=lambda x: x[1], reverse=True)
        return [(i, s) for i, s in scored if s > 0][:k]


class Retriever:
    def __init__(
        self,
        memory: QuestionMemory,
        use_embeddings: bool = True,
        embedder: Embedder | None = None,
        use_router: bool = False,
        route_threshold: float = 0.55,
    ):
        self.memory = memory
        self.use_embeddings = use_embeddings
        self.embedder = embedder or (Embedder() if use_embeddings else None)
        self.use_router = use_router
        self.reranker: Reranker | None = (
            Reranker() if os.environ.get("RERANK_MODEL") else None)
        self.rerank_top_n = int(os.environ.get("RERANK_TOP_N", "20"))
        self.router: Router | None = None
        if use_router and self.embedder is not None:
            self.router = Router(self.embedder, route_threshold=route_threshold)
        self._bm25: BM25 | None = None
        self._entries: list[QEntry] = []
        self._vecs: dict[str, list[float]] = {}
        self._rebuild()

    def _rebuild(self) -> None:
        self._entries = list(self.memory._index.values())
        docs = [_tokenize(f"{e.question} {e.canonical}") for e in self._entries]
        self._bm25 = BM25(docs) if self._entries else None
        if self.router is not None and self._entries:
            self.router.rebuild(self._entries)

    def refresh(self) -> None:
        """Call after memory changes to keep BM25 & embedding cache in sync."""
        self._rebuild()

    def _get_vec(self, entry: QEntry) -> list[float] | None:
        if not self.use_embeddings or self.embedder is None:
            return None
        if entry.id in self._vecs:
            return self._vecs[entry.id]
        # Embed the concrete question (paraphrase space), not the truncated canonical.
        # Mapping question -> cluster happens in Consolidator.assign_canonical (§4.4).
        text = entry.question or entry.canonical
        vec = self.embedder.embed(text)
        if vec is not None:
            self._vecs[entry.id] = vec
        return vec

    # ---------------------------------------------------------------- retrieve

    def retrieve(self, question: str, top_k: int = 5) -> list[QEntry]:
        """Return candidate entries, best first. Empty list = miss."""
        if not self._entries:
            return []

        # 1. Exact canonical match
        canon = make_canonical(question)
        exact = self.memory.by_canonical(canon)
        if exact is not None:
            return [exact]

        canon_hash = canonical_hash(question)
        for entry in self._entries:
            if canonical_hash(entry.question) == canon_hash:
                return [entry]

        # 2. Theme routing: restrict the dense search to the winning sub-index,
        #    with hard fallback to the global index (router != ceiling).
        theme_ids: set[int] = set()
        if self.router is not None:
            theme, conf = self.router.route(question)
            if theme is not None:
                members = self.router.members_for(theme)
                theme_ids = {
                    idx for idx, e in enumerate(self._entries) if e.id in members
                }

        # 3. BM25 ranking (global for lexical recall; sub-index not applied to
        #    BM25 so exact identifiers still surface)
        bm25_hits = self._bm25.top_k(question, k=20) if self._bm25 else []
        rrf_scores: dict[int, float] = {}
        k_rrf = 60.0
        for rank, (idx, _) in enumerate(bm25_hits):
            rrf_scores[idx] = rrf_scores.get(idx, 0.0) + 1.0 / (k_rrf + rank + 1)

        # 4. Dense embedding ranking on the question + RRF fusion (routed)
        if self.use_embeddings and self.embedder is not None:
            q_vec = self.embedder.embed(question)
            if q_vec is not None:
                dense_scored: list[tuple[int, float]] = []
                for idx, entry in enumerate(self._entries):
                    if theme_ids and idx not in theme_ids:
                        continue  # sub-index: only members of the routed theme
                    e_vec = self._get_vec(entry)
                    if e_vec is not None:
                        sim = _cosine(q_vec, e_vec)
                        # Generous recall: proof (test verification) filters precision.
                        if sim >= 0.70:
                            dense_scored.append((idx, sim))
                dense_scored.sort(key=lambda x: x[1], reverse=True)
                for rank, (idx, _) in enumerate(dense_scored[:20]):
                    rrf_scores[idx] = rrf_scores.get(idx, 0.0) + 1.0 / (k_rrf + rank + 1)

        if not rrf_scores:
            return []

        # 4. Proof weighting (Thesis 2): confirmed entries get a boost,
        #    repeatedly refuted entries are penalized.
        final_scored: list[tuple[int, float]] = []
        for idx, base_score in rrf_scores.items():
            entry = self._entries[idx]
            proof_factor = 1.0
            if entry.status == "confirmed":
                proof_factor = 1.0 + min(0.5, 0.1 * entry.n_confirmed)
            elif entry.status == "rejected":
                proof_factor = max(0.2, 1.0 - 0.2 * entry.n_rejected)
            elif entry.deprioritized:
                proof_factor = 0.5  # stale untested: kept, but ranked lower (§4.4)
            final_scored.append((idx, base_score * proof_factor))

        final_scored.sort(key=lambda x: x[1], reverse=True)
        final = [self._entries[idx] for idx, _ in final_scored[:top_k]]

        # §4.5: RRF+proof gives recall; the cross-encoder reranks the candidates
        # for precision. Absent a reranker, the RRF order is kept.
        if self.reranker is not None and len(final_scored) > 1:
            cand = [self._entries[idx] for idx, _ in final_scored[: self.rerank_top_n]]
            scores = self.reranker.rerank(
                question, [f"{e.question} {e.canonical}" for e in cand])
            if scores is not None:
                order = sorted(range(len(cand)), key=lambda i: scores[i], reverse=True)
                final = [cand[i] for i in order][:top_k]
        return final

    def best_canonical(self, key: str, sim_threshold: float = 0.72) -> QEntry | None:
        """Return the entry whose canonical building-block key matches.

        Exact match first; otherwise embedding similarity on the canonical keys
        (the canonicalizer is the same model, so near-identical names should
        land together). Verification remains the judge downstream.
        """
        exact = self.memory.by_canonical(key)
        if exact is not None:
            return exact
        if not self.use_embeddings or self.embedder is None or not self._entries:
            return None
        q_vec = self.embedder.embed(key)
        if q_vec is None:
            return None
        best_entry: QEntry | None = None
        best_sim = 0.0
        for entry in self._entries:
            e_vec = self._get_vec(entry)  # question embedding (fallback)
            c_vec = self.embedder.embed(entry.canonical or entry.question)
            if c_vec is None:
                continue
            sim = max(_cosine(q_vec, c_vec), _cosine(q_vec, e_vec) if e_vec else 0.0)
            if sim > best_sim:
                best_sim = sim
                best_entry = entry
        if best_entry is not None and best_sim >= sim_threshold:
            return best_entry
        return None

    def best(self, question: str) -> QEntry | None:
        results = self.retrieve(question, top_k=1)
        if not results:
            return None
        cand = results[0]
        # Require either exact canonical match or meaningful lexical/semantic overlap
        canon = make_canonical(question)
        if cand.canonical == canon or canonical_hash(cand.question) == canonical_hash(question):
            return cand
        q_tokens = set(_tokenize(question))
        c_tokens = set(_tokenize(cand.question))
        if q_tokens and c_tokens:
            jaccard = len(q_tokens & c_tokens) / len(q_tokens | c_tokens)
            if jaccard >= 0.30:
                return cand
        if self.use_embeddings and self.embedder is not None:
            q_vec = self.embedder.embed(question)
            c_vec = self._get_vec(cand)
            if q_vec is not None and c_vec is not None and _cosine(q_vec, c_vec) >= 0.72:
                return cand
        return None

    def stats(self) -> dict[str, int]:
        return self.memory.stats()
