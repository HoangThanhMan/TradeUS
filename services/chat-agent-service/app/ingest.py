"""
The news index: MongoDB ``collected_news`` -> embeddings -> Qdrant ``news_chunks``.

``sentiment-service`` collects the articles. One article becomes one point: a title
with a summary of about 150 characters has nothing to split.

Running a pass again costs almost nothing:

- point IDs are derived from the article link, so articles update in place
- each point stores a fingerprint of its text, so only new and edited articles
  are embedded
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable, Iterable
from datetime import datetime
from typing import Any

from pymongo import MongoClient
from qdrant_client import QdrantClient

from app import clock, tools
from app.config import settings
from app.embeddings import Embedder
from app.qdrant_store import (
    NewsChunk,
    content_fingerprint,
    ensure_collection,
    existing_fingerprints,
    point_id_for,
    upsert_chunks,
)
from app.sources import is_web_link

logger = logging.getLogger(__name__)

# Yahoo-style symbols (BTC-USD) are normalised to the platform's trading pairs
# (BTCUSDT). ``scripts/search_news.py`` can filter by them; the agent does not.
SYMBOL_KEYWORDS = {
    "BTCUSDT": ["bitcoin", "btc"],
    "ETHUSDT": ["ethereum", "ether", "eth"],
    "BNBUSDT": ["binance coin", "bnb"],
    "XRPUSDT": ["ripple", "xrp"],
    "SOLUSDT": ["solana", "sol"],
}


def normalise_symbol(raw: str | None, text: str) -> str:
    """
    Map a source symbol onto the platform's trading-pair form.

    Falls back to keyword detection over the article, then to BTCUSDT, matching
    how ``sentiment-service`` resolves symbols.
    """
    if raw:
        candidate = raw.upper().strip()
        if candidate.endswith("USDT"):
            return candidate
        if "-USD" in candidate:
            return candidate.replace("-USD", "USDT").replace("-", "")
        if candidate and not candidate.endswith("USD"):
            return f"{candidate}USDT"

    lowered = text.lower()
    for symbol, keywords in SYMBOL_KEYWORDS.items():
        # Whole words only: "whether" is not ETH and "solution" is not SOL
        names = "|".join(keywords)
        if re.search(rf"(?<![a-z])(?:{names})(?:s|usdt?)?(?![a-z])", lowered):
            return symbol
    return "BTCUSDT"


def load_articles(
    mongo_url: str, databases: Iterable[str], collection: str
) -> list[NewsChunk]:
    """Read every article from the given databases, de-duplicated by link."""
    with MongoClient(mongo_url, serverSelectionTimeoutMS=5000) as client:
        docs = [doc for name in databases for doc in client[name][collection].find({})]

    chunks: dict[str, NewsChunk] = {}
    for doc in docs:
        link = doc.get("link")
        title = (doc.get("title") or "").strip()
        if not is_web_link(link) or not title or link in chunks:
            continue

        content = (doc.get("content") or "").strip()
        published = doc.get("published_at")
        metadata = doc.get("metadata") or {}
        chunks[link] = NewsChunk(
            link=link,
            title=title,
            content=content,
            symbol=normalise_symbol(metadata.get("symbol"), f"{title} {content}"),
            published_at=(
                published.isoformat() if isinstance(published, datetime) else str(published or "")
            ),
            source=str(doc.get("source", "unknown")),
        )
    return list(chunks.values())


def select_new_or_changed(
    chunks: list[NewsChunk], fingerprints: dict[str, str], max_chunk_chars: int
) -> tuple[list[NewsChunk], int]:
    """Split off the articles that actually need embedding."""
    pending: list[NewsChunk] = []
    skipped = 0

    for chunk in chunks:
        stored = fingerprints.get(point_id_for(chunk.link))
        current = content_fingerprint(chunk.embedding_text(max_chunk_chars))
        if stored == current:
            skipped += 1
            continue
        pending.append(chunk)

    return pending, skipped


async def embed_and_upsert(
    client: QdrantClient,
    embedder: Embedder,
    collection: str,
    chunks: list[NewsChunk],
    batch_size: int,
    max_chunk_chars: int,
    *,
    recreate: bool = False,
) -> int:
    """
    Embed in batches and write each batch, so a late failure keeps progress.

    The collection is created, or with ``recreate`` replaced, only once the first
    batch has its vectors: a rebuild without quota must not empty the index.
    """
    written = 0

    for start in range(0, len(chunks), batch_size):
        batch = chunks[start : start + batch_size]
        texts = [chunk.embedding_text(max_chunk_chars) for chunk in batch]
        vectors = await embedder.embed_documents(texts)

        if start == 0:
            await asyncio.to_thread(
                ensure_collection, client, collection, len(vectors[0]), recreate=recreate
            )
        written += await asyncio.to_thread(
            upsert_chunks, client, collection, batch, vectors, max_chunk_chars
        )
        logger.info("Embedded and upserted %d/%d", written, len(chunks))

    return written


async def index_articles(
    client: QdrantClient,
    embedder: Embedder,
    collection: str,
    articles: list[NewsChunk],
    *,
    batch_size: int = settings.embedding_batch_size,
    recreate: bool = False,
    force: bool = False,
) -> dict[str, int]:
    """Embed and store what is new or edited; ``force`` and ``recreate`` take all."""
    fingerprints: dict[str, str] = {}
    known = not (force or recreate) and await asyncio.to_thread(
        client.collection_exists, collection
    )
    if known:
        fingerprints = await asyncio.to_thread(existing_fingerprints, client, collection)

    pending, skipped = select_new_or_changed(articles, fingerprints, settings.max_chunk_chars)
    embedded = await embed_and_upsert(
        client,
        embedder,
        collection,
        pending,
        batch_size,
        settings.max_chunk_chars,
        recreate=recreate,
    )
    return {"articles": len(articles), "embedded": embedded, "skipped": skipped}


async def ingest_once() -> dict[str, int]:
    """One pass with the clients of the tools; embedded Qdrant allows only one."""
    articles = await asyncio.to_thread(
        load_articles,
        settings.mongodb_url,
        settings.mongodb_databases_list,
        settings.collected_news_collection,
    )
    embedder, client = tools.retrieval()
    return await index_articles(client, embedder, settings.qdrant_collection, articles)


class NewsIndexer:
    """Repeats a pass for as long as the service runs, and remembers the last one."""

    def __init__(
        self, index: Callable[[], Awaitable[dict[str, int]]], interval_seconds: float
    ) -> None:
        self._index = index
        self._interval = interval_seconds
        self._last_success: datetime | None = None
        self._articles = 0
        self._error: str | None = None

    async def run(self) -> None:
        """One pass after the other; a failed one is tried again at the next turn."""
        while True:
            try:
                counts = await self._index()
            except Exception as exc:  # noqa: BLE001 - the next pass may work
                # Type only: Google repeats the API key in some error texts.
                self._error = type(exc).__name__
                logger.warning("News indexing failed: %s", self._error)
            else:
                self._last_success = clock.utc_now()
                self._articles = counts["articles"]
                self._error = None
            await asyncio.sleep(self._interval)

    def status(self) -> dict[str, Any]:
        """For the health check."""
        state = "failing" if self._error else "healthy" if self._last_success else "starting"
        return {
            "status": state,
            "last_success": self._last_success.isoformat() if self._last_success else None,
            "articles": self._articles,
            **({"error": self._error} if self._error else {}),
        }
