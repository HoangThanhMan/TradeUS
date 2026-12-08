"""
Health check endpoints for Symbol Subscription Service.
"""

from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Response, status

from app.config import settings
from app.database import Database

router = APIRouter(tags=["Health"])


@router.get("/health")
async def health_check(response: Response) -> dict[str, Any]:
    db_healthy = await Database.health_check()
    # 503 when a hard dependency is down, so Docker healthchecks and
    # depends_on: service_healthy see it; the body still says which one.
    if not db_healthy:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return {
        "status": "ok" if db_healthy else "degraded",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "checks": {
            "service": "healthy",
            "mongodb": "healthy" if db_healthy else "unhealthy",
        },
    }
