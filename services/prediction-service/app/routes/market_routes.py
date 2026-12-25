"""
Measured market data from the closed-candle buffer.

Kept apart from ``prediction_routes`` because it needs no model, and because
these are facts while the prediction is an experiment.
"""

from datetime import datetime, timezone

import numpy as np
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from app.ml.candle_buffer import INTERVAL_MS, candle_buffer
from app.ml.indicators import TechnicalIndicatorCalculator

router = APIRouter(prefix="/market", tags=["Market"])

INTERVAL = "1h"
HOURS = 24


class MarketSnapshot(BaseModel):
    """The last 24 hours of one symbol, from closed hourly candles."""

    symbol: str
    interval: str
    as_of: str  # close time of the newest candle, UTC
    last_close: float
    change_24h_pct: float
    high_24h: float
    low_24h: float
    rsi_14: float
    volatility_24h_pct: float  # standard deviation of the hourly log returns
    candles: int


@router.get("/snapshot", response_model=MarketSnapshot)
async def get_market_snapshot(
    symbol: str = Query(description="Trading symbol, e.g. ETHUSDT"),
) -> MarketSnapshot:
    """Price change, range, RSI and volatility over the last 24 hours."""
    symbol = symbol.upper()
    candles = candle_buffer.candles(symbol, INTERVAL)
    if not candles:
        raise HTTPException(status_code=404, detail=f"No candles for {symbol}")
    if len(candles) <= HOURS:
        raise HTTPException(
            status_code=503,
            detail=(
                f"Not enough history for {symbol}: "
                f"need {HOURS + 1} candles, have {len(candles)}"
            ),
        )

    closes = np.array([c["close"] for c in candles])
    day = candles[-HOURS:]
    as_of_ms = candles[-1]["openTime"] + INTERVAL_MS[INTERVAL]

    return MarketSnapshot(
        symbol=symbol,
        interval=INTERVAL,
        as_of=datetime.fromtimestamp(as_of_ms / 1000, tz=timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        ),
        last_close=closes[-1],
        change_24h_pct=round((closes[-1] / closes[-1 - HOURS] - 1) * 100, 4),
        high_24h=max(c["high"] for c in day),
        low_24h=min(c["low"] for c in day),
        rsi_14=round(TechnicalIndicatorCalculator.calculate_rsi(closes), 2),
        volatility_24h_pct=round(
            float(np.std(np.diff(np.log(closes[-1 - HOURS :])))) * 100, 4
        ),
        candles=len(candles),
    )
