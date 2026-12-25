"""
Measured market data from the closed-candle buffer.

Kept apart from ``prediction_routes`` because it needs no model, and because
these are facts while the prediction is an experiment.
"""

import numpy as np
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from app.config import settings
from app.ml.candle_buffer import candle_buffer
from app.ml.indicators import TechnicalIndicatorCalculator
from app.services.candle_backfill import is_current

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
    if symbol not in settings.backfill_symbols_list and not candle_buffer.candles(
        symbol, INTERVAL
    ):
        raise HTTPException(status_code=404, detail=f"No candles for {symbol}")

    current = await is_current(symbol, INTERVAL)
    candles = candle_buffer.candles(symbol, INTERVAL)
    if len(candles) <= HOURS:
        raise HTTPException(
            status_code=503,
            detail=(
                f"Not enough history for {symbol}: "
                f"need {HOURS + 1} candles, have {len(candles)}"
            ),
        )

    as_of = candle_buffer.as_of(symbol, INTERVAL)
    if not current:
        raise HTTPException(
            status_code=503, detail=f"No new prices for {symbol} since {as_of}"
        )

    closes = np.array([c["close"] for c in candles])
    day = candles[-HOURS:]

    return MarketSnapshot(
        symbol=symbol,
        interval=INTERVAL,
        as_of=as_of,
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
