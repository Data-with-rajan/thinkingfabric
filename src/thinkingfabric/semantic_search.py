"""Semantic capability search — real embedding-based similarity between a
natural-language query and a capability's purpose text, as an alternative
to `registry.search()`'s exact/dot-hierarchy-prefix matching. The honest,
buildable version of what WHITEPAPER.md's Capability Graph vision calls
"search-based instead of folder-based" discovery — genuine semantic
understanding, not a fabricated "AI understands everything" claim.

Optional: needs the `semantic` extra (`pip install thinkingfabric[semantic]`)
— lazy-imported so the base install stays exactly as lightweight as it's
been all along (same reasoning as `a2a-sdk`/`pywin32`'s lazy imports
elsewhere in this codebase). Uses `fastembed` (ONNX Runtime, no PyTorch)
rather than `sentence-transformers` specifically because of the weight
difference — checked before choosing, not assumed: `fastembed` + its
default model is ~230MB total; `sentence-transformers` pulls in PyTorch,
which is multi-gigabyte. Verified for real that this produces genuine
semantic similarity, not just keyword overlap: a query about "reading git
commit history" scores higher against a GitHub search capability's purpose
text than a time-conversion one's, despite zero shared words between them.

`EmbeddingProvider` is a Protocol specifically so a real LLM-API-based
provider (OpenAI, Voyage) could be added as a second implementation later —
not built here, since shipping an untested integration against an API this
environment has no credentials for would violate this project's own
"verified, not assumed" standard everywhere else. `FastEmbedProvider` is
the one real, tested, offline, zero-API-key implementation shipped today.
"""

from __future__ import annotations

import math
from typing import Protocol, runtime_checkable


@runtime_checkable
class EmbeddingProvider(Protocol):
    def embed(self, texts: list[str]) -> list[list[float]]: ...


class FastEmbedProvider:
    """Real, local, offline semantic embeddings via `fastembed` (ONNX
    Runtime) — no API key, no per-call cost, no PyTorch. Downloads its
    default model once (~65MB, cached by huggingface_hub) on first use."""

    def __init__(self, model_name: str = "BAAI/bge-small-en-v1.5"):
        try:
            from fastembed import TextEmbedding
        except ImportError as e:
            raise ImportError(
                "Semantic search needs the 'semantic' extra: pip install thinkingfabric[semantic]"
            ) from e
        self._model = TextEmbedding(model_name=model_name)

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [vector.tolist() for vector in self._model.embed(texts)]


def cosine_similarity(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


def capability_text(contract: dict) -> str:
    """What gets embedded for each contract — `purpose` is the primary
    signal (it's the one field every real contract in this repo actually
    writes as a genuine natural-language sentence); capability ids add a
    little extra lexical grounding without dominating the embedding."""
    parts = [contract.get("purpose", "")]
    parts.extend(contract.get("capabilities", []) or [])
    return ". ".join(p for p in parts if p)


def semantic_search(
    query: str,
    contracts: list[dict],
    provider: EmbeddingProvider | None = None,
    top_k: int = 5,
) -> list[tuple[dict, float]]:
    """Rank `contracts` by real semantic similarity between `query` and
    each contract's purpose/capabilities text. Returns the top_k
    (contract, similarity_score) pairs, highest similarity first.

    O(n) re-embedding of every contract on every call — fine at today's
    scale (a handful of published contracts), not yet optimized with a
    precomputed/cached embedding index. That would be the real next step
    if this were run against a registry with thousands of entries,
    mirroring how registry.py's own index started naive and was only
    optimized once stress testing actually showed it mattered — not
    optimized preemptively for a scale that doesn't exist yet.
    """
    if not contracts:
        return []
    provider = provider or FastEmbedProvider()
    texts = [query, *(capability_text(c) for c in contracts)]
    vectors = provider.embed(texts)
    query_vector, contract_vectors = vectors[0], vectors[1:]
    scored = [(contract, cosine_similarity(query_vector, vector)) for contract, vector in zip(contracts, contract_vectors)]
    scored.sort(key=lambda pair: -pair[1])
    return scored[:top_k]
