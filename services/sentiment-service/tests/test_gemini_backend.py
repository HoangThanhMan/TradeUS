"""
Gemini scores articles or nobody does.

A failed call used to be replaced by a keyword score with a random component,
stored next to real scores and averaged with them. These tests run the real SDK
against a fake transport and the real queries against an in-memory MongoDB.
"""

import asyncio
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient
from google import genai
from google.genai import types
from mongomock_motor import AsyncMongoMockClient

from app.config import settings
from app.database import Database
from app.main import app
from app.models.schemas import CollectionResult, DataSourceType, NewsInput
from app.routes import sentiment_routes
from app.scheduler.collector_scheduler import CollectorScheduler
from app.services import gemini_client, pending_analysis
from app.services.gemini_client import (
    InvalidSentimentOutput,
    SentimentUnavailable,
    analyze_with_gemini,
)
from app.services.sentiment_service import SentimentService
from scripts.rescore_mock import rescore

NOW = datetime.now(timezone.utc).replace(microsecond=0)
GOOD = {
    "symbol": "ETHUSDT",
    "sentiment": 0.6,
    "emotion": "Optimism",
    "reason": "Inflows rose.",
}


def reply(payload, status=200):
    """A Gemini HTTP response whose text is ``payload``."""
    if status != 200:
        return httpx.Response(status, json=payload)
    text = payload if isinstance(payload, str) else json.dumps(payload)
    return httpx.Response(
        200,
        json={
            "candidates": [{"content": {"role": "model", "parts": [{"text": text}]}}],
            "usageMetadata": {"promptTokenCount": 120, "candidatesTokenCount": 30},
        },
    )


@pytest.fixture
def gemini(monkeypatch):
    """Queue Gemini responses; returns the requests that were sent."""
    state = {"responses": [], "requests": []}

    def handler(request):
        state["requests"].append(json.loads(request.content))
        queue = state["responses"]
        response = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(response, Exception):
            raise response
        return response

    client = genai.Client(
        api_key="test-key",
        http_options=types.HttpOptions(
            httpx_async_client=httpx.AsyncClient(transport=httpx.MockTransport(handler))
        ),
    )
    monkeypatch.setattr(gemini_client, "_client", client)
    monkeypatch.setattr(settings, "gemini_api_key", "test-key")
    monkeypatch.setattr(settings, "gemini_min_interval_seconds", 0.0)
    monkeypatch.setattr(settings, "use_mock_llm", False)
    monkeypatch.setattr(settings, "sentiment_backend", "gemini")
    monkeypatch.setattr(settings, "enable_rabbitmq", False)
    return state


@pytest.fixture
def db(monkeypatch):
    """An in-memory MongoDB behind every repository."""
    database = AsyncMongoMockClient()["test"]
    monkeypatch.setattr(Database, "get_collection", lambda name: database[name])
    monkeypatch.setattr(sentiment_routes, "_service", None)
    return database


def news(title="Ethereum ETF inflows rise", **changes):
    """An article as the API receives it."""
    return NewsInput(
        **{
            "title": title,
            "content": "Spot ETF inflows rose for a third week.",
            "link": "https://example.com/a",
            "published_date": NOW,
            **changes,
        }
    )


def collected(title, age_hours=1, **changes):
    """An article as the collectors store it."""
    return {
        "source": "yahoo",
        "title": title,
        "content": "The article body.",
        "link": f"https://example.com/{title}",
        "published_at": NOW - timedelta(hours=age_hours),
        "collected_at": NOW - timedelta(hours=age_hours),
        "analyzed": False,
        "metadata": {"symbol": "ETH-USD"},
        **changes,
    }


def score(backend, value, age_days=0, **changes):
    """A stored sentiment record."""
    record = {
        "title": "t",
        "published": NOW - timedelta(days=age_days),
        "link": "https://example.com/a",
        "content": "c",
        "symbol": "ETHUSDT",
        "sentiment": value,
        "reason": "r",
        "emotion": "Optimism",
        "backend": backend,
        "created_at": NOW,
        **changes,
    }
    return record


class TestGeminiClient:
    """One call to Gemini, validated."""

    def test_returns_the_output_and_the_token_count(self, gemini):
        gemini["responses"] = [reply(GOOD)]

        output, usage = asyncio.run(analyze_with_gemini("prompt"))

        assert (output.symbol, output.sentiment) == ("ETHUSDT", 0.6)
        assert usage == {"input_tokens": 120, "output_tokens": 30}
        config = gemini["requests"][0]["generationConfig"]
        assert config["responseMimeType"] == "application/json"
        assert config["temperature"] == 0
        assert "sentiment" in json.dumps(config["responseSchema"])

    @pytest.mark.parametrize(
        "bad",
        [
            {**GOOD, "sentiment": 1.7},
            {**GOOD, "emotion": "Joy"},
            {k: v for k, v in GOOD.items() if k != "symbol"},
            "not json",
            "",
        ],
    )
    def test_bad_output_is_rejected_not_clamped(self, gemini, bad):
        gemini["responses"] = [reply(bad)]

        with pytest.raises(InvalidSentimentOutput):
            asyncio.run(analyze_with_gemini("prompt"))

    @pytest.mark.parametrize(
        "failure", [reply({}, 503), reply({}, 504), httpx.ReadTimeout("slow")]
    )
    def test_a_busy_model_is_asked_again(self, gemini, failure):
        """One overloaded answer used to end the whole sweep."""
        gemini["responses"] = [failure, failure, reply(GOOD)]

        output, _ = asyncio.run(analyze_with_gemini("prompt"))

        assert output.sentiment == 0.6
        assert len(gemini["requests"]) == 3

    def test_retries_are_spaced_like_any_other_call(self, gemini, monkeypatch):
        """They count against the same per-minute quota."""
        waits = []

        async def sleep(seconds):
            waits.append(round(seconds))

        monkeypatch.setattr(gemini_client, "_sleep", sleep)
        monkeypatch.setattr(gemini_client, "_next_slot", 0.0)
        monkeypatch.setattr(settings, "gemini_min_interval_seconds", 5.0)
        gemini["responses"] = [reply({}, 503), reply(GOOD)]

        asyncio.run(analyze_with_gemini("prompt"))

        assert waits == [0, 5]

    @pytest.mark.parametrize(
        ("status", "requests"), [(403, 1), (429, 1), (500, 3), (503, 3)]
    )
    def test_api_errors_are_unavailable_and_do_not_leak_the_body(
        self, gemini, status, requests
    ):
        """Google echoes the offending key in some error bodies."""
        gemini["responses"] = [
            reply(
                {"error": {"code": status, "status": "X", "message": "key AIzaSECRET"}},
                status,
            )
        ]

        with pytest.raises(SentimentUnavailable) as caught:
            asyncio.run(analyze_with_gemini("prompt"))

        assert not isinstance(caught.value, InvalidSentimentOutput)
        assert str(status) in str(caught.value)
        assert "AIza" not in str(caught.value)
        assert len(gemini["requests"]) == requests

    def test_missing_key_is_unavailable(self, gemini, monkeypatch):
        monkeypatch.setattr(settings, "gemini_api_key", "")

        with pytest.raises(SentimentUnavailable, match="GEMINI_API_KEY"):
            asyncio.run(analyze_with_gemini("prompt"))

    def test_long_reason_is_shortened_instead_of_losing_the_score(self, gemini):
        gemini["responses"] = [reply({**GOOD, "reason": "x" * 900})]

        output, _ = asyncio.run(analyze_with_gemini("prompt"))

        assert len(output.reason) == 600

    @pytest.mark.parametrize(
        "raw,expected",
        [("btc", "BTCUSDT"), ("ETH-USD", "ETHUSDT"), ("CRYPTO", "CRYPTO")],
    )
    def test_symbol_is_normalised(self, gemini, raw, expected):
        gemini["responses"] = [reply({**GOOD, "symbol": raw})]

        output, _ = asyncio.run(analyze_with_gemini("prompt"))

        assert output.symbol == expected

    def test_calls_are_spaced_out(self, gemini, monkeypatch):
        """The free tier allows 15 requests a minute; we use 12."""
        gemini["responses"] = [reply(GOOD)]
        waits = []

        async def record(seconds):
            waits.append(seconds)

        monkeypatch.setattr(settings, "gemini_min_interval_seconds", 5.0)
        monkeypatch.setattr(gemini_client, "_next_slot", 0.0)
        monkeypatch.setattr(gemini_client, "_sleep", record)

        async def three():
            await asyncio.gather(*(analyze_with_gemini("p") for _ in range(3)))

        asyncio.run(three())

        assert waits == pytest.approx([0, 5, 10], abs=0.5)


class TestAnalyzeEndpoint:
    """A failure is visible to the caller and leaves no record."""

    BODY = json.loads(news().model_dump_json())

    def test_failure_is_503_and_stores_nothing(self, gemini, db):
        gemini["responses"] = [reply({"error": {"code": 429}}, 429)]

        response = TestClient(app).post("/sentiments/analyze", json=self.BODY)

        assert response.status_code == 503
        assert asyncio.run(db["sentiments"].count_documents({})) == 0

    def test_failed_batch_is_503(self, gemini, db):
        gemini["responses"] = [reply({"error": {"code": 429}}, 429)]

        response = TestClient(app).post("/sentiments/batch", json=[self.BODY] * 3)

        assert response.status_code == 503
        assert len(gemini["requests"]) == 1

    def test_success_reports_its_backend(self, gemini, db):
        gemini["responses"] = [reply(GOOD)]

        response = TestClient(app).post("/sentiments/analyze", json=self.BODY)

        assert response.status_code == 201
        assert response.json()["backend"] == "gemini"

    def test_the_models_symbol_beats_the_feed(self, gemini, db):
        """An article from the ETH feed can be about Bitcoin."""
        gemini["responses"] = [reply({**GOOD, "symbol": "BTCUSDT"})]

        result = asyncio.run(
            SentimentService().analyze_and_save(news(symbol_hint="ETHUSDT"))
        )

        assert result.symbol == "BTCUSDT"

    def test_mock_mode_still_works_for_development(self, gemini, db, monkeypatch):
        monkeypatch.setattr(settings, "use_mock_llm", True)

        response = TestClient(app).post("/sentiments/analyze", json=self.BODY)

        assert response.status_code == 201
        assert response.json()["backend"] == "mock"
        assert gemini["requests"] == []


class TestPendingSweep:
    """Collected articles wait until Gemini can score them."""

    @staticmethod
    def sweep(db, *articles, limit=10):
        """Store the articles, run one sweep, return (count, articles by title)."""

        async def go():
            if articles:
                await db["collected_news"].insert_many(list(articles))
            count = await pending_analysis.analyze_pending(DataSourceType.YAHOO, limit)
            docs = await db["collected_news"].find().to_list(None)
            return count, {d["title"]: d for d in docs}

        return asyncio.run(go())

    def test_scores_and_marks_articles(self, gemini, db):
        gemini["responses"] = [reply(GOOD)]

        count, docs = self.sweep(db, collected("a"), collected("b"))

        assert count == 2
        assert docs["a"]["analyzed"] is True
        assert docs["a"]["sentiment_id"]

    def test_outage_stops_the_sweep_and_keeps_articles_pending(self, gemini, db):
        gemini["responses"] = [reply({"error": {"code": 429}}, 429)]

        count, docs = self.sweep(db, collected("a"), collected("b"), collected("c"))

        assert count == 0
        assert len(gemini["requests"]) == 1
        assert not any(d["analyzed"] for d in docs.values())
        assert not any(d.get("analysis_attempts") for d in docs.values())

    def test_one_unusable_article_does_not_block_the_rest(self, gemini, db):
        gemini["responses"] = [reply("not json"), reply(GOOD)]

        count, docs = self.sweep(
            db, collected("newest", age_hours=1), collected("older", age_hours=2)
        )

        assert count == 1
        assert docs["older"]["analyzed"] is True
        assert docs["newest"]["analyzed"] is False

    def test_an_unusable_article_is_given_up_after_three_attempts(self, gemini, db):
        """Retrying it every five minutes would use over half the daily quota."""
        gemini["responses"] = [reply("not json")]
        self.sweep(db, collected("bad"))
        for _ in range(4):
            self.sweep(db)

        assert len(gemini["requests"]) == 3

    def test_only_recent_news_is_published(self, gemini, db, monkeypatch):
        """Scoring a backlog must not send alerts about last month's news."""
        gemini["responses"] = [reply(GOOD)]
        published = []

        async def record(result):
            published.append(result.title)

        monkeypatch.setattr(pending_analysis, "_publish", record)

        count, _ = self.sweep(
            db, collected("today"), collected("last-month", age_hours=24 * 30)
        )

        assert count == 2
        assert published == ["today"]

    def test_scheduler_retries_even_without_new_articles(self, gemini, db, monkeypatch):
        """Otherwise a failed article waits until the next one is collected."""

        class NothingNew:
            async def collect_and_store(self, **kwargs):
                return CollectionResult(
                    source=DataSourceType.YAHOO,
                    collected_count=5,
                    new_count=0,
                    analyzed_count=0,
                    errors=[],
                    duration_seconds=0.1,
                )

        gemini["responses"] = [reply(GOOD)]
        scheduler = CollectorScheduler()
        monkeypatch.setattr(scheduler, "_get_yahoo_collector", lambda: NothingNew())
        monkeypatch.setattr(scheduler, "_get_reddit_collector", lambda: None)

        async def go():
            await db["collected_news"].insert_one(collected("left-over"))
            return await scheduler.collect_all(analyze_immediately=True, limit=5)

        assert asyncio.run(go())[0].analyzed_count == 1


class TestStoredScores:
    """Keyword scores already in the database are not shown as sentiment."""

    RECORDS = [
        score("gemini", 0.5),
        score("local:base", 0.1),
        score("mock", -1.0),
        score(None, -1.0),
        {k: v for k, v in score("x", -1.0).items() if k != "backend"},
    ]

    @staticmethod
    def query(db, records, path):
        asyncio.run(db["sentiments"].insert_many([dict(r) for r in records]))
        return TestClient(app).get(path)

    def test_average_ignores_mock_and_unknown_backends(self, gemini, db):
        body = self.query(
            db, self.RECORDS, "/sentiments/symbol/ETHUSDT/average?days=7"
        ).json()

        assert body["average_sentiment"] == pytest.approx(0.3)
        assert body["sample_count"] == 2

    def test_average_counts_by_publication_date(self, gemini, db):
        """Scoring an old article today does not make it this week's news."""
        records = [score("gemini", 0.5), score("gemini", -0.9, age_days=30)]

        body = self.query(
            db, records, "/sentiments/symbol/ETHUSDT/average?days=7"
        ).json()

        assert body["sample_count"] == 1

    def test_lists_hide_mock_scores(self, gemini, db):
        body = self.query(db, self.RECORDS, "/sentiments/symbol/ETHUSDT").json()

        assert {r["backend"] for r in body} == {"gemini", "local:base"}

    def test_mock_mode_shows_them(self, gemini, db, monkeypatch):
        monkeypatch.setattr(settings, "use_mock_llm", True)

        body = self.query(db, self.RECORDS, "/sentiments/symbol/ETHUSDT").json()

        assert len(body) == 5


class TestRescoreScript:
    """The script only counts unless told to write."""

    @staticmethod
    def run(db, apply):
        async def go():
            ids = (
                await db["sentiments"].insert_many(
                    [score("mock", 0.1), score("gemini", 0.2)]
                )
            ).inserted_ids
            await db["collected_news"].insert_many(
                [
                    collected("fake", analyzed=True, sentiment_id=str(ids[0])),
                    collected("real", analyzed=True, sentiment_id=str(ids[1])),
                ]
            )
            count = await rescore(db, apply=apply)
            docs = await db["collected_news"].find().to_list(None)
            return count, {d["title"]: d["analyzed"] for d in docs}

        return asyncio.run(go())

    def test_dry_run_changes_nothing(self, db):
        assert self.run(db, apply=False) == (1, {"fake": True, "real": True})

    def test_apply_requeues_only_mock_articles(self, db):
        assert self.run(db, apply=True) == (1, {"fake": False, "real": True})
