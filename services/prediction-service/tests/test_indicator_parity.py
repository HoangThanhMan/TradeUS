"""
Live indicators must equal the ones the checkpoint was trained on.

The reference comes from the ``ta`` library over a long series; see
``tests/fixtures/generate_ta_reference.py``. The service only sees the last 200
candles, so this also proves that 200 candles are enough warm-up.
"""

import json
from pathlib import Path

import pytest

from app.ml.indicators import TechnicalIndicatorCalculator as Calc

WINDOW = 24
COLUMNS = ["log_ret", "volume_log", "sentiment", "rsi", "macd", "bb_width"]


@pytest.fixture(scope="module")
def ref():
    """Training-side values for the last 24 bars, plus the 200-candle input."""
    path = Path(__file__).parent / "fixtures" / "ta_reference.json"
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def window(ref):
    """The 24 rows the service would hand to the model."""
    buffer = [
        {"close": c, "volume": v}
        for c, v in zip(ref["close"], ref["volume"], strict=True)
    ]
    return Calc.calculate_features(buffer)[-WINDOW:]


@pytest.mark.parametrize(
    "column,tolerance",
    [
        ("log_ret", {"abs": 1e-6}),
        ("volume_log", {"rel": 1e-6}),
        ("rsi", {"abs": 0.1}),
        # abs covers bars where the histogram crosses zero; prices are ~60,000.
        ("macd", {"rel": 1e-3, "abs": 1e-2}),
        ("bb_width", {"rel": 1e-6}),
    ],
)
def test_live_feature_matches_training(ref, window, column, tolerance):
    """Every row of the model input, not only the newest one."""
    live = window[:, COLUMNS.index(column)].tolist()

    assert live == pytest.approx(ref[column], **tolerance)
