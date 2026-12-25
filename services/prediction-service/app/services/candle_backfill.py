"""
Loads recent candles from Binance: at startup, and when the live stream missed some.

Uses the spot API because ``collector-price`` streams the spot market; mixing in
futures candles would put a jump in volume in the middle of the buffer.
"""

import asyncio
import logging
import time
from collections import defaultdict

import httpx

from app.ml.candle_buffer import candle_buffer

logger = logging.getLogger(__name__)

KLINES_URL = "https://api.binance.com/api/v3/klines"

# How often requests may ask Binance for a candle that is missing, and how long
# they wait: the chat agent gives a tool ten seconds.
RETRY_MS = 60_000
REQUEST_TIMEOUT_SECONDS = 5.0

_last_try: dict[str, int] = {}
_locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)


def _now_ms() -> int:
    """Current time in the unit Binance uses."""
    return int(time.time() * 1000)


async def is_current(symbol: str, interval: str) -> bool:
    """
    Whether the newest closed candle is here, after loading it if it is missing.

    The live stream normally delivers it. While ``collector-price`` or the broker is
    down, the first request after every hour loads it instead.
    """
    async with _locks[symbol]:
        now = _now_ms()
        if (
            candle_buffer.is_behind(symbol, interval, now)
            and now - _last_try.get(symbol, 0) >= RETRY_MS
        ):
            _last_try[symbol] = now
            await backfill([symbol], interval, timeout=REQUEST_TIMEOUT_SECONDS)
    return not candle_buffer.is_behind(symbol, interval, _now_ms())


async def backfill(
    symbols: list[str], interval: str = "1h", limit: int = 200, timeout: float = 10.0
) -> dict[str, int]:
    """
    Merge the latest closed candles of each symbol into the buffer.

    Never raises: without Binance the service still starts and fills up from the
    live stream. Returns the number of candles loaded per symbol.
    """
    async with httpx.AsyncClient(timeout=timeout) as client:
        counts = await asyncio.gather(
            *(_load(client, symbol, interval, limit) for symbol in symbols)
        )
    return dict(zip(symbols, counts, strict=True))


async def _load(
    client: httpx.AsyncClient, symbol: str, interval: str, limit: int
) -> int:
    """Load one symbol; 0 when Binance cannot be used."""
    try:
        response = await client.get(
            KLINES_URL,
            params={"symbol": symbol, "interval": interval, "limit": limit},
        )
        response.raise_for_status()
        now = _now_ms()
        candles = [
            {
                "openTime": int(row[0]),
                "open": float(row[1]),
                "high": float(row[2]),
                "low": float(row[3]),
                "close": float(row[4]),
                "volume": float(row[5]),
                "isClosed": True,
            }
            for row in response.json()
            if int(row[6]) < now  # the last row is usually still open
        ]
    except (httpx.HTTPError, ValueError, TypeError, LookupError) as exc:
        logger.warning("Backfill failed for %s/%s: %s", symbol, interval, exc)
        return 0

    candle_buffer.merge(symbol, interval, candles)
    return len(candles)
