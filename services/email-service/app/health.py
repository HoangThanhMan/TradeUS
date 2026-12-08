"""
Health check endpoints for Email Service.
"""

from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Response, status

from app.config import settings

router = APIRouter(tags=["Health"])


@router.get("/health")
async def health_check(response: Response) -> dict[str, Any]:
    """Health check endpoint."""
    rabbitmq_status = "disabled"
    if settings.enable_rabbitmq:
        try:
            from app.rabbitmq.connection import RabbitMQConnection

            health = await RabbitMQConnection.health_check()
            rabbitmq_status = health.get("status", "unknown")
        except Exception:
            rabbitmq_status = "unhealthy"

    all_healthy = rabbitmq_status in ("healthy", "disabled")
    # 503 when a hard dependency is down, so Docker healthchecks and
    # depends_on: service_healthy see it; the body still says which one.
    if not all_healthy:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    return {
        "status": "ok" if all_healthy else "degraded",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "checks": {
            "service": "healthy",
            "rabbitmq": rabbitmq_status,
            "email_strategy": settings.email_strategy,
        },
    }
