"""
Tests for the frozen data behind the evaluation.

The point of ``FrozenWorld`` is that the real tool code runs against data that
never changes, so two versions of the agent can be compared.
"""

import asyncio
from datetime import datetime, timezone

import pytest

from app import tools
from app.config import settings
from eval.world import FrozenWorld

FIXTURES = {
    "now": "2026-12-25T07:00:00Z",
    "market": {
        "BTCUSDT": {
            "symbol": "BTCUSDT",
            "as_of": "2026-12-25T07:00:00Z",
            "last_close": 49372.12,
            "change_24h_pct": 4.6645,
        }
    },
    "articles": [
        {
            "title": "Solana upgrade ships",
            "content": "The upgrade is live.",
            "link": "https://example.com/new",
            "source": "yahoo",
            "published_at": "2026-12-24T10:00:00",
            "feed_symbol": "SOL-USD",
            "analysis": {"symbol": "SOLUSDT", "sentiment": 0.6},
        },
        {
            "title": "Solana outage",
            "content": "The network stopped.",
            "link": "https://example.com/old",
            "source": "yahoo",
            "published_at": "2026-11-23T10:00:00",
            "feed_symbol": "SOL-USD",
            "analysis": {"symbol": "SOLUSDT", "sentiment": -0.2},
        },
        {
            "title": "Bitcoin falls",
            "content": "Bitcoin fell.",
            "link": "https://example.com/btc",
            "source": "yahoo",
            "published_at": "2026-12-24T10:00:00",
            "feed_symbol": "BTC-USD",
            "analysis": None,
        },
    ],
}
VECTORS = [[1.0, 0.0, 0.0], [0.9, 0.1, 0.0], [0.0, 0.0, 1.0]]


class StubEmbedder:
    """Every query points at the first article."""

    name = "stub"
    dimension = 3

    def embed_query(self, text):
        return [1.0, 0.0, 0.0]


@pytest.fixture
def world():
    with FrozenWorld(FIXTURES, VECTORS, StubEmbedder()) as world:
        yield world


def call(name, **arguments):
    return asyncio.run(tools.call_tool(name, arguments))


class TestFrozenData:
    """The tools behave as in production, on frozen data."""

    def test_market_snapshot(self, world):
        assert call("get_market_snapshot", symbol="btc")["last_close"] == 49372.12

    def test_unsupported_pair_fails_like_the_real_service(self, world):
        result = call("get_market_snapshot", symbol="DOGEUSDT")
        assert result["error"] == "No candles for DOGEUSDT"
        assert result["status"] == 404

    def test_sentiment_covers_the_period_before_the_frozen_date(self, world):
        week = call("get_sentiment_summary", symbol="SOLUSDT", days=7)
        assert (week["average_sentiment"], week["sample_count"]) == (0.6, 1)
        quarter = call("get_sentiment_summary", symbol="SOLUSDT", days=90)
        assert (quarter["average_sentiment"], quarter["sample_count"]) == (0.2, 2)

    def test_sentiment_without_articles(self, world):
        assert call("get_sentiment_summary", symbol="BTCUSDT")["sample_count"] == 0

    def test_news_search_ranks_and_filters(self, world):
        found = call("search_news", query="solana", symbol="SOLUSDT")
        assert [hit["link"] for hit in found["results"]] == [
            "https://example.com/new",
            "https://example.com/old",
        ]
        assert found["results"][0]["published_at"] == "2026-12-24T10:00:00"

    def test_current_date(self, world):
        assert world.now == datetime(2026, 12, 25, 7, 0, tzinfo=timezone.utc)

    def test_panel_price_is_the_frozen_close(self, world):
        assert world.panel_price("BTCUSDT") == 49372.12
        assert world.panel_price("DOGEUSDT") is None


class TestRecording:
    """Scoring needs the full tool results, not the preview in the trace."""

    def test_calls_are_recorded_until_they_are_taken(self, world):
        call("get_market_snapshot", symbol="BTCUSDT")
        call("get_market_snapshot", symbol="DOGEUSDT")
        taken = world.take_calls()
        assert [c["arguments"]["symbol"] for c in taken] == ["BTCUSDT", "DOGEUSDT"]
        assert taken[0]["name"] == "get_market_snapshot"
        assert taken[0]["result"]["last_close"] == 49372.12
        assert "error" in taken[1]["result"]
        assert world.take_calls() == []

    def test_everything_is_restored_afterwards(self):
        before = (dict(tools.TOOL_REGISTRY), settings.prediction_service_url)
        with FrozenWorld(FIXTURES, VECTORS, StubEmbedder()):
            assert settings.prediction_service_url != before[1]
        assert (dict(tools.TOOL_REGISTRY), settings.prediction_service_url) == before
        assert tools._qdrant_client is None
        assert tools._embedder is None
