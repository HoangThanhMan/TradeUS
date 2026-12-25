"""
Regenerate ta_reference.json with the library the model was trained on.

    pip install -r eval/requirements.txt
    python tests/fixtures/generate_ta_reference.py

The series is a synthetic random walk at BTC price levels. The reference values
are computed over all 1000 bars, as in training, while the fixture keeps only
the last 200, which is what the live service holds.
"""

import json
from pathlib import Path

import numpy as np
import pandas as pd
from ta.momentum import RSIIndicator
from ta.trend import MACD
from ta.volatility import BollingerBands

BUFFER = 200
WINDOW = 24

rng = np.random.default_rng(20261225)
close = pd.Series(60_000 * np.exp(np.cumsum(rng.normal(0, 0.005, 1000)))).round(2)
volume = pd.Series(rng.lognormal(7, 0.6, 1000)).round(3)

reference = {
    "close": close.tail(BUFFER).tolist(),
    "volume": volume.tail(BUFFER).tolist(),
    "log_ret": np.log(close / close.shift(1)).tail(WINDOW).tolist(),
    "volume_log": np.log1p(volume).tail(WINDOW).tolist(),
    "rsi": RSIIndicator(close=close, window=14).rsi().tail(WINDOW).tolist(),
    "macd": MACD(close=close).macd_diff().tail(WINDOW).tolist(),
    "bb_width": BollingerBands(close=close, window=20, window_dev=2)
    .bollinger_wband()
    .tail(WINDOW)
    .tolist(),
}

path = Path(__file__).with_name("ta_reference.json")
path.write_text(json.dumps(reference, indent=1) + "\n", encoding="utf-8")
