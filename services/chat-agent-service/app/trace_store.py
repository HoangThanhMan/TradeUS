"""
One MongoDB record per chat turn, for ``scripts/trace_report.py`` and the daily limit.

A record holds counts, times and names. It never holds the question, the answer, the
arguments of a tool or the user, only a keyed hash of the user id.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
from dataclasses import asdict
from datetime import timedelta
from typing import Any

from pymongo.collection import Collection
from pymongo.errors import PyMongoError

from app import clock
from app.config import settings
from app.traces import AgentTrace, cost_usd

logger = logging.getLogger(__name__)

COLLECTION = "agent_traces"


class TraceStore:
    """Writes in the background, because an answer must not wait for it or fail with it."""

    def __init__(self, collection: Collection) -> None:
        self._collection = collection
        self._has_indexes = False

    def save(self, trace: AgentTrace, user_id: str | None) -> asyncio.Future[None]:
        """Write the record in a thread; there is no need to wait for the result."""
        record = _record(trace, user_id)
        return asyncio.get_running_loop().run_in_executor(None, self._insert, record)

    def tokens_today(self, user_id: str) -> int:
        """Tokens the user's answers took since midnight UTC; 0 while the store is down."""
        midnight = clock.utc_now().replace(hour=0, minute=0, second=0, microsecond=0)
        today = {"user_hash": user_hash(user_id), "created_at": {"$gte": midnight}}
        total = {"_id": None, "tokens": {"$sum": "$tokens"}}
        try:
            rows = list(self._collection.aggregate([{"$match": today}, {"$group": total}]))
        except PyMongoError as exc:
            logger.warning("Daily limit not checked: %s", type(exc).__name__)
            return 0
        return rows[0]["tokens"] if rows else 0

    def _insert(self, record: dict[str, Any]) -> None:
        try:
            if not self._has_indexes:
                self._collection.create_index("expires_at", expireAfterSeconds=0)
                self._collection.create_index([("user_hash", 1), ("created_at", 1)])
                self._has_indexes = True
            self._collection.insert_one(record)
        except Exception as exc:  # noqa: BLE001 - nobody waits for this thread
            logger.warning("Trace not saved: %s", type(exc).__name__)


def user_hash(user_id: str) -> str:
    """Tells users apart without naming them; useless to somebody without the key."""
    message = f"agent-traces:{user_id}".encode()
    return hmac.new(settings.jwt_secret.encode(), message, hashlib.sha256).hexdigest()[:16]


def _record(trace: AgentTrace, user_id: str | None) -> dict[str, Any]:
    now = clock.utc_now()
    usage = trace.usage
    return {
        "created_at": now,
        "expires_at": now + timedelta(days=settings.trace_ttl_days),
        "user_hash": user_hash(user_id) if user_id else None,
        "model": trace.model,
        "prompt_version": trace.prompt_version,
        "backend": trace.backend,
        "outcome": trace.outcome,
        "error": trace.error,
        "rounds": trace.rounds,
        "tools": [
            {"name": tool.name, "duration_ms": tool.duration_ms, "ok": tool.ok}
            for tool in trace.tool_calls
        ],
        "usage": asdict(usage),
        "tokens": usage.prompt + usage.output + usage.thoughts,
        "cost_usd": cost_usd(usage),
        "grounding": {
            "sources": len(trace.sources),
            "unverified": len(trace.unverified),
            "discarded": len(trace.discarded),
        },
        "first_text_ms": trace.first_text_ms,
        "total_ms": trace.total_ms,
    }
