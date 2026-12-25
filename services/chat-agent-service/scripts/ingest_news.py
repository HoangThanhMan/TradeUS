#!/usr/bin/env python3
"""
Index the collected news by hand.

The running service does the same every few minutes (``app/ingest.py``). This is for
a first look without the service, and for rebuilding the index after a change of
the embedding model:

    python -m scripts.ingest_news                    # Gemini embeddings
    python -m scripts.ingest_news --backend local    # no API key needed
    python -m scripts.ingest_news --recreate         # rebuild from scratch
    python -m scripts.ingest_news --qdrant-path .qdrant  # embedded, no server
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.config import settings  # noqa: E402
from app.embeddings import build_embedder  # noqa: E402
from app.ingest import index_articles, load_articles  # noqa: E402
from app.qdrant_store import build_client  # noqa: E402


def main() -> None:
    """CLI entry point."""
    parser = argparse.ArgumentParser(
        description="Embed collected_news into the Qdrant news_chunks collection."
    )
    parser.add_argument("--mongo-url", default=settings.mongodb_url)
    parser.add_argument("--databases", nargs="+", default=None)
    parser.add_argument("--collection", default=settings.qdrant_collection)
    parser.add_argument(
        "--backend",
        choices=["gemini", "local"],
        default=None,
        help="Embedding backend (default: EMBEDDING_BACKEND)",
    )
    parser.add_argument("--qdrant-url", default=settings.qdrant_url)
    parser.add_argument(
        "--qdrant-path",
        default=settings.qdrant_path,
        help="Use an embedded on-disk Qdrant instead of a server",
    )
    parser.add_argument("--batch-size", type=int, default=settings.embedding_batch_size)
    parser.add_argument(
        "--recreate",
        action="store_true",
        help="Delete and rebuild the collection before ingesting",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Re-embed every article, ignoring stored fingerprints",
    )
    parser.add_argument("--limit", type=int, default=0, help="Cap articles (0 = all)")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s"
    )

    # Fails on a missing key before any work is done.
    embedder = build_embedder(args.backend)

    databases = args.databases or settings.mongodb_databases_list
    chunks = load_articles(
        args.mongo_url, databases, settings.collected_news_collection
    )
    if not chunks:
        raise SystemExit("No articles found — is MongoDB running and populated?")

    if args.limit:
        chunks = chunks[: args.limit]

    client = build_client(
        url=args.qdrant_url,
        path=args.qdrant_path,
        api_key=settings.qdrant_api_key,
        timeout=settings.qdrant_timeout,
    )
    try:
        counts = asyncio.run(
            index_articles(
                client,
                embedder,
                args.collection,
                chunks,
                batch_size=args.batch_size,
                recreate=args.recreate,
                force=args.force,
            )
        )
    except ValueError as exc:  # vectors of another embedding model
        raise SystemExit(str(exc)) from None

    total = client.count(args.collection).count
    symbols: dict[str, int] = {}
    for chunk in chunks:
        symbols[chunk.symbol] = symbols.get(chunk.symbol, 0) + 1

    print()
    print(f"Collection : {args.collection}")
    print(f"Embedder   : {embedder.name}")
    print(
        f"Articles   : {counts['articles']} loaded, {counts['embedded']} embedded, "
        f"{counts['skipped']} skipped"
    )
    print(f"Points     : {total} in collection")
    print(f"Symbols    : {dict(sorted(symbols.items(), key=lambda kv: -kv[1]))}")
    print()
    print("Try a query:  python -m scripts.search_news \"ETF inflows\" --symbol BTCUSDT")
    print()


if __name__ == "__main__":
    main()
