"""
Embedding providers for the news index, selected by ``EMBEDDING_BACKEND``.

``gemini``
    Google's embedding API.

``local``
    A small sentence encoder on CPU: no API key, but it needs the packages in
    ``requirements-local.txt``.

The two produce different vectors, so articles and questions must use the same
one. There is no automatic fallback between them.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Protocol

import httpx
from google import genai
from google.genai import types

from app.config import settings

logger = logging.getLogger(__name__)

# The free tier allows 100 texts a minute; the rest is left for questions.
DOCUMENTS_PER_MINUTE = 80

_now = time.monotonic  # replaced in tests


class Embedder(Protocol):
    """What indexing and search need."""

    name: str

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """Embed one batch of articles for storage."""
        ...

    async def embed_query(self, text: str) -> list[float]:
        """Embed one search query."""
        ...


class GeminiEmbedder:
    """Embeddings from Google's API."""

    def __init__(
        self,
        api_key: str,
        model: str,
        *,
        httpx_client: httpx.AsyncClient | None = None,
    ) -> None:
        if not api_key:
            raise ValueError("EMBEDDING_BACKEND=gemini requires GEMINI_API_KEY")
        self._client = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(httpx_async_client=httpx_client),
        )
        self._model = model
        self._next_batch_at = 0.0
        self.name = f"gemini:{model}"

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """Embed one batch, waiting while earlier batches use up the minute."""
        now = _now()
        start = max(now, self._next_batch_at)
        self._next_batch_at = start + len(texts) * 60 / DOCUMENTS_PER_MINUTE
        await asyncio.sleep(start - now)
        # Nobody is waiting for an article, so sit out a busy minute.
        return await self._embed(texts, "RETRIEVAL_DOCUMENT", attempts=6)

    async def embed_query(self, text: str) -> list[float]:
        """Embed a question; a user is waiting, so give up early."""
        return (await self._embed([text], "RETRIEVAL_QUERY", attempts=2))[0]

    async def _embed(
        self, texts: list[str], task_type: str, *, attempts: int
    ) -> list[list[float]]:
        response = await self._client.aio.models.embed_content(
            model=self._model,
            contents=texts,
            config=types.EmbedContentConfig(
                task_type=task_type,
                http_options=types.HttpOptions(
                    timeout=10_000,
                    retry_options=types.HttpRetryOptions(attempts=attempts, initial_delay=2.0),
                ),
            ),
        )
        return [embedding.values for embedding in response.embeddings]


class LocalEmbedder:
    """
    Mean-pooled, normalised sentence embeddings from a small local encoder.

    This is what sentence-transformers computes for the same checkpoint, without
    the extra dependency.
    """

    def __init__(self, model_name: str) -> None:
        import torch
        from transformers import AutoModel, AutoTokenizer

        logger.info("Loading local embedding model: %s", model_name)
        self._torch = torch
        self._tokenizer = AutoTokenizer.from_pretrained(model_name)
        self._model = AutoModel.from_pretrained(model_name)
        self._model.eval()
        self.name = f"local:{model_name}"

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """Embed one batch of articles."""
        return await asyncio.to_thread(self._encode, texts)

    async def embed_query(self, text: str) -> list[float]:
        """Embed one search query."""
        return (await asyncio.to_thread(self._encode, [text]))[0]

    def _encode(self, texts: list[str]) -> list[list[float]]:
        torch = self._torch
        encoded = self._tokenizer(
            texts, padding=True, truncation=True, max_length=512, return_tensors="pt"
        )
        with torch.no_grad():
            hidden = self._model(**encoded).last_hidden_state

        mask = encoded["attention_mask"].unsqueeze(-1).to(hidden.dtype)
        pooled = (hidden * mask).sum(dim=1) / mask.sum(dim=1).clamp(min=1e-9)
        return torch.nn.functional.normalize(pooled, p=2, dim=1).cpu().tolist()


def build_embedder(backend: str | None = None) -> Embedder:
    """Create the embedder named by ``backend`` or by ``EMBEDDING_BACKEND``."""
    if (backend or settings.embedding_backend) == "local":
        return LocalEmbedder(settings.local_embedding_model)
    return GeminiEmbedder(settings.gemini_api_key, settings.gemini_embedding_model)
