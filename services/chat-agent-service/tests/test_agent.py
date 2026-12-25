"""
Tests for the tools, the agent loop and the SSE contract.

No network, no API key, no model download: downstream services are stubbed with
``httpx.MockTransport`` and the tool registry is patched where the loop itself is
under test.

The SSE tests matter most. ``apps/web/src/components/page/ChatbotPanel.tsx``
parses this stream by hand, so the wire format is a real contract with a real
consumer — if these break, the chat panel silently renders nothing.
"""

import asyncio
import json
import os
import sys

import httpx
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import tools  # noqa: E402
from app.agent import (  # noqa: E402
    SYSTEM_PROMPT,
    AgentTrace,
    answer,
    plan_tools,
    render_rule_based_answer,
    stream_answer,
)
from app.tools import call_tool, normalise_symbol  # noqa: E402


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


class TestCallTool:
    """Dispatch has to tolerate everything a language model might emit."""

    def test_unknown_tool_name(self):
        """Hallucinated tool names come back as an error, not an exception."""
        assert "unknown tool" in run(call_tool("nope", {}))["error"]

    def test_bad_arguments(self):
        """Wrong kwargs are the model's mistake, not a crash."""
        result = run(call_tool("get_market_snapshot", {"not_a_param": 1}))
        assert "invalid arguments" in result["error"]

    def test_every_declared_tool_is_registered(self):
        """A declaration with no implementation would fail only at runtime."""
        declared = {tool["name"] for tool in tools.TOOL_DECLARATIONS}
        assert declared == set(tools.TOOL_REGISTRY)

    def test_the_prompt_names_exactly_the_available_tools(self):
        """A tool the prompt mentions but nobody registered is a dead end."""
        for name in tools.TOOL_REGISTRY:
            assert name in SYSTEM_PROMPT
        assert "get_prediction" not in SYSTEM_PROMPT

    def test_the_model_forecast_is_not_a_tool(self):
        """The LSTM does not beat chance, so the agent must not quote it."""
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
                    "results": [
                        {"title": "Fidelity to Launch a Stablecoin"},
                        {"title": "Bitcoin holds $84,000"},
                    ]
                }
            },
        )

        assert "Fidelity to Launch a Stablecoin" in text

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


class TestAgentLoop:
    """End-to-end through answer(), with tools stubbed."""

    @pytest.fixture
    def stub_tools(self, monkeypatch):
        """Replace the registry with recording stubs."""
        called = []

        async def snapshot(symbol):
            called.append("get_market_snapshot")
            return {**SNAPSHOT, "symbol": symbol}

        async def sentiment(symbol, days=7):
            called.append("get_sentiment_summary")
            return {"symbol": symbol, "sample_count": 9, "period_days": 7,
                    "average_sentiment": 0.4, "sentiment_bucket": "bullish"}

        async def news(query, symbol=None, limit=5):
            called.append("search_news")
            return {"results": [{"title": "A Real Headline", "link": "https://x"}]}

        monkeypatch.setitem(tools.TOOL_REGISTRY, "get_market_snapshot", snapshot)
        monkeypatch.setitem(tools.TOOL_REGISTRY, "get_sentiment_summary", sentiment)
        monkeypatch.setitem(tools.TOOL_REGISTRY, "search_news", news)
        return called

    def test_records_every_tool_call_in_the_trace(self, stub_tools, monkeypatch):
        """The trace is how "did it call the tool?" gets answered."""
        from app.config import settings

        monkeypatch.setattr(settings, "agent_backend", "rules")

        text, trace = run(
            answer("What's the sentiment and is now a good time?", "ETHUSDT")
        )

        assert set(stub_tools) == {
            "get_market_snapshot",
            "get_sentiment_summary",
            "search_news",
        }
        assert {t["name"] for t in trace.as_dict()["tools"]} == set(stub_tools)
        assert "A Real Headline" in text

    def test_falls_back_when_gemini_is_unavailable(self, stub_tools, monkeypatch):
        """A broken LLM must degrade to the rule-based path, not 500."""
        from app.config import settings

        monkeypatch.setattr(settings, "agent_backend", "gemini")
        monkeypatch.setattr(settings, "gemini_api_key", "a-key")

        async def explode(*args, **kwargs):
            raise RuntimeError("403 CONSUMER_SUSPENDED")

        monkeypatch.setattr("app.agent.run_gemini_agent", explode)

        text, trace = run(answer("what is the sentiment?", "BTCUSDT"))

        assert trace.backend == "rules"
        assert "CONSUMER_SUSPENDED" in (trace.error or "")
        assert text

    def test_falls_back_when_gemini_is_too_slow(self, stub_tools, monkeypatch):
        """A slow LLM must hit the budget and degrade before the proxy gives up."""
        from app.config import settings

        monkeypatch.setattr(settings, "agent_backend", "gemini")
        monkeypatch.setattr(settings, "gemini_api_key", "a-key")
        monkeypatch.setattr(settings, "gemini_timeout_seconds", 0.05)

        async def hang(*args, **kwargs):
            await asyncio.sleep(5)
            return "never returned"

        monkeypatch.setattr("app.agent.run_gemini_agent", hang)

        text, trace = run(answer("what is the sentiment?", "BTCUSDT"))

        assert trace.backend == "rules"
        assert "timeout" in (trace.error or "")
        assert "A Real Headline" in text


class TestSSEContract:
    """The wire format ChatbotPanel.tsx parses by hand."""

    @pytest.fixture
    def stub_answer(self, monkeypatch):
        """Pin the answer text so the stream can be asserted exactly."""

        async def fake_answer(message, symbol="BTCUSDT", current_price=None):
            trace = AgentTrace(backend="rules", rounds=1)
            return "Hello there, market friend.", trace

        monkeypatch.setattr("app.agent.answer", fake_answer)
        monkeypatch.setattr("app.config.settings.stream_delay_ms", 0)

    def collect(self, **kwargs):
        """Drain stream_answer into a list of lines."""

        async def drain():
            return [chunk async for chunk in stream_answer("q", **kwargs)]

        return run(drain())

    def test_terminates_with_done(self, stub_answer):
        """ChatbotPanel stops reading on [DONE]; without it the panel hangs."""
        assert self.collect()[-1] == "data: [DONE]\n\n"

    def test_every_line_is_a_data_frame(self, stub_answer):
        """Anything else in the stream would break the client's line parser."""
        assert all(chunk.startswith("data: ") for chunk in self.collect())
        assert all(chunk.endswith("\n\n") for chunk in self.collect())

    def test_chunks_reassemble_to_the_exact_answer(self, stub_answer):
        """The client concatenates chunks; whitespace must survive the split."""
        text = ""
        for chunk in self.collect():
            payload = chunk[6:].strip()
            if payload == "[DONE]":
                break
            parsed = json.loads(payload)
            text += parsed.get("text", "")

        assert text == "Hello there, market friend."

    def test_emits_a_trace_event_before_done(self, stub_answer):
        """Additive: the existing client ignores frames with no `text` key."""
        chunks = self.collect()
        trace_frames = [
            json.loads(c[6:].strip())
            for c in chunks
            if c[6:].strip() != "[DONE]" and "trace" in c
        ]

        assert len(trace_frames) == 1
        assert trace_frames[0]["trace"]["backend"] == "rules"

    def test_stream_still_terminates_when_the_agent_explodes(self, monkeypatch):
        """
        An unhandled failure must still close the stream.

        Otherwise the browser waits on an open socket forever and the panel
        shows a spinner with no error.
        """

        async def explode(*args, **kwargs):
            raise RuntimeError("catastrophe")

        monkeypatch.setattr("app.agent.answer", explode)
        monkeypatch.setattr("app.config.settings.stream_delay_ms", 0)

        chunks = self.collect()

        assert chunks[-1] == "data: [DONE]\n\n"
        assert "could not complete" in chunks[0]
