"""Tests for the Symbol Subscription Service health route."""

from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app.database import Database
from app.main import app


@pytest.fixture
def client() -> TestClient:
    # Not used as a context manager: the lifespan (and its real MongoDB
    # connection) does not run.
    return TestClient(app)


@pytest.fixture
def mongodb(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    check = AsyncMock(return_value=True)
    monkeypatch.setattr(Database, "health_check", check)
    return check


def test_health_ok_when_mongodb_is_up(client: TestClient, mongodb: AsyncMock) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_health_503_when_mongodb_is_down(client: TestClient, mongodb: AsyncMock) -> None:
    mongodb.return_value = False
    response = client.get("/health")
    assert response.status_code == 503
    assert response.json()["status"] == "degraded"
    assert response.json()["checks"]["mongodb"] == "unhealthy"
