"""
Scores collected articles that have no sentiment yet.

Shared by the scheduler and the /collect routes. An article stays pending until
it has a real score, so an outage delays scores instead of faking them.
"""

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from app.config import settings
from app.database import Database
from app.models.schemas import DataSourceType, NewsInput, SentimentResponse
from app.services.gemini_client import InvalidSentimentOutput, SentimentUnavailable
from app.services.sentiment_service import SentimentService

logger = logging.getLogger(__name__)

# An article Gemini cannot score would otherwise use quota in every sweep.
MAX_ATTEMPTS = 3

# Older articles are scored but not published: publishing can trigger alerts.
PUBLISH_MAX_AGE = timedelta(hours=24)

# The scheduler and a manual request must not score the same article twice.
_sweep_lock = asyncio.Lock()


async def analyze_pending(source: DataSourceType | None, limit: int) -> int:
    """Score up to ``limit`` pending articles, newest first; returns how many."""
    async with _sweep_lock:
        return await _sweep(source, limit)


async def _sweep(source: DataSourceType | None, limit: int) -> int:
    collection = Database.get_collection("collected_news")
    service = SentimentService()

    query: dict[str, Any] = {
        "analyzed": False,
        "analysis_attempts": {"$not": {"$gte": MAX_ATTEMPTS}},
    }
    if source:
        query["source"] = source.value
    docs = (
        await collection.find(query)
        .sort("collected_at", -1)
        .limit(limit)
        .to_list(length=limit)
    )

    analyzed = 0
    for doc in docs:
        try:
            result = await service.analyze_and_save(
                NewsInput(
                    title=doc["title"],
                    content=doc["content"],
                    link=doc["link"],
                    published_date=doc["published_at"],
                    symbol_hint=(doc.get("metadata") or {}).get("symbol"),
                )
            )
        except (InvalidSentimentOutput, ValueError, KeyError) as exc:
            # ValueError covers articles that fail input validation.
            logger.warning("Cannot score article %s: %s", doc["_id"], exc)
            await collection.update_one(
                {"_id": doc["_id"]}, {"$inc": {"analysis_attempts": 1}}
            )
            continue
        except SentimentUnavailable as exc:
            logger.warning(
                "Stopping the sweep, %d articles stay pending: %s",
                len(docs) - analyzed,
                exc,
            )
            break

        await collection.update_one(
            {"_id": doc["_id"]},
            {"$set": {"analyzed": True, "sentiment_id": result.id}},
        )
        analyzed += 1
        if _is_recent(result.published):
            await _publish(result)

    return analyzed


def _is_recent(published: datetime) -> bool:
    """Whether the article is fresh enough to notify anyone about."""
    if published.tzinfo is None:  # MongoDB returns naive UTC
        published = published.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - published <= PUBLISH_MAX_AGE


async def _publish(result: SentimentResponse) -> None:
    """Publish a result to RabbitMQ; a broker problem must not lose the score."""
    if not settings.enable_rabbitmq:
        return
    try:
        from app.rabbitmq import get_publisher

        publisher = await get_publisher()
        await publisher.publish_sentiment_result(
            sentiment_id=result.id,
            symbol=result.symbol,
            sentiment=result.sentiment,
            emotion=result.emotion,
            reason=result.reason,
            title=result.title,
            link=result.link,
            published=result.published,
        )
    except Exception as exc:
        logger.error("Error publishing sentiment result: %s", exc)
