"""
RabbitMQ connection for symbol-alert-service.

The implementation is shared by all Python services (packages/py-common,
`tradeus_common.rabbitmq`); this module only points it at this service's
broker, so callers keep importing `RabbitMQConnection` from here.
"""

from tradeus_common.rabbitmq import RabbitMQConnection

from app.config import settings

RabbitMQConnection.configure(
    settings.rabbitmq_url,
    connection_name=settings.service_name,
)

__all__ = ["RabbitMQConnection"]
