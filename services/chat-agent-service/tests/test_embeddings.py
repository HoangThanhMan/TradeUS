"""
Embeddings, tested with the real SDK against a fake transport.

The free tier counts texts per minute, and the news index shares that quota with
every question a user asks.
"""

import asyncio
import json

import httpx
import pytest

from app import embeddings
from app.config import settings
from app.embeddings import GeminiEmbedder, build_embedder


@pytest.fixture
def gemini(monkeypatch):
    """An embedder whose responses come from a queue, and the requests it sent."""

    class Gemini:
        def __init__(self):
            self.failures = []
            self.requests = []
            self.waits = []
            self.embedder = GeminiEmbedder(
                "test-key",
                "models/gemini-embedding-001",
                httpx_client=httpx.AsyncClient(transport=httpx.MockTransport(self.handle)),
            )

        def handle(self, request):
            body = json.loads(request.content)
            self.requests.append(body)
            if self.failures:
                return httpx.Response(self.failures.pop(0), json={"error": {"code": 0}})
            vectors = [{"values": [float(i), 1.0]} for i, _ in enumerate(body["requests"])]
            return httpx.Response(200, json={"embeddings": vectors})

    state = Gemini()
    real_sleep = asyncio.sleep

    async def sleep(seconds):
        state.waits.append(seconds)
        await real_sleep(0)

    monkeypatch.setattr(asyncio, "sleep", sleep)
    return state


def test_articles_share_one_request(gemini):
    vectors = asyncio.run(gemini.embedder.embed_documents(["a", "b", "c"]))

    assert vectors == [[0.0, 1.0], [1.0, 1.0], [2.0, 1.0]]
    assert len(gemini.requests) == 1
    parts = [r["content"]["parts"][0]["text"] for r in gemini.requests[0]["requests"]]
    assert parts == ["a", "b", "c"]
    assert {r["taskType"] for r in gemini.requests[0]["requests"]} == {"RETRIEVAL_DOCUMENT"}


def test_a_question_is_embedded_as_a_question(gemini):
    assert asyncio.run(gemini.embedder.embed_query("etf inflows")) == [0.0, 1.0]
    assert gemini.requests[0]["requests"][0]["taskType"] == "RETRIEVAL_QUERY"


def test_a_backlog_leaves_quota_for_questions(gemini, monkeypatch):
    """100 texts a minute are allowed; indexing uses at most 80 of them."""
    clock = iter([1000.0, 1002.0])
    monkeypatch.setattr(embeddings, "_now", lambda: next(clock))

    async def two_batches():
        await gemini.embedder.embed_documents(["text"] * 16)
        await gemini.embedder.embed_documents(["text"] * 16)

    asyncio.run(two_batches())

    # 16 texts at 80 a minute take 12 seconds, of which 2 have passed.
    assert gemini.waits == [0, 10.0]


def test_a_rate_limit_is_waited_out(gemini):
    gemini.failures = [429, 503]

    assert len(asyncio.run(gemini.embedder.embed_documents(["a"]))) == 1
    assert len(gemini.requests) == 3


def test_gemini_never_turns_into_another_model(monkeypatch):
    """Vectors of two models cannot be compared, so a fallback would find noise."""
    monkeypatch.setattr(settings, "embedding_backend", "gemini")
    monkeypatch.setattr(settings, "gemini_api_key", "")

    with pytest.raises(ValueError, match="GEMINI_API_KEY"):
        build_embedder()
