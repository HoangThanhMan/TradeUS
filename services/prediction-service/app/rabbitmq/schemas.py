"""
RabbitMQ message schemas for Prediction Service.
"""

from typing import Optional
from enum import Enum

from pydantic import BaseModel, Field


class EventType(str, Enum):
    """Event types for RabbitMQ messages."""
    
    # Price events (from collector-price via RabbitMQ)
    PRICE_UPDATE = "price.update"
    
    # Prediction events (outgoing via RabbitMQ)
    PREDICTION_CREATED = "prediction.created"


class PriceData(BaseModel):
    """Price data from collector-price service."""
    
    symbol: str = Field(..., description="Trading symbol")
    open: float = Field(..., description="Open price")
    high: float = Field(..., description="High price")
    low: float = Field(..., description="Low price")
    close: float = Field(..., description="Close price")
    volume: float = Field(..., description="Trading volume")
    timestamp: int = Field(..., description="Unix timestamp in milliseconds")


class PriceMessage(BaseModel):
    """Schema for incoming price messages."""
    
    symbol: str
    price: float
    priceChange: Optional[float] = None
    priceChangePercent: Optional[float] = None
    high: Optional[float] = None
    low: Optional[float] = None
    open: Optional[float] = None
    volume: Optional[float] = None
    quoteVolume: Optional[float] = None
    timestamp: int
    source: str
