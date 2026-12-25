"""
The model's inputs, computed from closed candles.

Training and the live service call the same functions, so the model meets the same
numbers in both. Free of torch, so that the tests need no ML runtime.
"""

import numpy as np

# Both are part of the trained model: how many candles it sees, and what it sees of each.
WINDOW = 24
FEATURES = ["log_ret", "volume_log", "rsi", "macd_pct", "bb_width"]


def _smooth(values: np.ndarray, alpha: float) -> np.ndarray:
    """Exponential average that starts at the first value."""
    result = np.empty(len(values))
    level = values[0]
    for i, value in enumerate(values):
        level += alpha * (value - level)
        result[i] = level
    return result


def rsi(closes: np.ndarray, window: int = 14) -> np.ndarray:
    """RSI of every candle with Wilder's smoothing; NaN for the first ``window``."""
    moves = np.diff(closes)
    gain = _smooth(np.maximum(moves, 0), 1 / window)
    loss = _smooth(np.maximum(-moves, 0), 1 / window)
    with np.errstate(divide="ignore", invalid="ignore"):
        values = np.where(loss == 0, 100.0, 100 - 100 / (1 + gain / loss))

    result = np.full(len(closes), np.nan)
    result[window:] = values[window - 1 :]
    return result


def macd_histogram(
    closes: np.ndarray, fast: int = 12, slow: int = 26, signal: int = 9
) -> np.ndarray:
    """MACD minus its signal line, in price units; NaN until both have enough candles."""
    line = _smooth(closes, 2 / (fast + 1)) - _smooth(closes, 2 / (slow + 1))
    result = line - _smooth(line, 2 / (signal + 1))
    result[: slow + signal - 2] = np.nan
    return result


def bollinger_width(closes: np.ndarray, window: int = 20, deviations: float = 2.0) -> np.ndarray:
    """Distance between the Bollinger Bands in percent of their middle."""
    result = np.full(len(closes), np.nan)
    if len(closes) >= window:
        recent = np.lib.stride_tricks.sliding_window_view(closes, window)
        result[window - 1 :] = 200 * deviations * recent.std(axis=1) / recent.mean(axis=1)
    return result


def features(closes: np.ndarray, volumes: np.ndarray) -> np.ndarray:
    """One row per candle, columns as in ``FEATURES``; NaN while an indicator warms up."""
    return np.column_stack(
        [
            np.concatenate([[np.nan], np.diff(np.log(closes))]),
            np.log1p(volumes),
            rsi(closes),
            100 * macd_histogram(closes) / closes,
            bollinger_width(closes),
        ]
    )
