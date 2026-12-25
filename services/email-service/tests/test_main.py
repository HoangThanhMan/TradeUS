"""Tests for the Email Service health route."""

from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.main import app
from app.rabbitmq.connection import RabbitMQConnection


@pytest.fixture
def client() -> TestClient:
    # Not used as a context manager: the lifespan (and its real RabbitMQ
    # connection) does not run.
    return TestClient(app)


@pytest.fixture
def rabbitmq(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    monkeypatch.setattr(settings, "enable_rabbitmq", True)
    check = AsyncMock(return_value={"status": "healthy", "connected": True})
    monkeypatch.setattr(RabbitMQConnection, "health_check", check)
    return check


def test_health_ok_when_rabbitmq_is_up(client: TestClient, rabbitmq: AsyncMock) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert response.json()["checks"]["rabbitmq"] == "healthy"


def test_health_503_when_rabbitmq_is_disconnected(client: TestClient, rabbitmq: AsyncMock) -> None:
    rabbitmq.return_value = {"status": "disconnected", "connected": False}
    response = client.get("/health")
    assert response.status_code == 503
    assert response.json()["status"] == "degraded"
    assert response.json()["checks"]["rabbitmq"] == "disconnected"


def test_health_ok_when_rabbitmq_is_disabled(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "enable_rabbitmq", False)
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["checks"]["rabbitmq"] == "disabled"
