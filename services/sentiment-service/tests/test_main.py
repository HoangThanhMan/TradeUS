"""
Basic tests for Sentiment Service endpoints.
"""

from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.database import Database
from app.main import app
from app.rabbitmq import RabbitMQConnection


@pytest.fixture
def client() -> TestClient:
    """Create test client."""
    return TestClient(app)


@pytest.fixture
def dependencies(monkeypatch: pytest.MonkeyPatch):
    """
    Stub MongoDB and RabbitMQ so the health routes can be tested without
    either running. Tests flip the stubs to simulate an outage.
    """
    db = AsyncMock(return_value=True)
    rabbitmq = AsyncMock(return_value={"status": "healthy", "connected": True})
    monkeypatch.setattr(settings, "enable_rabbitmq", True)
    monkeypatch.setattr(Database, "health_check", db)
    monkeypatch.setattr(RabbitMQConnection, "health_check", rabbitmq)
    return db, rabbitmq


class TestCollection:
    """Collecting by hand."""

    def test_reddit_without_credentials_says_what_is_missing(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """It used to answer that 'NoneType' has no attribute 'collect_and_store'."""
        monkeypatch.setattr(settings, "reddit_client_id", "")

        response = client.post("/collect/reddit")

        assert response.status_code == 503
        assert response.json()["detail"] == "Reddit credentials are not configured"


class TestRootEndpoints:
    """Tests for root endpoints."""

    def test_root(self, client: TestClient) -> None:
        """Test root endpoint."""
        response = client.get("/")
        assert response.status_code == 200
        data = response.json()
        assert data["service"] == "sentiment-service"
        assert "version" in data

    def test_info(self, client: TestClient) -> None:
        """Test info endpoint."""
        response = client.get("/info")
        assert response.status_code == 200
        data = response.json()
        assert "features" in data
        assert "endpoints" in data

    def test_info_does_not_claim_a_mock_reddit_source(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Without credentials nothing is collected from Reddit, not even mock posts."""
        monkeypatch.setattr(settings, "reddit_client_id", "")

        features = client.get("/info").json()["features"]

        assert features["reddit_collector"] == "not configured"


class TestHealthEndpoints:
    """Tests for health check endpoints."""

    def test_health_ok_when_dependencies_are_up(self, client: TestClient, dependencies) -> None:
        response = client.get("/health")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "ok"
        assert data["checks"]["mongodb"] == "healthy"
        assert data["checks"]["rabbitmq"] == "healthy"
        assert "timestamp" in data

    def test_health_degraded_when_mongodb_is_down(self, client: TestClient, dependencies) -> None:
        db, _ = dependencies
        db.return_value = False

        response = client.get("/health")
        assert response.status_code == 503
        data = response.json()
        assert data["status"] == "degraded"
        assert data["checks"]["mongodb"] == "unhealthy"

    def test_health_degraded_when_rabbitmq_check_raises(self, client: TestClient, dependencies) -> None:
        _, rabbitmq = dependencies
        rabbitmq.side_effect = ConnectionError("broker down")

        response = client.get("/health")
        assert response.status_code == 503
        data = response.json()
        assert data["status"] == "degraded"
        assert data["checks"]["rabbitmq"] == "unhealthy"

    def test_ready_when_dependencies_are_up(self, client: TestClient, dependencies) -> None:
        response = client.get("/ready")
        assert response.status_code == 200
        assert response.json() == {"status": "ready", "mongodb": "ready", "rabbitmq": "ready"}

    def test_not_ready_when_rabbitmq_is_disconnected(self, client: TestClient, dependencies) -> None:
        _, rabbitmq = dependencies
        rabbitmq.return_value = {"status": "disconnected", "connected": False}

        data = client.get("/ready").json()
        assert data["status"] == "not_ready"
        assert data["rabbitmq"] == "not_ready"
        assert data["mongodb"] == "ready"

    def test_live(self, client: TestClient) -> None:
        """Test liveness endpoint."""
        response = client.get("/live")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "alive"


class TestSentimentBackendReport:
    """/health says who will answer, including when nobody can."""

    @pytest.mark.parametrize(
        "mock,key,expected",
        [(True, "", "mock"), (False, "a-key", "gemini"), (False, "", "none")],
    )
    def test_effective_backend(
        self, client: TestClient, dependencies, monkeypatch, mock, key, expected
    ) -> None:
        monkeypatch.setattr(settings, "use_mock_llm", mock)
        monkeypatch.setattr(settings, "gemini_api_key", key)
        monkeypatch.setattr(settings, "sentiment_backend", "gemini")

        backend = client.get("/health").json()["sentiment_backend"]

        assert backend["effective"] == expected
