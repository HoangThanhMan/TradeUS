"""
Tests for the tools and the rule-based answer.

No network and no API key: downstream services are ``httpx.MockTransport`` stubs
and Qdrant runs in memory.
"""

import asyncio
import os
import sys
import unicodedata
from datetime import datetime, timezone

import httpx
import pytest
from qdrant_client import QdrantClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import clock, tools  # noqa: E402
from app.config import settings  # noqa: E402
from app.prompt import build_system_prompt  # noqa: E402
from app.qdrant_store import NewsChunk, ensure_collection, upsert_chunks  # noqa: E402
from app.rules import plan_tools, render_rule_based_answer  # noqa: E402
from app.tools import call_tool, normalise_symbol  # noqa: E402

NOW = datetime(2026, 12, 25, 7, 0, tzinfo=timezone.utc)


def run(coro):
    """Run a coroutine to completion."""
    return asyncio.run(coro)


def mock_client_factory(handler):
    """
    Build a replacement for httpx.AsyncClient backed by a mock transport.

    The real class is captured here, before monkeypatch swaps the name — calling
    ``httpx.AsyncClient`` from inside the replacement would otherwise recurse
    into itself.
    """
    real_async_client = httpx.AsyncClient

    class _Client:
        def __init__(self, *args, **kwargs):
            self._client = real_async_client(transport=httpx.MockTransport(handler))

        async def __aenter__(self):
            return self._client

        async def __aexit__(self, *exc):
            await self._client.aclose()

    return _Client


class TestSymbolNormalisation:
    """Whatever the model emits has to become a valid trading pair."""

    @pytest.mark.parametrize(
        "raw,expected",
        [
            ("BTCUSDT", "BTCUSDT"),
            ("btc", "BTCUSDT"),
            ("ETH-USD", "ETHUSDT"),
            ("sol/usdt", "SOLUSDT"),
            ("XRPUSD", "XRPUSDT"),
            (None, "BTCUSDT"),
            ("", "BTCUSDT"),
        ],
    )
    def test_normalises(self, raw, expected):
        """Common spellings all land on the platform's form."""
        assert normalise_symbol(raw) == expected


SNAPSHOT = {
    "symbol": "ETHUSDT",
    "interval": "1h",
    "as_of": "2026-12-25T09:00:00Z",
    "last_close": 2000.0,
    "change_24h_pct": -1.25,
    "high_24h": 2050.0,
    "low_24h": 1980.0,
    "rsi_14": 44.1,
    "volatility_24h_pct": 0.62,
    "candles": 199,
}


class TestGetMarketSnapshot:
    """Measured market data, and no numbers at all when there are none."""

    def test_returns_the_snapshot(self, monkeypatch):
        def handler(request):
            assert request.url.path == "/market/snapshot"
            assert request.url.params["symbol"] == "ETHUSDT"
            return httpx.Response(200, json=SNAPSHOT)

        monkeypatch.setattr(httpx, "AsyncClient", mock_client_factory(handler))

        assert run(tools.get_market_snapshot("eth")) == SNAPSHOT

    def test_unknown_symbol_returns_an_error_without_prices(self, monkeypatch):
        """A price field next to an error would invite the model to quote it."""

        def handler(request):
            return httpx.Response(404, json={"detail": "No candles for DOGEUSDT"})

        monkeypatch.setattr(httpx, "AsyncClient", mock_client_factory(handler))
        result = run(tools.get_market_snapshot("doge"))

        assert "DOGEUSDT" in result["error"]
        assert set(result) <= {"error", "symbol", "status"}

    def test_nested_detail_becomes_a_readable_message(self, monkeypatch):
        """A nested `detail` dict must not reach the user as a Python repr."""

        def handler(request):
            return httpx.Response(503, json={"detail": {"message": "Need 25 candles"}})

        monkeypatch.setattr(httpx, "AsyncClient", mock_client_factory(handler))

        assert run(tools.get_market_snapshot("BTCUSDT"))["error"] == "Need 25 candles"

    def test_unreachable_service_is_reported_not_raised(self, monkeypatch):
        """A dead service degrades the answer; it must not fail the request."""

        def handler(request):
            raise httpx.ConnectError("connection refused")

        monkeypatch.setattr(httpx, "AsyncClient", mock_client_factory(handler))

        assert "unreachable" in run(tools.get_market_snapshot("BTCUSDT"))["error"]


class TestGetSentimentSummary:
    """Sentiment is bucketed for the model, and 404 is not an error."""

    def test_buckets_the_score(self, monkeypatch):
        """A raw float means little to an LLM; the bucket is what it reasons on."""

        def handler(request):
            return httpx.Response(
                200,
                json={
                    "average_sentiment": 0.55,
                    "sample_count": 12,
                    "period_days": 7,
                },
            )

        monkeypatch.setattr(httpx, "AsyncClient", mock_client_factory(handler))
        result = run(tools.get_sentiment_summary("BTCUSDT"))

        assert result["sentiment_bucket"] == "bullish"
        assert result["sample_count"] == 12

    @pytest.mark.parametrize(
        "score,bucket", [(0.5, "bullish"), (0.0, "neutral"), (-0.5, "bearish")]
    )
    def test_bucket_thresholds_match_the_evals(self, monkeypatch, score, bucket):
        """Same +/-0.2 thresholds the sentiment evaluation used."""

        def handler(request):
            return httpx.Response(
                200,
                json={"average_sentiment": score, "sample_count": 5, "period_days": 7},
            )

        monkeypatch.setattr(httpx, "AsyncClient", mock_client_factory(handler))
        assert run(tools.get_sentiment_summary("BTCUSDT"))["sentiment_bucket"] == bucket

    def test_no_data_is_not_an_error(self, monkeypatch):
        """
        404 means "nothing collected in this window", which is information.

        Reporting it as an error would make the model apologise for a working
        system.
        """

        def handler(request):
            return httpx.Response(404, json={"detail": "No sentiment data found"})

        monkeypatch.setattr(httpx, "AsyncClient", mock_client_factory(handler))
        result = run(tools.get_sentiment_summary("BTCUSDT"))

        assert "error" not in result
        assert result["sample_count"] == 0

    def test_days_is_clamped_to_the_api_range(self, monkeypatch):
        """The upstream endpoint rejects anything outside 1-90."""
        seen = {}

        def handler(request):
            seen["days"] = request.url.params["days"]
            return httpx.Response(
                200, json={"average_sentiment": 0, "sample_count": 1, "period_days": 90}
            )

        monkeypatch.setattr(httpx, "AsyncClient", mock_client_factory(handler))
        run(tools.get_sentiment_summary("BTCUSDT", days=9999))

        assert seen["days"] == "90"


class TestSearchNews:
    """Retrieval through a real in-memory Qdrant."""

    @pytest.fixture
    def index(self, monkeypatch):
        """Two articles, and an embedder that puts every question next to the first."""

        class Embedder:
            async def embed_query(self, text):
                return [1.0, 0.1]

        client = QdrantClient(location=":memory:")
        ensure_collection(client, settings.qdrant_collection, 2)
        chunks = [
            NewsChunk("https://x.com/1", "ETF inflows", "Up.", "BTCUSDT", "2026-12-24", "yahoo"),
            NewsChunk("https://x.com/2", "Solana outage", "Down.", "SOLUSDT", "2026-12-23", "y"),
        ]
        upsert_chunks(client, settings.qdrant_collection, chunks, [[1.0, 0.0], [0.0, 1.0]])
        monkeypatch.setattr(tools, "_embedder", Embedder())
        monkeypatch.setattr(tools, "_qdrant_client", client)
        return client

    def test_returns_the_closest_articles_with_their_date_and_link(self, index):
        result = run(tools.search_news("etf", limit=1))

        assert result["count"] == 1
        article = result["results"][0]
        assert article["title"] == "ETF inflows"
        assert article["link"] == "https://x.com/1"
        assert article["published_at"] == "2026-12-24"

    def test_can_be_limited_to_recent_days(self, index, monkeypatch):
        """The two articles are 7 and 8 days old at this moment."""
        now = datetime(2026, 12, 30, 23, 0, tzinfo=timezone.utc)
        monkeypatch.setattr(clock, "utc_now", lambda: now)

        result = run(tools.search_news("etf", days=7))

        assert [a["title"] for a in result["results"]] == ["ETF inflows"]

    def test_the_newest_of_the_relevant_articles_come_first(self, index):
        """Similarity alone put month-old news on top of today's."""
        chunks = [
            NewsChunk("https://x.com/3", "ETF record", "Up.", "BTCUSDT", "2026-12-25", "y"),
            NewsChunk("https://x.com/4", "Burger chain", "Fries.", "BTCUSDT", "2026-12-26", "y"),
        ]
        vectors = [[0.97, 0.3], [0.7, 0.7]]
        upsert_chunks(index, settings.qdrant_collection, chunks, vectors)

        def titles(**options):
            return [a["title"] for a in run(tools.search_news("etf", **options))["results"]]

        assert titles(limit=2) == ["ETF inflows", "ETF record"]
        # The burger chain is the latest article, but not about ETFs.
        assert titles(limit=2, sort="newest") == ["ETF record", "ETF inflows"]

    def test_finds_an_article_filed_under_another_coin(self, index):
        """
        The feed of one coin carries news about others. Filtering by coin lost a
        third of the relevant articles, so the tool does not offer it.
        """
        declared = next(d for d in tools.TOOL_DECLARATIONS if d["name"] == "search_news")

        assert "symbol" not in declared["parameters"]["properties"]
        assert {a["title"] for a in run(tools.search_news("etf"))["results"]} == {
            "ETF inflows",
            "Solana outage",
        }

    def test_outside_text_is_cleaned(self, index):
        chunk = NewsChunk(
            "https://x.com/1", "ETF\u200b inflows", "Up.\x07", "BTCUSDT", "2026-12-24", "yahoo"
        )
        upsert_chunks(index, settings.qdrant_collection, [chunk], [[1.0, 0.0]])

        article = run(tools.search_news("etf", limit=1))["results"][0]

        assert (article["title"], article["summary"]) == ("ETF inflows", "Up.")

    def test_only_articles_with_a_web_link(self, index):
        chunk = NewsChunk("javascript:alert(1)", "Click", "Me.", "BTCUSDT", "2026-12-24", "y")
        upsert_chunks(index, settings.qdrant_collection, [chunk], [[1.0, 0.1]])

        result = run(tools.search_news("etf"))

        assert "Click" not in [a["title"] for a in result["results"]]

    def test_a_missing_index_is_reported(self, index):
        index.delete_collection(settings.qdrant_collection)

        assert "not been indexed yet" in run(tools.search_news("etf"))["error"]

    def test_a_failed_embedding_is_reported_without_its_text(self, index, monkeypatch):
        """Google repeats the API key in some error texts."""

        class Embedder:
            async def embed_query(self, text):
                raise RuntimeError("key AIzaSECRET rejected")

        monkeypatch.setattr(tools, "_embedder", Embedder())
        result = run(tools.search_news("etf"))

        assert result == {"error": "news search unavailable: RuntimeError", "results": []}


class TestCallTool:
    """Dispatch has to tolerate everything a language model might emit."""

    def test_unknown_tool_name(self):
        """Hallucinated tool names come back as an error, not an exception."""
        assert "unknown tool" in run(call_tool("nope", {}))["error"]

    def test_bad_arguments(self):
        """Wrong kwargs are the model's mistake, not a crash."""
        result = run(call_tool("get_market_snapshot", {"not_a_param": 1}))
        assert "invalid arguments" in result["error"]

    def test_a_hanging_tool_is_cut_off(self, monkeypatch):
        """One stuck service must not use up the time for the whole answer."""

        async def hang(symbol):
            await asyncio.sleep(5)

        monkeypatch.setitem(tools.TOOL_REGISTRY, "get_market_snapshot", hang)
        monkeypatch.setattr(settings, "tool_timeout", 0.05)

        result = run(call_tool("get_market_snapshot", {"symbol": "BTCUSDT"}))

        assert "took too long" in result["error"]

    def test_every_declared_tool_is_registered(self):
        """A declaration with no implementation would fail only at runtime."""
        declared = {tool["name"] for tool in tools.TOOL_DECLARATIONS}
        assert declared == set(tools.TOOL_REGISTRY)

    def test_the_prompt_names_exactly_the_available_tools(self):
        """A tool the prompt mentions but nobody registered is a dead end."""
        for name in tools.TOOL_REGISTRY:
            assert name in build_system_prompt("BTCUSDT", None, NOW)
        assert "get_prediction" not in build_system_prompt("BTCUSDT", None, NOW)

    def test_system_prompt_names_the_pairs_with_data(self):
        """Asked for SOL with a BTC chart open, the agent used to say it only had BTC."""
        for coin in ("BTC", "ETH", "BNB", "SOL", "XRP"):
            assert coin in build_system_prompt("BTCUSDT", None, NOW)

    def test_system_prompt_describes_the_open_chart(self):
        assert "ETHUSDT chart open, at $1,574.10." in build_system_prompt("ETHUSDT", 1574.1, NOW)
        assert "ETHUSDT chart open." in build_system_prompt("ETHUSDT", None, NOW)

    def test_system_prompt_says_what_day_it_is(self):
        """Without it, news of last month was told as if it had just happened."""
        prompt = build_system_prompt("BTCUSDT", None, NOW)
        assert "It is Friday, 25 December 2026, 07:00 UTC." in prompt

    def test_the_model_forecast_is_not_a_tool(self):
        """The LSTM barely beats a coin flip, so the agent must not quote it."""
        assert "get_prediction" not in tools.TOOL_REGISTRY


class TestPlanner:
    """The rule-based planner picks tools from the question."""

    def test_news_search_always_runs(self):
        """It is the grounding tool; every answer benefits from real articles."""
        for message in ["hello", "what is a moving average", "should I buy?"]:
            assert "search_news" in {
                call["name"] for call in plan_tools(message, "BTCUSDT")
            }

    def test_sentiment_question_triggers_sentiment(self):
        """An explicit mood question routes to the sentiment tool."""
        names = {c["name"] for c in plan_tools("what's the sentiment?", "BTCUSDT")}
        assert "get_sentiment_summary" in names

    def test_decision_question_triggers_the_snapshot(self):
        """
        "Is now a good time" is a market question with no market words.

        This phrasing is the flagship demo question, and an earlier version of
        the planner missed it entirely.
        """
        names = {
            c["name"]
            for c in plan_tools("is now a good time to look at it?", "ETHUSDT")
        }
        assert "get_market_snapshot" in names

    @pytest.mark.parametrize(
        ("message", "tool"),
        [
            ("Giá BTC hôm nay thế nào?", "get_market_snapshot"),
            ("Có nên mua lúc này không?", "get_market_snapshot"),
            ("Tâm lý thị trường ra sao?", "get_sentiment_summary"),
            # The same question typed on macOS, where accents are separate characters
            (unicodedata.normalize("NFD", "Tâm lý thị trường ra sao?"), "get_sentiment_summary"),
        ],
    )
    def test_vietnamese_questions(self, message, tool):
        assert tool in {call["name"] for call in plan_tools(message, "BTCUSDT")}

    def test_the_news_query_names_the_coin(self):
        """The question often does not: "any news?" next to the ETH chart."""
        [news] = plan_tools("any news?", "ETHUSDT")
        assert news["args"] == {"query": "ETH any news?"}

    def test_combined_question_fires_all_three(self):
        """The Sprint 3 demo question must exercise every tool."""
        names = {
            c["name"]
            for c in plan_tools(
                "What's the sentiment on ETH right now and is now a good "
                "time to look at it?",
                "ETHUSDT",
            )
        }
        assert names == {
            "get_market_snapshot",
            "get_sentiment_summary",
            "search_news",
        }


class TestAnswerRendering:
    """The templated answer must read cleanly and never invent data."""

    def test_cites_retrieved_headlines_verbatim(self):
        """Grounding means quoting what retrieval returned."""
        text = render_rule_based_answer(
            "BTCUSDT",
            {
                "search_news": {
                    "articles": [
                        {
                            "n": 1,
                            "title": "Fidelity to Launch a Stablecoin",
                            "published_at": "2026-11-24T09:00:00",
                        },
                    ]
                }
            },
        )

        assert "Fidelity to Launch a Stablecoin (2026-11-24) [1]" in text

    def test_failed_tool_is_reported_readably(self):
        """No Python reprs in front of the user."""
        text = render_rule_based_answer(
            "BTCUSDT", {"get_market_snapshot": {"error": "Need 25 candles, have 0"}}
        )

        assert "Need 25 candles, have 0" in text
        assert "{" not in text.split("Generated without")[0]

    def test_snapshot_is_rendered_with_its_time_and_without_a_signal(self):
        """Figures from closed candles need their timestamp to be honest."""
        text = render_rule_based_answer("ETHUSDT", {"get_market_snapshot": SNAPSHOT})

        assert "$2,000.00" in text
        assert "-1.25%" in text
        assert "2026-12-25T09:00:00Z" in text
        assert not {"BUY", "SELL", "HOLD"} & set(text.split())

    def test_declares_that_no_llm_was_used(self):
        """The fallback must never be mistaken for a model-written answer."""
        text = render_rule_based_answer("BTCUSDT", {})
        assert "without an LLM" in text
