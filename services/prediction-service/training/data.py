"""
Training samples from Binance spot, the market the live service reads.

A sample is an hour in which the live service could have predicted: at least 150
unbroken candles before it, the last 24 of them as the model's input, and the return
of the candle that followed as the answer.
"""

import logging
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import httpx
import numpy as np

from app.ml.candle_buffer import MIN_CANDLES, MODEL_INTERVAL, MODEL_SYMBOL
from app.ml.indicators import WINDOW, features
from app.services.candle_backfill import KLINES_URL

logger = logging.getLogger(__name__)

HOUR_MS = 3_600_000
START = "2019-01-01"
# Half-years that are predicted one after the other, each from the time before it
PERIODS = [f"{year}-{month}-01" for year in range(2023, 2027) for month in ("01", "07")]
UNTIL = "2026-12-25"
CACHE = Path(__file__).parents[1] / "eval" / ".cache"


def to_ms(day: str) -> int:
    """Midnight UTC of an ISO date, in the unit Binance uses."""
    return int(datetime.fromisoformat(day).replace(tzinfo=timezone.utc).timestamp() * 1000)


def load_candles(until: str) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Open times, closes and volumes of every hour before ``until``; downloaded once."""
    path = CACHE / f"spot_{MODEL_SYMBOL}_{MODEL_INTERVAL}_{START}_{until}.npy"
    if not path.exists():
        path.parent.mkdir(exist_ok=True)
        np.save(path, _download(to_ms(START), to_ms(until)))
    hours, closes, volumes = np.load(path)
    return hours.astype(np.int64), closes, volumes


def _download(start: int, end: int) -> np.ndarray:
    rows: list[tuple[float, float, float]] = []
    with httpx.Client(timeout=30) as client:
        while start < end:
            response = client.get(
                KLINES_URL,
                params={
                    "symbol": MODEL_SYMBOL,
                    "interval": MODEL_INTERVAL,
                    "startTime": start,
                    "endTime": end - 1,
                    "limit": 1000,
                },
            )
            response.raise_for_status()
            batch = response.json()
            if not batch:
                break
            rows += [(row[0], float(row[4]), float(row[5])) for row in batch]
            start = batch[-1][0] + HOUR_MS
            time.sleep(0.1)  # stay well under the rate limit
    logger.info("Downloaded %d candles", len(rows))
    return np.array(rows).T


@dataclass
class Samples:
    """One row per hour that can be predicted, oldest first."""

    hour: np.ndarray  # open time of the predicted candle, ms
    rows: np.ndarray  # (n, 25, features): the 25 candles before it
    next_return: np.ndarray  # log return of the predicted candle

    def inputs(self, skip_newest: bool = False) -> np.ndarray:
        """The 24 candles the model sees; ``skip_newest`` repeats the first model."""
        return self.rows[:, :-1] if skip_newest else self.rows[:, 1:]


def build_samples(hours: np.ndarray, closes: np.ndarray, volumes: np.ndarray) -> Samples:
    """Every sample the candles allow, without reaching across missing hours."""
    offsets = np.arange(-WINDOW, 1)
    breaks = np.flatnonzero(np.diff(hours) != HOUR_MS) + 1
    parts = []
    for start, end in zip([0, *breaks], [*breaks, len(hours)], strict=True):
        newest = np.arange(MIN_CANDLES - 1, end - start - 1)
        if not len(newest):
            continue
        run = features(closes[start:end], volumes[start:end])
        parts.append(
            (
                hours[start:end][newest + 1],
                run[newest[:, None] + offsets].astype(np.float32),
                np.log(closes[start:end][newest + 1] / closes[start:end][newest]),
            )
        )
    return Samples(*(np.concatenate(columns) for columns in zip(*parts, strict=True)))


@dataclass
class Split:
    """Row numbers of each part, and the scaling learned from the training part."""

    train: np.ndarray
    validation: np.ndarray
    test: np.ndarray
    center: np.ndarray
    scale: np.ndarray


def split(samples: Samples, start: int, end: int) -> Split:
    """
    Test on the hours from ``start`` to ``end``, train on what came before.

    The newest tenth of the past decides when training stops. A day is left out before
    it and before the test period, because the inputs reach back that far.
    """
    past = np.flatnonzero(samples.hour < start - WINDOW * HOUR_MS)
    first = int(len(past) * 0.9)
    train = past[: first - WINDOW]
    newest = samples.rows[train, -1]
    low, center, high = np.percentile(newest, [25, 50, 75], axis=0)
    return Split(
        train=train,
        validation=past[first:],
        test=np.flatnonzero((samples.hour >= start) & (samples.hour < end)),
        center=center,
        scale=high - low,
    )
