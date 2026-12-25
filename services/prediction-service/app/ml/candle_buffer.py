"""
Closed-candle history per symbol and interval.

Deliberately free of torch, like ``app.ml.indicators``: the market snapshot and
the unit tests use it without the ML runtime.
"""

import logging
from datetime import datetime, timezone
from typing import Any

from app.config import settings

logger = logging.getLogger(__name__)

# The only pair the checkpoint was trained on.
MODEL_SYMBOL = "BTCUSDT"
MODEL_INTERVAL = "1h"

# RSI and MACD are recursive, so they match the training values only after a
# warm-up. With 150 candles the first row of the 24-candle window has 126
# candles behind it.
MIN_CANDLES = 150

_MINUTE_MS = 60_000
INTERVAL_MS = {
    "1m": _MINUTE_MS,
    "5m": 5 * _MINUTE_MS,
    "15m": 15 * _MINUTE_MS,
    "30m": 30 * _MINUTE_MS,
    "1h": 60 * _MINUTE_MS,
    "2h": 120 * _MINUTE_MS,
    "4h": 240 * _MINUTE_MS,
    "1d": 1440 * _MINUTE_MS,
    "1w": 10080 * _MINUTE_MS,
}


def parse_closed_candle(
    message: dict[str, Any],
) -> tuple[str, str, dict[str, Any]] | None:
    """
    Turn a ``collector-price`` message into ``(symbol, interval, candle)``.

    Returns None for anything that is not a finished candle: the collector
    publishes every update of a candle and one-second ticks on the same exchange.
    """
    if message.get("isClosed") is not True:
        return None

    symbol = str(message.get("symbol") or "").upper()
    interval = message.get("interval")
    if not symbol or not interval or not message.get("openTime"):
        logger.warning("Skipping closed candle without symbol, interval or openTime")
        return None

    try:
        candle = {
            "openTime": int(message["openTime"]),
            "isClosed": True,
            **{
                key: float(message[key])
                for key in ("open", "high", "low", "close", "volume")
            },
        }
    except (KeyError, TypeError, ValueError):
        logger.warning("Skipping malformed candle for %s/%s", symbol, interval)
        return None

    if candle["close"] <= 0:
        logger.warning("Skipping candle without a price for %s/%s", symbol, interval)
        return None
    return symbol, interval, candle


class CandleBuffer:
    """Keeps the newest ``maxlen`` closed candles of every symbol and interval."""

    def __init__(self, maxlen: int = 200) -> None:
        self._maxlen = maxlen
        self._candles: dict[tuple[str, str], list[dict[str, Any]]] = {}

    def add(self, symbol: str, interval: str, candle: dict[str, Any]) -> bool:
        """Append a candle. Returns False when it is unfinished or not newer."""
        if candle.get("isClosed") is not True:
            return False

        stored = self._candles.get((symbol, interval), [])
        if stored and candle["openTime"] <= stored[-1]["openTime"]:
            return False

        self.merge(symbol, interval, [candle])
        return True

    def merge(self, symbol: str, interval: str, candles: list[dict[str, Any]]) -> None:
        """Insert closed candles of any age, for example backfilled history."""
        stored = self._candles.get((symbol, interval), [])
        by_time = {c["openTime"]: c for c in [*stored, *candles]}
        if by_time:
            self._candles[(symbol, interval)] = [
                by_time[t] for t in sorted(by_time)[-self._maxlen :]
            ]

    def candles(self, symbol: str, interval: str) -> list[dict[str, Any]]:
        """
        The unbroken run of candles that ends at the newest one, oldest first.

        Candles before a gap are left out: a return computed across missing
        hours is not a one-hour return.
        """
        stored = self._candles.get((symbol, interval), [])
        step = INTERVAL_MS.get(interval)
        start = max(len(stored) - 1, 0)
        while (
            start > 0
            and stored[start]["openTime"] - stored[start - 1]["openTime"] == step
        ):
            start -= 1
        return stored[start:]

    def as_of(self, symbol: str, interval: str) -> str:
        """When the newest candle closed, in UTC."""
        closed_ms = self._candles[(symbol, interval)][-1]["openTime"] + INTERVAL_MS[interval]
        closed = datetime.fromtimestamp(closed_ms / 1000, tz=timezone.utc)
        return closed.strftime("%Y-%m-%dT%H:%M:%SZ")

    def is_behind(self, symbol: str, interval: str, now_ms: int) -> bool:
        """Whether a candle has closed that is not here; it gets a minute to arrive."""
        stored = self._candles.get((symbol, interval))
        if not stored:
            return True
        next_close = stored[-1]["openTime"] + 2 * INTERVAL_MS[interval]
        return now_ms > next_close + _MINUTE_MS

    def is_ready(self, symbol: str, interval: str) -> bool:
        """Whether the model can predict this pair from the current history."""
        return (
            symbol == MODEL_SYMBOL
            and interval == MODEL_INTERVAL
            and len(self.candles(symbol, interval)) >= MIN_CANDLES
        )

    def status(self) -> dict[str, dict[str, dict[str, Any]]]:
        """Usable history per symbol and interval."""
        result: dict[str, dict[str, dict[str, Any]]] = {}
        for symbol, interval in self._candles:
            result.setdefault(symbol, {})[interval] = {
                "size": len(self.candles(symbol, interval)),
                "required": MIN_CANDLES,
                "ready": self.is_ready(symbol, interval),
            }
        return result


# Shared by the consumer, the backfill, the model and the market snapshot.
candle_buffer = CandleBuffer(maxlen=max(settings.price_buffer_size, MIN_CANDLES))
