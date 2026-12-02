"""Embeddings for the C5 policy index (C5-01). OpenAI locally, Azure OpenAI in the cloud.

Chosen from the environment:
- AZURE_OPENAI_ENDPOINT set: Azure OpenAI. Also AZURE_OPENAI_API_KEY, AZURE_OPENAI_EMBEDDING_DEPLOYMENT
  and AZURE_OPENAI_API_VERSION (default 2024-10-21). EMBEDDING_MODEL names the model behind the
  deployment (deployment names are arbitrary), so vectors from different models are never mixed.
- otherwise OPENAI_API_KEY: OpenAI, model EMBEDDING_MODEL (default text-embedding-3-small).
- neither: no embedder; the index keeps the BM25 ranker.

EMBEDDING_DIM defaults to the model's own size (1536 for text-embedding-3-small). The `dimensions`
parameter is only sent when a different size is asked for.
Policy clause text holds no personal data. Search questions are guarded before they are embedded
(see vector_store.guard_query).
"""

from __future__ import annotations

import os
import threading
from collections import OrderedDict
from typing import Any, Optional, Protocol, Sequence

DEFAULT_MODEL = "text-embedding-3-small"
NATIVE_DIM = {"text-embedding-3-small": 1536, "text-embedding-3-large": 3072, "text-embedding-ada-002": 1536}


class Embedder(Protocol):
    model: str  # the underlying model name, part of every stored row's key
    dim: int

    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


class OpenAIEmbedder:
    """Works with `OpenAI` and `AzureOpenAI` clients. `request_model` is the deployment on Azure."""

    def __init__(self, client: Any, model: str, dim: int, request_model: Optional[str] = None,
                 cache_size: int = 256) -> None:
        self.client, self.model, self.dim = client, model, dim
        self.request_model = request_model or model
        self._cache: OrderedDict[str, list[float]] = OrderedDict()
        self._cache_size = cache_size
        self._lock = threading.Lock()

    def _call(self, texts: list[str]) -> list[list[float]]:
        kw: dict[str, Any] = {"model": self.request_model, "input": texts}
        if NATIVE_DIM.get(self.model) != self.dim:
            kw["dimensions"] = self.dim
        resp = self.client.embeddings.create(**kw)
        vecs = [d.embedding for d in sorted(resp.data, key=lambda d: d.index)]
        if any(len(v) != self.dim for v in vecs):
            raise ValueError(f"embedding size {len(vecs[0])} does not match EMBEDDING_DIM {self.dim}")
        return vecs

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Batches of 64. Single short texts (search questions) are cached."""
        texts = list(texts)
        if len(texts) == 1:
            with self._lock:
                hit = self._cache.get(texts[0])
            if hit is not None:
                return [hit]
        out: list[list[float]] = []
        for i in range(0, len(texts), 64):
            out.extend(self._call(texts[i:i + 64]))
        if len(texts) == 1:
            with self._lock:
                self._cache[texts[0]] = out[0]
                while len(self._cache) > self._cache_size:
                    self._cache.popitem(last=False)
        return out


def embedder_from_env(timeout: Optional[float] = None) -> Optional[OpenAIEmbedder]:
    timeout = timeout if timeout is not None else float(os.environ.get("POLICY_EMBED_TIMEOUT_S", "10"))
    model = os.environ.get("EMBEDDING_MODEL") or DEFAULT_MODEL
    dim = int(os.environ.get("EMBEDDING_DIM") or NATIVE_DIM.get(model, 1536))
    endpoint = os.environ.get("AZURE_OPENAI_ENDPOINT", "").strip()
    if endpoint:
        from openai import AzureOpenAI
        deployment = os.environ.get("AZURE_OPENAI_EMBEDDING_DEPLOYMENT") or model
        client = AzureOpenAI(azure_endpoint=endpoint, api_key=os.environ.get("AZURE_OPENAI_API_KEY"),
                             api_version=os.environ.get("AZURE_OPENAI_API_VERSION") or "2024-10-21",
                             timeout=timeout, max_retries=1)
        return OpenAIEmbedder(client, model, dim, request_model=deployment)
    if os.environ.get("OPENAI_API_KEY", "").strip():
        from openai import OpenAI
        return OpenAIEmbedder(OpenAI(timeout=timeout, max_retries=1), model, dim)
    return None
