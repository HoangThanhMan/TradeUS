from unittest.mock import AsyncMock, MagicMock

import pytest

from tradeus_common import rabbitmq
from tradeus_common.rabbitmq import RabbitMQConnection, redact_url


@pytest.fixture(autouse=True)
def reset_connection():
    """The class holds process-wide state; give every test a clean slate."""
    RabbitMQConnection._url = None
    RabbitMQConnection._connection = None
    RabbitMQConnection._channel = None
    yield
    RabbitMQConnection._url = None
    RabbitMQConnection._connection = None
    RabbitMQConnection._channel = None


def fake_connection():
    channel = MagicMock(is_closed=False)
    channel.set_qos = AsyncMock()
    channel.close = AsyncMock()
    connection = MagicMock(is_closed=False)
    connection.channel = AsyncMock(return_value=channel)
    connection.close = AsyncMock()
    return connection, channel


@pytest.fixture
def connect_robust(monkeypatch):
    connection, channel = fake_connection()
    mock = AsyncMock(return_value=connection)
    monkeypatch.setattr(rabbitmq.aio_pika, "connect_robust", mock)
    return mock, connection, channel


class TestRedactUrl:
    def test_hides_password(self):
        assert redact_url("amqp://user:s3cret@rabbitmq:5672/") == "amqp://user:***@rabbitmq:5672/"

    def test_keeps_url_without_password(self):
        assert redact_url("amqp://rabbitmq:5672") == "amqp://rabbitmq:5672"


async def test_connect_requires_configure():
    with pytest.raises(RuntimeError, match="configure"):
        await RabbitMQConnection.connect()


async def test_connect_once_and_reuse(connect_robust):
    mock, connection, _ = connect_robust
    RabbitMQConnection.configure("amqp://u:p@host/", connection_name="svc")

    first = await RabbitMQConnection.connect()
    second = await RabbitMQConnection.connect()

    assert first is second is connection
    mock.assert_awaited_once_with(
        "amqp://u:p@host/", timeout=30, client_properties={"connection_name": "svc"}
    )


async def test_connect_does_not_log_the_password(connect_robust, caplog):
    RabbitMQConnection.configure("amqp://u:s3cret@host/")
    with caplog.at_level("INFO"):
        await RabbitMQConnection.connect()
    assert "s3cret" not in caplog.text
    assert "u:***@host" in caplog.text


async def test_channel_gets_prefetch_and_is_reused(connect_robust):
    _, connection, channel = connect_robust
    RabbitMQConnection.configure("amqp://host/", prefetch_count=25)

    assert await RabbitMQConnection.get_channel() is channel
    assert await RabbitMQConnection.get_channel() is channel
    connection.channel.assert_awaited_once()
    channel.set_qos.assert_awaited_once_with(prefetch_count=25)


async def test_health_follows_connection_state(connect_robust):
    _, connection, _ = connect_robust
    RabbitMQConnection.configure("amqp://host/")

    assert await RabbitMQConnection.health_check() == {"status": "disconnected", "connected": False}
    await RabbitMQConnection.connect()
    assert await RabbitMQConnection.health_check() == {"status": "healthy", "connected": True}
    assert RabbitMQConnection.is_connected()

    connection.is_closed = True
    assert not RabbitMQConnection.is_connected()


async def test_close_releases_channel_and_connection(connect_robust):
    _, connection, channel = connect_robust
    RabbitMQConnection.configure("amqp://host/")
    await RabbitMQConnection.get_channel()

    await RabbitMQConnection.close()

    channel.close.assert_awaited_once()
    connection.close.assert_awaited_once()
    assert not RabbitMQConnection.is_connected()
