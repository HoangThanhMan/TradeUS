"""Tests for the alert email: news titles and links are text by strangers."""

import asyncio
import json
from unittest.mock import AsyncMock

import pytest

from app.rabbitmq.connection import RabbitMQConnection
from app.services.alert_dispatcher import _publish_email_request


@pytest.fixture
def send(monkeypatch: pytest.MonkeyPatch):
    """Publish an alert email and return the body that was put on the queue."""
    exchange = AsyncMock()
    monkeypatch.setattr(
        RabbitMQConnection, "declare_exchange", AsyncMock(return_value=exchange)
    )

    def publish(title: str, reason: str, link: str) -> str:
        asyncio.run(
            _publish_email_request(
                "a@example.com", "user-1", "BTCUSDT", -0.9, title, reason, link
            )
        )
        message = exchange.publish.await_args.args[0]
        return json.loads(message.body)["data"]["body"]

    return publish


def test_an_article_is_shown_with_its_link(send) -> None:
    body = send("ETF outflows & fear", "Funds left.", "https://example.com/a?b=1&c=2")

    assert "ETF outflows &amp; fear" in body
    assert '<a href="https://example.com/a?b=1&amp;c=2">' in body


def test_markup_in_an_article_stays_text(send) -> None:
    body = send(
        '<a href="https://evil.example">Claim your coins</a>',
        '<img src="https://evil.example/p.png">',
        'https://example.com/"><script>x</script>',
    )

    assert "<a href=\"https://evil.example" not in body
    assert "<img" not in body
    assert "<script" not in body


def test_only_web_links_are_clickable(send) -> None:
    assert "<a " not in send("Title", "Reason", "javascript:alert(1)")
