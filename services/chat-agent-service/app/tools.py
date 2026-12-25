"""
The three tools the market agent can call.

Each tool is a plain async function plus a JSON-schema declaration. The schemas
are handed to Gemini for function calling; the functions are what actually runs
when Gemini asks for one. No framework in between -- the whole surface is three
functions and a dispatch dict.

| Tool | Backed by |
|---|---|
| ``get_market_snapshot`` | ``prediction-service`` GET /market/snapshot |
| ``get_sentiment_summary`` | ``sentiment-service`` GET /sentiments/symbol/{s}/average |
| ``search_news`` | Qdrant ``news_chunks`` top-k |

The LSTM forecast is deliberately not a tool: it is right only slightly more often
than a coin flip (``services/prediction-service/eval/report.md``), so the agent must
not present it to users.

Every tool returns a JSON-serialisable dict and never raises: a failed tool must
come back as ``{"error": ...}`` so the model can say "I couldn't get that"
instead of the whole request 500ing. A degraded answer beats a dead endpoint.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

import httpx
from qdrant_client import QdrantClient

from app import clock
from app.config import settings
from app.embeddings import Embedder, build_embedder
from app.qdrant_store import build_client, search
from app.sources import clean_text, is_web_link
from app.traces import AgentTrace, ToolCallRecord

logger = logging.getLogger(__name__)

# ``sort="newest"`` puts articles in order of date when they match about as well as the
# best one. Taking simply the 30 best matches lost most of the relevant ones, see
# eval/retrieval_report.md. The margin belongs to the scores of gemini-embedding-001.
NEWEST_MARGIN = 0.05
NEWEST_CANDIDATES = 100

# Gemini function-calling declarations. Kept as plain dicts rather than SDK
# objects so they can be unit-tested and logged without importing the SDK.
TOOL_DECLARATIONS: list[dict[str, Any]] = [
    {
        "name": "get_market_snapshot",
        "description": (
            "Get measured market data for a crypto trading pair over the last 24 "
            "hours: last hourly close, price change, high, low, RSI, and volatility as "
            "the standard deviation of hourly returns. "
            "Use when the user asks about price, trend, momentum, volatility, or "
            "whether now is a good time. It contains no forecast."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "symbol": {
                    "type": "string",
                    "description": "Trading pair, e.g. BTCUSDT or ETHUSDT",
                },
            },
            "required": ["symbol"],
        },
    },
    {
        "name": "get_sentiment_summary",
        "description": (
            "Get the aggregate news sentiment score for a crypto trading pair over "
            "a recent period. Use when the user asks how the market feels, about "
            "sentiment, or about the mood around an asset."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "symbol": {
                    "type": "string",
                    "description": "Trading pair, e.g. BTCUSDT or ETHUSDT",
                },
                "days": {
                    "type": "integer",
                    "description": "Days to look back, 1-90. Defaults to 7.",
                },
            },
            "required": ["symbol"],
        },
    },
    {
        "name": "search_news",
        "description": (
            "Search crypto news articles by meaning and return the most relevant "
            "ones with their dates. Use this whenever the answer should reference "
            "actual news, or the user asks what is happening or why something moved."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": (
                        "What to search for, in English. Name the coin when the "
                        "question is about one."
                    ),
                },
                "days": {
                    "type": "integer",
                    "description": (
                        "Only articles of the last N days, 1-90. Set it when the user "
                        "asks about today, this week or another period."
                    ),
                },
                "sort": {
                    "type": "string",
                    "enum": ["relevance", "newest"],
                    "description": (
                        "'newest' returns the latest of the relevant articles; use it "
                        "for the latest news. Defaults to 'relevance'."
                    ),
                },
                "limit": {
                    "type": "integer",
                    "description": "How many articles to return, 1-10. Defaults to 5.",
                },
            },
            "required": ["query"],
        },
    },
]


def normalise_symbol(symbol: str | None) -> str:
    """Coerce whatever the model produced into a trading-pair symbol."""
    if not symbol:
        return "BTCUSDT"

    cleaned = symbol.upper().strip().replace("/", "").replace("-", "")
    if cleaned.endswith("USDT"):
        return cleaned
    if cleaned.endswith("USD"):
        return f"{cleaned[:-3]}USDT"
    return f"{cleaned}USDT"


# ---------------------------------------------------------------------------
# Tool implementations
# ---------------------------------------------------------------------------


async def get_market_snapshot(symbol: str) -> dict[str, Any]:
    """Fetch the 24-hour market snapshot from prediction-service."""
    symbol = normalise_symbol(symbol)
    url = f"{settings.prediction_service_url.rstrip('/')}/market/snapshot"

    try:
        async with httpx.AsyncClient(timeout=settings.tool_timeout) as client:
            response = await client.get(url, params={"symbol": symbol})
    except httpx.HTTPError as exc:
        logger.warning("get_market_snapshot transport error: %s", exc)
        return {"error": f"prediction-service unreachable: {exc}", "symbol": symbol}

    if response.status_code != 200:
        detail = _error_detail(response)
        logger.warning("get_market_snapshot %s -> %s", symbol, detail)
        return {"error": detail, "symbol": symbol, "status": response.status_code}

    return response.json()


async def get_sentiment_summary(symbol: str, days: int = 7) -> dict[str, Any]:
    """Fetch aggregate sentiment for a symbol from sentiment-service."""
    symbol = normalise_symbol(symbol)
    days = max(1, min(int(days or 7), 90))
    base = settings.sentiment_service_url.rstrip("/")
    url = f"{base}/sentiments/symbol/{symbol}/average"

    try:
        async with httpx.AsyncClient(timeout=settings.tool_timeout) as client:
            response = await client.get(url, params={"days": days})
    except httpx.HTTPError as exc:
        logger.warning("get_sentiment_summary transport error: %s", exc)
        return {"error": f"sentiment-service unreachable: {exc}", "symbol": symbol}

    if response.status_code == 404:
        # Not an error worth alarming the model about -- it just means no
        # articles were collected for this pair in the window.
        return {
            "symbol": symbol,
            "period_days": days,
            "sample_count": 0,
            "note": "No sentiment data collected for this symbol in the period.",
        }

    if response.status_code != 200:
        detail = _error_detail(response)
        logger.warning("get_sentiment_summary %s -> %s", symbol, detail)
        return {"error": detail, "symbol": symbol, "status": response.status_code}

    data = response.json()
    average = data.get("average_sentiment")

    return {
        "symbol": symbol,
        "period_days": data.get("period_days", days),
        "sample_count": data.get("sample_count"),
        "average_sentiment": average,
        # The raw float means little to a language model; the bucket is what it
        # should actually reason with, using the same thresholds as the evals.
        "sentiment_bucket": _bucket(average),
    }


async def search_news(
    query: str,
    days: int | None = None,
    sort: str = "relevance",
    limit: int = 5,
) -> dict[str, Any]:
    """Semantic search over the Qdrant ``news_chunks`` collection."""
    limit = max(1, min(int(limit or 5), 10))
    published_after = None
    if days:
        published_after = clock.utc_now() - timedelta(days=max(1, min(int(days), 90)))

    try:
        embedder, client = retrieval()
        if not await asyncio.to_thread(client.collection_exists, settings.qdrant_collection):
            return {
                "error": "The news have not been indexed yet.",
                "results": [],
            }
        hits = await asyncio.to_thread(
            search,
            client,
            settings.qdrant_collection,
            await embedder.embed_query(query),
            limit=NEWEST_CANDIDATES if sort == "newest" else limit,
            published_after=published_after,
        )
    except Exception as exc:  # noqa: BLE001 - tools must degrade, not raise
        # Type only: Google repeats the API key in some error texts.
        logger.warning("search_news failed: %s", type(exc).__name__)
        return {"error": f"news search unavailable: {type(exc).__name__}", "results": []}

    if sort == "newest":
        hits = newest_first(hits)[:limit]
    articles = [
        {
            "title": clean_text(hit["title"], 200),
            "link": hit["link"],
            "published_at": hit["published_at"],
            "summary": clean_text(hit.get("content") or "", 300),
            "relevance": round(hit["score"], 3),
        }
        for hit in hits
        if is_web_link(hit["link"])
    ]
    return {"query": query, "count": len(articles), "results": articles}


def newest_first(hits: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The articles that match about as well as the best one, latest first."""
    best = max((hit["score"] for hit in hits), default=0)
    close = [hit for hit in hits if hit["score"] >= best - NEWEST_MARGIN]
    return sorted(close, key=lambda hit: hit["published_at"], reverse=True)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _bucket(score: float | None) -> str | None:
    """Bucket a sentiment score, matching the thresholds used in the evals."""
    if score is None:
        return None
    if score > 0.2:
        return "bullish"
    if score < -0.2:
        return "bearish"
    return "neutral"


def _error_detail(response: httpx.Response) -> str:
    """
    Pull a readable message out of a FastAPI error response.

    ``detail`` is often a nested dict rather than a string -- prediction-service
    returns the whole buffer state that way. Stringifying it wholesale puts a
    Python repr in front of the user and wastes prompt tokens, so dig out the
    human-readable field.
    """
    try:
        payload = response.json()
    except Exception:  # noqa: BLE001
        return response.text[:300] or f"HTTP {response.status_code}"

    detail = payload.get("detail", payload)
    if isinstance(detail, dict):
        detail = detail.get("message") or detail.get("error") or detail
    return str(detail)[:300]


# Created once per process and shared by every request.
_embedder: Embedder | None = None
_qdrant_client: QdrantClient | None = None


def retrieval() -> tuple[Embedder, QdrantClient]:
    """The shared embedder and Qdrant client, created on first use."""
    global _embedder
    if _embedder is None:
        _embedder = build_embedder()
    return _embedder, qdrant()


def qdrant() -> QdrantClient:
    """The shared Qdrant client; embedded mode allows only one per folder."""
    global _qdrant_client
    if _qdrant_client is None:
        _qdrant_client = build_client(
            url=settings.qdrant_url,
            path=settings.qdrant_path,
            api_key=settings.qdrant_api_key,
            timeout=settings.qdrant_timeout,
        )
    return _qdrant_client


def warmup() -> None:
    """
    Create the embedder and Qdrant client before the first request.

    Loading the local embedding model blocks for seconds, so call it in a thread.
    """
    retrieval()


def reset_clients() -> None:
    """Close and drop the shared embedder and Qdrant client."""
    global _embedder, _qdrant_client
    if _qdrant_client is not None:
        try:
            _qdrant_client.close()
        except Exception:  # noqa: BLE001
            pass
    _embedder = None
    _qdrant_client = None


# Dispatch table used by the agent loop.
TOOL_REGISTRY: dict[str, Callable[..., Awaitable[dict[str, Any]]]] = {
    "get_market_snapshot": get_market_snapshot,
    "get_sentiment_summary": get_sentiment_summary,
    "search_news": search_news,
}


async def run_tool(
    name: str, arguments: dict[str, Any], trace: AgentTrace
) -> dict[str, Any]:
    """Execute one tool and add it to the trace."""
    started = time.perf_counter()
    result = await call_tool(name, arguments)
    record = ToolCallRecord(
        name=name,
        arguments=arguments,
        duration_ms=round((time.perf_counter() - started) * 1000, 1),
        ok="error" not in result,
    )
    trace.tool_calls.append(record)
    logger.info("tool %s ok=%s in %.0f ms", name, record.ok, record.duration_ms)
    return result


async def call_tool(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """
    Execute one tool by name.

    Unknown names and bad arguments come back as ``{"error": ...}`` rather than
    raising, because both are things a language model does routinely and neither
    should take the request down.
    """
    handler = TOOL_REGISTRY.get(name)
    if handler is None:
        return {"error": f"unknown tool '{name}'"}

    try:
        async with asyncio.timeout(settings.tool_timeout):
            return await handler(**arguments)
    except TimeoutError:
        logger.warning("Tool %s ran into its time limit", name)
        return {"error": f"{name} took too long to answer"}
    except TypeError as exc:
        logger.warning("Bad arguments for %s: %s", name, exc)
        return {"error": f"invalid arguments for {name}: {exc}"}
    except Exception as exc:  # noqa: BLE001 - never let a tool kill the turn
        logger.error("Tool %s raised: %s", name, exc, exc_info=True)
        return {"error": f"{name} failed: {exc}"}
