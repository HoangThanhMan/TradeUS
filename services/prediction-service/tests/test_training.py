"""
Tests for the training itself. They need torch, so CI does not run them.

A market has so little signal that a broken setup looks just like a hard problem. The
data here holds a signal that is easy to find, in the newest candle only.
"""

import numpy as np
import pytest

from training.walk_forward import GOALS, fit_lstm, outputs


def windows(n, seed):
    """Noise, where the next candle follows the first feature of the newest one."""
    rng = np.random.default_rng(seed)
    x = rng.normal(0, 1, (n, 24, 5)).astype(np.float32)
    returns = 0.005 * (x[:, -1, 0] + 0.5 * rng.normal(0, 1, n))
    return x, returns


@pytest.mark.parametrize("goal", GOALS)
def test_finds_a_signal_in_the_newest_candle(goal):
    model = fit_lstm(windows(3000, 1), windows(500, 2), goal, seed=0, max_epochs=3)

    x, returns = windows(1000, 3)
    assert np.mean((outputs(model, x) > 0) == (returns > 0)) > 0.75


def test_the_same_seed_gives_the_same_model():
    x, _ = windows(100, 3)
    first, second = (
        outputs(fit_lstm(windows(500, 1), windows(100, 2), "direction", 0, max_epochs=1), x)
        for _ in range(2)
    )

    np.testing.assert_allclose(first, second, atol=1e-6)
