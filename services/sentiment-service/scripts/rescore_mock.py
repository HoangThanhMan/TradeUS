"""
Queue articles that only have a keyword score, so Gemini scores them.

    python -m scripts.rescore_mock            # count only
    python -m scripts.rescore_mock --apply    # mark them as not analysed

Reads MONGODB_URL and MONGODB_DATABASE like the service. The scheduler then
scores the articles at the pace the quota allows. Old records are kept; the API
does not return them.
"""

import argparse
import asyncio
from typing import Any

from motor.motor_asyncio import AsyncIOMotorClient

from app.config import settings
from app.repositories.sentiment_repository import NOT_REAL_BACKENDS


async def rescore(db: Any, apply: bool) -> int:
    """Return the number of affected articles; change them only with ``apply``."""
    fake_ids = [
        str(record["_id"])
        async for record in db["sentiments"].find(
            {"backend": {"$in": NOT_REAL_BACKENDS}}, {"_id": 1}
        )
    ]
    query = {"analyzed": True, "sentiment_id": {"$in": fake_ids}}
    if apply:
        result = await db["collected_news"].update_many(
            query, {"$set": {"analyzed": False}, "$unset": {"analysis_attempts": ""}}
        )
        return result.modified_count
    return await db["collected_news"].count_documents(query)


async def main() -> None:
    """CLI entry point."""
    parser = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    parser.add_argument("--apply", action="store_true", help="write the change")
    args = parser.parse_args()

    client = AsyncIOMotorClient(settings.mongodb_url)
    try:
        count = await rescore(client[settings.mongodb_database], args.apply)
    finally:
        client.close()

    if args.apply:
        print(f"Queued {count} articles in '{settings.mongodb_database}'.")
    else:
        print(
            f"{count} articles in '{settings.mongodb_database}' have a keyword score. "
            "Nothing changed; add --apply to queue them."
        )


if __name__ == "__main__":
    asyncio.run(main())
