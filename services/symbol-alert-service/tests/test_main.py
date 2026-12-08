"""Tests for the Symbol Alert Service health route."""

from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient

import app.redis as redis_module
from app.config import settings
from app.main import app
from app.rabbitmq.connection import RabbitMQConnection


@pytest.fixture
def client() -> TestClient:
    # Not used as a context manager: the lifespan (and its real connections)
    # does not run.
    return TestClient(app)


@pytest.fixture
def dependencies(monkeypatch: pytest.MonkeyPatch):
    """RabbitMQ and Redis both up; tests flip them to simulate an outage."""
    monkeypatch.setattr(settings, "enable_rabbitmq", True)
    rabbitmq = AsyncMock(return_value={"status": "healthy", "connected": True})
    monkeypatch.setattr(RabbitMQConnection, "health_check", rabbitmq)
    redis = MagicMock()
    redis.ping = AsyncMock(return_value=True)
    monkeypatch.setattr(redis_module, "redis_client", redis)
    return rabbitmq, redis


def test_health_ok_when_dependencies_are_up(client: TestClient, dependencies) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_health_503_when_redis_ping_fails(client: TestClient, dependencies) -> None:
    _, redis = dependencies
    redis.ping.side_effect = ConnectionError("redis down")
    response = client.get("/health")
    assert response.status_code == 503
    assert response.json()["checks"]["redis"] == "unhealthy"


def test_health_503_when_redis_was_never_connected(
    client: TestClient, dependencies, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(redis_module, "redis_client", None)
    response = client.get("/health")
    assert response.status_code == 503
    assert response.json()["checks"]["redis"] == "disconnected"


def test_health_503_when_rabbitmq_is_disconnected(client: TestClient, dependencies) -> None:
    rabbitmq, _ = dependencies
    rabbitmq.return_value = {"status": "disconnected", "connected": False}
    response = client.get("/health")
    assert response.status_code == 503
    assert response.json()["checks"]["rabbitmq"] == "disconnected"
