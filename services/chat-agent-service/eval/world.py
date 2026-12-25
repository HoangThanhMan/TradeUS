"""
Frozen data behind the real tools.

Every version of the agent must see the same prices, scores and articles, or
two runs cannot be compared. Only the data is frozen: the tool functions, the
vector search and the HTTP error handling are the production code.

- market and sentiment endpoints: a local HTTP server with the same paths and
  error bodies as ``prediction-service`` and ``sentiment-service``
- news: an in-memory Qdrant filled from ``fixtures.json``
"""

from __future__ import annotations

import json
import threading
import warnings
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import numpy as np

from app import clock, tools
from app.config import settings
from app.embeddings import Embedder
from app.ingest import normalise_symbol
from app.qdrant_store import NewsChunk, build_client, ensure_collection, upsert_chunks

HERE = Path(__file__).parent
FIXTURES_PATH = HERE / "fixtures.json"
VECTORS_PATH = HERE / "fixture_vectors.npz"


class FrozenWorld:
    """Context manager that points the tools at the frozen data."""

    def __init__(
        self, fixtures: dict[str, Any], vectors: list[list[float]], embedder: Embedder | None
    ) -> None:
        self.now = datetime.fromisoformat(fixtures["now"])
        self._market = fixtures["market"]
        self._articles = fixtures["articles"]
        self._vectors = vectors
        self._embedder = embedder
        self._calls: list[dict[str, Any]] = []

    @classmethod
    def load(cls, embedder: Embedder | None) -> FrozenWorld:
        """The committed fixtures. ``embedder`` only embeds the agent's queries."""
        fixtures = json.loads(FIXTURES_PATH.read_text(encoding="utf-8"))
        vectors = np.load(VECTORS_PATH)["vectors"].astype(np.float32).tolist()
        return cls(fixtures, vectors, embedder)

    def panel_price(self, symbol: str) -> float | None:
        """The price the web panel would show next to the chat."""
        return self._market.get(symbol, {}).get("last_close")

    def take_calls(self) -> list[dict[str, Any]]:
        """Tool calls with their full results since the last time this was asked."""
        calls, self._calls = self._calls, []
        return calls

    def __enter__(self) -> FrozenWorld:
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        threading.Thread(target=self._server.serve_forever, args=(0.05,), daemon=True).start()
        url = f"http://127.0.0.1:{self._server.server_port}"

        self._saved = (
            dict(tools.TOOL_REGISTRY),
            settings.prediction_service_url,
            settings.sentiment_service_url,
            clock.utc_now,
        )
        settings.prediction_service_url = settings.sentiment_service_url = url
        clock.utc_now = lambda: self.now
        for name, tool in tools.TOOL_REGISTRY.items():
            tools.TOOL_REGISTRY[name] = self._recorded(name, tool)

        tools.reset_clients()
        tools._embedder = self._embedder
        tools._qdrant_client = self._build_index()
        return self

    def __exit__(self, *exc: object) -> None:
        (
            registry,
            settings.prediction_service_url,
            settings.sentiment_service_url,
            clock.utc_now,
        ) = self._saved
        tools.TOOL_REGISTRY.update(registry)
        tools.reset_clients()
        self._server.shutdown()
        self._server.server_close()

    def _recorded(self, name: str, tool: Any) -> Any:
        async def wrapper(**arguments: Any) -> dict[str, Any]:
            result = await tool(**arguments)
            self._calls.append({"name": name, "arguments": arguments, "result": result})
            return result

        return wrapper

    def _build_index(self) -> Any:
        client = build_client(path=":memory:")
        chunks = [
            NewsChunk(
                link=article["link"],
                title=article["title"],
                content=article["content"],
                symbol=normalise_symbol(article["feed_symbol"], article["title"]),
                published_at=article["published_at"],
                source=article["source"],
            )
            for article in self._articles
        ]
        with warnings.catch_warnings():
            # The in-memory store has no payload indexes and says so every time.
            warnings.simplefilter("ignore")
            ensure_collection(client, settings.qdrant_collection, len(self._vectors[0]))
            upsert_chunks(client, settings.qdrant_collection, chunks, self._vectors)
        return client

    def _respond(self, path: str, query: dict[str, list[str]]) -> tuple[int, dict[str, Any]]:
        """Same bodies as the real services."""
        if path == "/market/snapshot":
            symbol = query["symbol"][0]
            if symbol in self._market:
                return 200, self._market[symbol]
            return 404, {"detail": f"No candles for {symbol}"}

        symbol = path.split("/")[3]  # /sentiments/symbol/{symbol}/average
        days = int(query["days"][0])
        scores = [
            article["analysis"]["sentiment"]
            for article in self._articles
            if article["analysis"]
            and article["analysis"]["symbol"] == symbol
            and _utc(article["published_at"]) >= self.now - timedelta(days=days)
        ]
        if not scores:
            return 404, {
                "detail": f"No sentiment data found for {symbol} in the last {days} days"
            }
        return 200, {
            "symbol": symbol,
            "average_sentiment": round(sum(scores) / len(scores), 4),
            "sample_count": len(scores),
            "period_days": days,
        }

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        respond = self._respond

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 - name set by the base class
                url = urlparse(self.path)
                status, body = respond(url.path, parse_qs(url.query))
                payload = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args: object) -> None:
                """Keep the console for the runner."""

        return Handler


def _utc(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
