"""
Compare ways to find news: embeddings, keywords, both, and both with a reranker.

    pip install fastembed==0.10.0
    python -m eval.run_retrieval embed    # needs GEMINI_API_KEY; embeds what is missing
    python -m eval.run_retrieval run      # needs Qdrant at QDRANT_URL
    python -m eval.retrieval_report       # rewrites retrieval_report.md

Labels live in ``retrieval_queries.jsonl``. ``python -m eval.run_retrieval pool``
lists the first ten articles of every variant, shuffled and without saying which
variant found them, so that the judge cannot favour one.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import random
import time
from collections.abc import Callable
from statistics import mean
from typing import Any

import numpy as np
from qdrant_client import QdrantClient, models

from app.config import settings
from app.embeddings import build_embedder
from app.qdrant_store import NewsChunk
from app.tools import NEWEST_CANDIDATES
from eval.retrieval_report import (
    CORPUS_PATH,
    QUERIES_PATH,
    RANKINGS_PATH,
    VARIANTS,
    VECTORS_PATH,
    Ranking,
    read_rows,
)

COLLECTION = "retrieval_eval"
CANDIDATES = 30  # articles each half of the hybrid search and the reranker look at
REPEATS = 5  # timed searches per query and variant


# ---------------------------------------------------------------------------
# Data
# ---------------------------------------------------------------------------


def text_of(article: dict[str, Any]) -> str:
    """The text the service embeds."""
    chunk = NewsChunk(**{key: value for key, value in article.items() if key != "id"})
    return chunk.embedding_text(settings.max_chunk_chars)


async def embed() -> None:
    """Embed articles and queries that have no vector yet; keep how long a query took."""
    saved = dict(np.load(VECTORS_PATH)) if VECTORS_PATH.exists() else {}
    vectors = dict(zip(saved.get("ids", []), saved.get("vectors", []), strict=True))
    query_ms = dict(zip(saved.get("query_ids", []), saved.get("query_ms", []), strict=True))
    embedder = build_embedder()

    def save() -> None:
        np.savez_compressed(
            VECTORS_PATH,
            ids=np.array(list(vectors)),
            vectors=np.array(list(vectors.values()), dtype=np.float16),
            query_ids=np.array(list(query_ms)),
            query_ms=np.array(list(query_ms.values())),
        )

    articles = [article for article in read_rows(CORPUS_PATH) if article["id"] not in vectors]
    for start in range(0, len(articles), settings.embedding_batch_size):
        batch = articles[start : start + settings.embedding_batch_size]
        embedded = await embedder.embed_documents([text_of(article) for article in batch])
        vectors.update(zip([article["id"] for article in batch], embedded, strict=True))
        save()
        print(f"{start + len(batch)} of {len(articles)} articles")

    for query in read_rows(QUERIES_PATH):
        if query["id"] not in vectors:
            started = time.perf_counter()
            vectors[query["id"]] = await embedder.embed_query(query["query"])
            query_ms[query["id"]] = (time.perf_counter() - started) * 1000
            save()
            await asyncio.sleep(0.7)  # 100 texts a minute
    print(f"{len(vectors)} vectors in {VECTORS_PATH.name}")


# ---------------------------------------------------------------------------
# Search
# ---------------------------------------------------------------------------


class Index:
    """The corpus in Qdrant with one dense and one keyword vector per article."""

    def __init__(self, client: QdrantClient) -> None:
        from fastembed import SparseTextEmbedding
        from fastembed.rerank.cross_encoder import TextCrossEncoder

        self._client = client
        corpus = read_rows(CORPUS_PATH)
        saved = np.load(VECTORS_PATH)
        self._vectors = {
            key: vector.astype(np.float32).tolist()
            for key, vector in zip(saved["ids"], saved["vectors"], strict=True)
        }
        self._texts = {article["id"]: text_of(article) for article in corpus}
        words = mean(len(text.split()) for text in self._texts.values())
        self._bm25 = SparseTextEmbedding("Qdrant/bm25", avg_len=words)
        self._reranker = TextCrossEncoder("Xenova/ms-marco-MiniLM-L-6-v2")
        self._fill(corpus)

    def _fill(self, corpus: list[dict[str, Any]]) -> None:
        if self._client.collection_exists(COLLECTION):
            self._client.delete_collection(COLLECTION)
        size = len(next(iter(self._vectors.values())))
        self._client.create_collection(
            COLLECTION,
            vectors_config={
                "dense": models.VectorParams(size=size, distance=models.Distance.COSINE)
            },
            sparse_vectors_config={
                "bm25": models.SparseVectorParams(modifier=models.Modifier.IDF)
            },
        )
        keywords = self._bm25.embed(list(self._texts.values()))
        self._client.upsert(
            COLLECTION,
            [
                models.PointStruct(
                    id=number,
                    vector={
                        "dense": self._vectors[article["id"]],
                        "bm25": models.SparseVector(**sparse.as_object()),
                    },
                    payload={"id": article["id"], "symbol": article["symbol"]},
                )
                for number, (article, sparse) in enumerate(zip(corpus, keywords, strict=True))
            ],
            wait=True,
        )

    def _query(self, limit: int, **options: Any) -> Ranking:
        points = self._client.query_points(
            COLLECTION, limit=limit, with_payload=["id"], **options
        ).points
        return [(point.payload["id"], point.score) for point in points]

    def _sparse(self, query: str) -> models.SparseVector:
        return models.SparseVector(**next(iter(self._bm25.query_embed(query))).as_object())

    def dense(
        self, query: dict[str, Any], symbol: str | None = None, limit: int = 10
    ) -> Ranking:
        """Nearest embeddings, optionally only articles filed under one pair."""
        only = None
        if symbol:
            match = models.MatchValue(value=symbol)
            only = models.Filter(must=[models.FieldCondition(key="symbol", match=match)])
        return self._query(
            limit, query=self._vectors[query["id"]], using="dense", query_filter=only
        )

    def bm25(self, query: dict[str, Any]) -> Ranking:
        """Articles that share rare words with the query."""
        return self._query(10, query=self._sparse(query["query"]), using="bm25")

    def hybrid(self, query: dict[str, Any], limit: int = 10) -> Ranking:
        """Both lists, merged by the positions in them."""
        return self._query(
            limit,
            prefetch=[
                models.Prefetch(
                    query=self._vectors[query["id"]], using="dense", limit=CANDIDATES
                ),
                models.Prefetch(
                    query=self._sparse(query["query"]), using="bm25", limit=CANDIDATES
                ),
            ],
            query=models.FusionQuery(fusion=models.Fusion.RRF),
        )

    def reranked(self, query: dict[str, Any]) -> Ranking:
        """The merged list, read again by a small cross-encoder on the CPU."""
        found = [item for item, _ in self.hybrid(query, CANDIDATES)]
        scores = self._reranker.rerank(query["query"], [self._texts[item] for item in found])
        order = sorted(zip(found, scores, strict=True), key=lambda pair: -pair[1])
        return [(item, float(score)) for item, score in order[:10]]

    def variants(self) -> dict[str, Callable[[dict[str, Any]], Ranking]]:
        """Every way to search, from the simplest to the most complex."""
        functions = (self.dense, self.bm25, self.hybrid, self.reranked)
        return dict(zip(VARIANTS, functions, strict=True))


def run() -> None:
    """Search with every variant and save the rankings and times."""
    client = QdrantClient(url=settings.qdrant_url, timeout=settings.qdrant_timeout)
    index = Index(client)
    queries = read_rows(QUERIES_PATH)
    for search in index.variants().values():  # the first call of each is not typical
        search(queries[0])

    rankings: dict[str, dict[str, Ranking]] = {}
    times: dict[str, list[float]] = {}
    for name, search in index.variants().items():
        times[name] = []
        for query in queries:
            for _ in range(REPEATS):
                started = time.perf_counter()
                ranking = search(query)
                times[name].append(round((time.perf_counter() - started) * 1000, 2))
            rankings.setdefault(query["id"], {})[name] = ranking
    for query in queries:
        rankings[query["id"]]["dense, deep"] = index.dense(query, limit=NEWEST_CANDIDATES)
        if query["symbol"]:
            rankings[query["id"]]["dense+symbol"] = index.dense(query, query["symbol"])
    client.delete_collection(COLLECTION)

    RANKINGS_PATH.write_text(json.dumps({"rankings": rankings, "search_ms": times}) + "\n")
    print(f"Saved {RANKINGS_PATH}")


def pool() -> None:
    """What a judge has to read: the first ten of every variant, in random order."""
    rankings = json.loads(RANKINGS_PATH.read_text())["rankings"]
    articles = {article["id"]: article for article in read_rows(CORPUS_PATH)}
    rng = random.Random(0)
    for query in read_rows(QUERIES_PATH):
        found = {item for name in VARIANTS for item, _ in rankings[query["id"]][name]}
        print(f"\n## {query['id']}  {query['query']}")
        for item in rng.sample(sorted(found), len(found)):
            print(f"{item}  {articles[item]['title']}\n      {articles[item]['content'][:160]}")


def main() -> None:
    """Run one step."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0].strip())
    parser.add_argument("step", choices=["embed", "run", "pool"])
    step = parser.parse_args().step
    if step == "embed":
        asyncio.run(embed())
    elif step == "run":
        run()
    else:
        pool()


if __name__ == "__main__":
    main()
