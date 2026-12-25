"""
The live inputs must equal the ones the model was trained on.

Both come from the same functions, but training sees years of candles and the
service only the last 200, so this proves that 200 are enough. The reference is an
independent library over a long series; see ``tests/fixtures/generate_ta_reference.py``.
"""

import json
from pathlib import Path

import numpy as np
import pytest

from app.ml.indicators import FEATURES, WINDOW, features


@pytest.fixture(scope="module")
def ref():
    """Values of the library for the last 24 candles, plus the 200 candles behind them."""
    path = Path(__file__).parent / "fixtures" / "ta_reference.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw = {name: np.array(values) for name, values in raw.items()}
    raw["macd_pct"] = 100 * raw["macd"] / raw["close"][-WINDOW:]
    return raw


@pytest.mark.parametrize(
    "column,tolerance",
    [
        ("log_ret", {"abs": 1e-9}),
        ("volume_log", {"rel": 1e-9}),
        ("rsi", {"abs": 0.1}),
        ("macd_pct", {"abs": 1e-4}),
        ("bb_width", {"rel": 1e-9}),
    ],
)
def test_live_feature_matches_the_library(ref, column, tolerance):
    """Every row of the model input, not only the newest one."""
    live = features(ref["close"], ref["volume"])[-WINDOW:, FEATURES.index(column)]

    assert live.tolist() == pytest.approx(ref[column].tolist(), **tolerance)
