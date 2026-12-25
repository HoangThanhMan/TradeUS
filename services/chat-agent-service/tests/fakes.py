"""Stand-ins for the language model, the data and the login, shared by the tests."""

import asyncio
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import jwt
from google.genai import types

from app.llm import Final, TextDelta, ToolUse, Usage
from eval.world import FrozenWorld

USAGE = Usage(prompt=100, output=20, thoughts=0, cached=0)
USAGE_SO_FAR = Usage(prompt=100, output=1)  # after a piece of the answer
JWT_SECRET = "a-test-secret-of-at-least-32-bytes"


def bearer(
    user: str = "user-1", *, secret: str = JWT_SECRET, algorithm: str = "HS256", **claims: Any
) -> dict[str, str]:
    """The login header the web app sends; a claim set to None is left out."""
    payload = {
        "userId": user,
        "email": "user@example.com",
        "role": "user",
        "exp": time.time() + 900,
        **claims,
    }
    payload = {name: value for name, value in payload.items() if value is not None}
    return {"Authorization": f"Bearer {jwt.encode(payload, secret, algorithm=algorithm)}"}


@dataclass
class Request:
    """What the agent asked the model."""

    contents: list[types.Content]
    system: str
    tool_use: ToolUse


def call(name: str, **arguments: Any) -> types.Part:
    """A tool call, with the signature Gemini expects to get back."""
    return types.Part(
        function_call=types.FunctionCall(id=f"id-{name}", name=name, args=arguments),
        thought_signature=b"signature",
    )


class FakeLLM:
    """
    Plays one scripted reply per request.

    A reply is a list of steps: a string is streamed as text, a ``call(...)`` asks
    for a tool, an event pauses the stream until it is set, and an exception is
    raised.
    """

    def __init__(self, *replies: list[Any]) -> None:
        self.replies = list(replies)
        self.requests: list[Request] = []
        self.cancelled = False

    async def stream(
        self, contents: list[types.Content], *, system: str, tool_use: ToolUse
    ) -> AsyncIterator[TextDelta | Final]:
        """Same interface as ``GeminiClient.stream``."""
        self.requests.append(Request(list(contents), system, tool_use))
        parts: list[types.Part] = []
        try:
            for step in self.replies.pop(0):
                if isinstance(step, asyncio.Event):
                    await step.wait()
                elif isinstance(step, Exception):
                    raise step
                elif isinstance(step, str):
                    parts.append(types.Part(text=step))
                    yield TextDelta(step, USAGE_SO_FAR)
                else:
                    parts.append(step)
        except (asyncio.CancelledError, GeneratorExit):
            self.cancelled = True
            raise
        yield Final(types.Content(role="model", parts=parts), USAGE)


FIXTURES = {
    "now": "2026-12-25T07:00:00Z",
    "market": {
        "BTCUSDT": {
            "symbol": "BTCUSDT",
            "interval": "1h",
            "as_of": "2026-12-25T07:00:00Z",
            "last_close": 49372.12,
            "change_24h_pct": 4.6645,
            "high_24h": 49964.84,
            "low_24h": 47546.5,
            "rsi_14": 67.57,
            "volatility_24h_pct": 0.5915,
            "candles": 199,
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

    async def embed_query(self, text: str) -> list[float]:
        return [1.0, 0.0, 0.0]


def tiny_world() -> FrozenWorld:
    """One pair and three articles behind the real tools."""
    return FrozenWorld(FIXTURES, VECTORS, StubEmbedder())


# Tool calls with their results, as the evaluation and the checks receive them.
SNAPSHOT = {
    "name": "get_market_snapshot",
    "arguments": {"symbol": "BTCUSDT"},
    "result": {
        "symbol": "BTCUSDT",
        "interval": "1h",
        "as_of": "2026-12-25T06:00:00Z",
        "last_close": 49372.12,
        "change_24h_pct": -1.5231,
        "high_24h": 95000.4,
        "low_24h": 47210.0,
        "rsi_14": 61.38,
        "volatility_24h_pct": 0.4127,
    },
}

FRESH = {
    "title": "SOL Strategies Sells 35% of its Solana Holdings to Repay Debt",
    "link": "https://finance.yahoo.com/news/sol-strategies-170800.html",
    "symbol": "SOLUSDT",
    "published_at": "2026-12-24T17:08:00",
    "summary": "The company sold $2.57M of tokens after 17 months.",
}
OLD = {
    "title": "Solana Foundation launches solana.ai so AI agents can trade",
    "link": "https://finance.yahoo.com/news/solana-ai-193100.html",
    "symbol": "SOLUSDT",
    "published_at": "2026-11-23T19:31:00",
    "summary": "A hub where AI agents can pay for online services in USDC.",
}
NEWS = {
    "name": "search_news",
    "arguments": {"query": "solana", "symbol": "SOLUSDT"},
    "result": {"count": 2, "results": [FRESH, OLD]},
}
