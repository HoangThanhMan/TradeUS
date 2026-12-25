"""
The loop that keeps the news index up to date while the service runs.

MongoDB is replaced by a list of articles; the vector store is the real one in
embedded mode.
"""

import asyncio
import threading
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app import clock, ingest, tools
from app.config import settings
from app.health import readiness_check
from app.ingest import NewsIndexer, ingest_once
from app.main import app
from app.qdrant_store import NewsChunk, build_client

NOW = datetime(2026, 12, 25, 7, 0, tzinfo=timezone.utc)


def article(number):
    return NewsChunk(
        f"https://x.com/{number}", f"Story {number}", "Text.", "BTCUSDT", "2026-12-24", "yahoo"
    )


class CountingEmbedder:
    """Counts the articles it embeds: every one of them costs quota."""

    def __init__(self):
        self.embedded = 0

    async def embed_documents(self, texts):
        self.embedded += len(texts)
        return [[1.0, 0.0] for _ in texts]


@pytest.fixture
def embedder(monkeypatch, tmp_path):
    """The service's own clients, on an empty embedded store."""
    embedder = CountingEmbedder()
    client = build_client(path=str(tmp_path / "q"))
    monkeypatch.setattr(tools, "_embedder", embedder)
    monkeypatch.setattr(tools, "_qdrant_client", client)
    yield embedder
    client.close()


@pytest.fixture
def articles(monkeypatch):
    """What MongoDB holds; tests append to it."""
    articles = [article(1), article(2)]
    monkeypatch.setattr(ingest, "load_articles", lambda *args: list(articles))
    return articles


class TestIngestOnce:
    """One pass reads everything and embeds only what is new."""

    def test_the_first_pass_creates_the_collection(self, embedder, articles):
        counts = asyncio.run(ingest_once())

        assert counts == {"articles": 2, "embedded": 2, "skipped": 0}
        assert tools.qdrant().count(settings.qdrant_collection).count == 2

    def test_a_second_pass_embeds_only_new_articles(self, embedder, articles):
        asyncio.run(ingest_once())
        articles.append(article(3))

        counts = asyncio.run(ingest_once())

        assert counts == {"articles": 3, "embedded": 1, "skipped": 2}
        assert embedder.embedded == 3

    def test_nothing_collected_yet_is_not_an_error(self, embedder, articles):
        articles.clear()

        assert asyncio.run(ingest_once()) == {"articles": 0, "embedded": 0, "skipped": 0}


def run_until(indexer, passes, wanted):
    """Let the indexer run until ``passes`` has ``wanted`` entries."""

    async def watch():
        task = asyncio.create_task(indexer.run())
        async with asyncio.timeout(5):
            while len(passes) < wanted:
                await asyncio.sleep(0)
        task.cancel()

    asyncio.run(watch())


class TestNewsIndexer:
    """Repeats a pass for as long as the service lives."""

    @pytest.fixture(autouse=True)
    def frozen_clock(self, monkeypatch):
        monkeypatch.setattr(clock, "utc_now", lambda: NOW)

    def test_passes_never_overlap(self):
        """Two at once would embed the same articles twice."""
        running, passes = [], []

        async def slow_pass():
            running.append(1)
            passes.append(len(running))
            await asyncio.sleep(0.01)
            running.pop()
            return {"articles": 1}

        run_until(NewsIndexer(slow_pass, interval_seconds=0), passes, 3)

        assert passes[:3] == [1, 1, 1]

    def test_a_failed_pass_is_tried_again(self):
        passes = []

        async def broken_once():
            passes.append(1)
            if len(passes) == 1:
                raise RuntimeError("key AIzaSECRET rejected")
            return {"articles": 7}

        indexer = NewsIndexer(broken_once, interval_seconds=0)
        run_until(indexer, passes, 3)

        assert indexer.status() == {
            "status": "healthy",
            "last_success": NOW.isoformat(),
            "articles": 7,
        }

    def test_a_failure_is_reported_without_its_text(self, caplog):
        """Google repeats the API key in some error texts."""
        passes = []

        async def broken():
            passes.append(1)
            raise RuntimeError("key AIzaSECRET rejected")

        indexer = NewsIndexer(broken, interval_seconds=0)
        run_until(indexer, passes, 2)

        assert indexer.status()["status"] == "failing"
        assert indexer.status()["error"] == "RuntimeError"
        assert "AIzaSECRET" not in caplog.text


class TestHealth:
    """Old news is worth knowing about before a user notices."""

    @pytest.fixture
    def health(self, monkeypatch, tmp_path):
        async def probe(url, path):
            return "healthy"

        client = build_client(path=str(tmp_path))
        monkeypatch.setattr("app.health._check_http_service", probe)
        monkeypatch.setattr("app.health.qdrant", lambda: client)
        yield lambda: TestClient(app).get("/health").json()["checks"]["news_index"]
        del app.state.indexer

    def test_reports_the_last_pass(self, health):
        app.state.indexer = NewsIndexer(ingest_once, interval_seconds=300)

        assert health() == {"status": "starting", "last_success": None, "articles": 0}

    def test_a_hanging_index_does_not_hold_up_the_chat(self, monkeypatch):
        """Every answer streams through the same event loop."""
        released, in_time = threading.Event(), []

        class Hanging:
            def collection_exists(self, _name):
                in_time.append(released.wait(2))
                return False

        async def release_while_checking():
            check = asyncio.create_task(readiness_check())
            await asyncio.sleep(0.05)
            released.set()
            return await check

        monkeypatch.setattr("app.health.qdrant", Hanging)

        assert asyncio.run(release_while_checking())["qdrant"] == "empty"
        assert in_time == [True]

    def test_can_be_switched_off(self, health):
        app.state.indexer = None

        assert health() == {"status": "off"}
