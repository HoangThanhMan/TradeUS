"""
One RabbitMQ connection and channel per process, shared by every publisher and
consumer of a service.

Each service calls ``RabbitMQConnection.configure(...)`` once, from its own
``app/rabbitmq/connection.py``, with the URL from its settings. After that the
rest of the service uses the class methods exactly as before.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, ClassVar, Optional
from urllib.parse import urlsplit, urlunsplit

import aio_pika
from aio_pika import ExchangeType
from aio_pika.abc import (
    AbstractChannel,
    AbstractExchange,
    AbstractQueue,
    AbstractRobustConnection,
)

logger = logging.getLogger(__name__)


def redact_url(url: str) -> str:
    """Hide the password in an AMQP URL so it can be logged."""
    parts = urlsplit(url)
    if parts.password is None:
        return url
    host = parts.hostname or ""
    if parts.port is not None:
        host = f"{host}:{parts.port}"
    netloc = f"{parts.username}:***@{host}" if parts.username else f"***@{host}"
    return urlunsplit(parts._replace(netloc=netloc))


class RabbitMQConnection:
    """Process-wide robust connection plus one channel, created lazily."""

    _url: ClassVar[Optional[str]] = None
    _connection_name: ClassVar[Optional[str]] = None
    _prefetch_count: ClassVar[int] = 10
    _connect_timeout: ClassVar[float] = 30

    _connection: ClassVar[Optional[AbstractRobustConnection]] = None
    _channel: ClassVar[Optional[AbstractChannel]] = None
    _lock: ClassVar[asyncio.Lock] = asyncio.Lock()

    @classmethod
    def configure(
        cls,
        url: str,
        *,
        connection_name: Optional[str] = None,
        prefetch_count: int = 10,
        connect_timeout: float = 30,
    ) -> None:
        """Set where to connect. Call before the first ``connect()``."""
        cls._url = url
        cls._connection_name = connection_name
        cls._prefetch_count = prefetch_count
        cls._connect_timeout = connect_timeout

    @classmethod
    async def connect(cls) -> AbstractRobustConnection:
        if cls._url is None:
            raise RuntimeError("RabbitMQConnection.configure() was not called")

        async with cls._lock:
            if cls._connection is None or cls._connection.is_closed:
                logger.info("Connecting to RabbitMQ at %s", redact_url(cls._url))
                kwargs: dict[str, Any] = {"timeout": cls._connect_timeout}
                if cls._connection_name:
                    # Shows up in the RabbitMQ management UI next to the connection.
                    kwargs["client_properties"] = {"connection_name": cls._connection_name}
                cls._connection = await aio_pika.connect_robust(cls._url, **kwargs)
                logger.info("Connected to RabbitMQ")
            return cls._connection

    @classmethod
    async def get_channel(cls) -> AbstractChannel:
        connection = await cls.connect()
        async with cls._lock:
            if cls._channel is None or cls._channel.is_closed:
                cls._channel = await connection.channel()
                await cls._channel.set_qos(prefetch_count=cls._prefetch_count)
                logger.info("Opened RabbitMQ channel")
            return cls._channel

    @classmethod
    async def close(cls) -> None:
        async with cls._lock:
            if cls._channel is not None and not cls._channel.is_closed:
                await cls._channel.close()
            cls._channel = None
            if cls._connection is not None and not cls._connection.is_closed:
                await cls._connection.close()
                logger.info("Closed RabbitMQ connection")
            cls._connection = None

    @classmethod
    async def declare_exchange(
        cls,
        name: str,
        exchange_type: ExchangeType = ExchangeType.TOPIC,
        durable: bool = True,
    ) -> AbstractExchange:
        channel = await cls.get_channel()
        return await channel.declare_exchange(name, exchange_type, durable=durable)

    @classmethod
    async def declare_queue(
        cls,
        name: str,
        durable: bool = True,
        arguments: Optional[dict[str, Any]] = None,
    ) -> AbstractQueue:
        channel = await cls.get_channel()
        return await channel.declare_queue(name, durable=durable, arguments=arguments)

    @classmethod
    def is_connected(cls) -> bool:
        return cls._connection is not None and not cls._connection.is_closed

    @classmethod
    async def health_check(cls) -> dict[str, Any]:
        if cls.is_connected():
            return {"status": "healthy", "connected": True}
        return {"status": "disconnected", "connected": False}
