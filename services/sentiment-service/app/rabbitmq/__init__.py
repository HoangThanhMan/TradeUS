"""
RabbitMQ module for Sentiment Service.
The service only publishes: results and alerts go out on sentiment.exchange.
"""

from app.rabbitmq.connection import RabbitMQConnection
from app.rabbitmq.publisher import SentimentPublisher, get_publisher
from app.rabbitmq.schemas import (
    BaseMessage,
    SentimentResultMessage,
    SentimentAlertMessage,
)

__all__ = [
    "RabbitMQConnection",
    "SentimentPublisher",
    "get_publisher",
    "BaseMessage",
    "SentimentResultMessage",
    "SentimentAlertMessage",
]
