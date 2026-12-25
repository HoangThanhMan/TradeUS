"""
RabbitMQ consumer for receiving price data from collector-price.
Triggers predictions when new data arrives.
"""

import asyncio
import json
import logging
from typing import Optional

from aio_pika import IncomingMessage, ExchangeType

from app.config import settings
from app.rabbitmq.connection import RabbitMQConnection
from app.ml.candle_buffer import (
    MIN_CANDLES,
    MODEL_INTERVAL,
    candle_buffer,
    parse_closed_candle,
)
from app.ml.model_manager import model_manager
from app.services.candle_backfill import backfill

logger = logging.getLogger(__name__)


# Exchange and queue names - Must match collector-price service
# Collector publishes to exchange="tradex.prices" with routing_key="price.{symbol}"
PRICE_EXCHANGE = "tradex.prices"
PRICE_QUEUE = "prediction.price.queue"
PRICE_ROUTING_KEY = "price.#"  # Match: price.btcusdt, price.ethusdt, etc.


class PredictionConsumer:
    """
    Consumer for processing incoming price messages from collector-price.
    Automatically triggers predictions when sufficient data is available.
    """
    
    def __init__(self) -> None:
        """Initialize the consumer."""
        self._running = False
        self._tasks: list[asyncio.Task] = []
        self._publisher = None
    
    async def start(self) -> None:
        """Start consuming messages from price queues."""
        if self._running:
            logger.warning("Consumer already running")
            return
        
        self._running = True
        
        try:
            # Get publisher for sending predictions
            from app.rabbitmq.publisher import get_publisher
            self._publisher = await get_publisher()
            
            # Start price consumer (subscribe to collector-price via RabbitMQ)
            price_task = asyncio.create_task(
                self._consume_price_updates(),
                name="price_consumer"
            )
            self._tasks.append(price_task)
            
            logger.info("RabbitMQ price consumer started")
            
        except Exception as e:
            logger.error(f"Failed to start consumers: {e}")
            self._running = False
            raise
    
    async def stop(self) -> None:
        """Stop all consumers."""
        self._running = False
        
        for task in self._tasks:
            if not task.done():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
        
        self._tasks.clear()
        logger.info("RabbitMQ consumers stopped")
    
    async def _consume_price_updates(self) -> None:
        """Consume real-time price updates from collector-price."""
        try:
            channel = await RabbitMQConnection.get_channel()
            
            # Declare exchange and queue
            exchange = await channel.declare_exchange(
                PRICE_EXCHANGE,
                ExchangeType.TOPIC,
                durable=True,
            )
            
            queue = await channel.declare_queue(
                PRICE_QUEUE,
                durable=True,
                arguments={
                    "x-message-ttl": 60000,  # 1 minute TTL
                },
            )
            
            await queue.bind(exchange, PRICE_ROUTING_KEY)
            
            logger.info(f"Listening for price updates on {PRICE_QUEUE}")
            
            async with queue.iterator() as queue_iter:
                async for message in queue_iter:
                    if not self._running:
                        break
                    await self._process_price_message(message)
                    
        except asyncio.CancelledError:
            logger.info("Price consumer cancelled")
        except Exception as e:
            logger.error(f"Price consumer error: {e}")
            if self._running:
                # Retry after delay
                await asyncio.sleep(5)
                asyncio.create_task(self._consume_price_updates())
    
    async def _process_price_message(self, message: IncomingMessage) -> None:
        """
        Store a closed candle and, when enabled, publish a prediction.

        The exchange carries every update of a candle plus one-second ticks;
        parse_closed_candle drops all of those.
        """
        async with message.process():
            try:
                parsed = parse_closed_candle(json.loads(message.body.decode()))
                if parsed is None:
                    return

                symbol, interval, candle = parsed
                if not candle_buffer.add(symbol, interval, candle):
                    return

                # A gap or a failed startup backfill leaves a short history.
                # Reload it rather than wait days for it to grow back.
                if (
                    interval == MODEL_INTERVAL
                    and len(candle_buffer.candles(symbol, interval)) < MIN_CANDLES
                ):
                    await backfill([symbol], interval)

                # Only auto-predict if enabled in config
                if settings.auto_predict and model_manager.can_predict(symbol, interval):
                    prediction = model_manager.predict(symbol, interval)
                    if self._publisher:
                        await self._publisher.publish_prediction(prediction)
                
            except json.JSONDecodeError:
                logger.warning("Invalid JSON in price message")
            except Exception as e:
                logger.error(f"Error processing price message: {e}")


# Consumer singleton
_consumer: Optional[PredictionConsumer] = None


async def get_consumer() -> PredictionConsumer:
    """Get or create the consumer singleton."""
    global _consumer
    if _consumer is None:
        _consumer = PredictionConsumer()
    return _consumer
