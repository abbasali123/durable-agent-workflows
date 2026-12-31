from __future__ import annotations

import hashlib
import math
import re
from typing import Protocol

from durable.config import Settings


class Embedder(Protocol):
    async def embed(self, texts: list[str]) -> list[list[float]]: ...


class HashEmbedder:
    """Deterministic bag-of-words and bigram hashing: offline, free, and good enough that texts sharing
    vocabulary are close. Swap in OpenAI embeddings for semantic similarity beyond shared words."""

    def __init__(self, dims: int = 256):
        self.dims = dims

    def _one(self, text: str) -> list[float]:
        v = [0.0] * self.dims
        words = re.findall(r"[a-z0-9]+", text.lower())
        grams = words + [f"{a}_{b}" for a, b in zip(words, words[1:], strict=False)]
        for g in grams:
            h = hashlib.md5(g.encode()).digest()
            v[int.from_bytes(h[:2], "big") % self.dims] += 1.0 if h[2] & 1 else -1.0
        n = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / n for x in v]

    async def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._one(t) for t in texts]


class OpenAIEmbedder:
    def __init__(self, api_key: str, model: str):
        from langchain_openai import OpenAIEmbeddings

        self._e = OpenAIEmbeddings(model=model, api_key=api_key)  # type: ignore[arg-type]

    async def embed(self, texts: list[str]) -> list[list[float]]:
        return await self._e.aembed_documents(texts)


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def make_embedder(s: Settings) -> Embedder:
    if s.use_real_llm:
        return OpenAIEmbedder(s.openai_api_key.get_secret_value(), s.embedding_model)  # type: ignore[union-attr]
    return HashEmbedder()
