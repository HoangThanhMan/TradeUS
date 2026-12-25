"""
Tests for the model's inputs.

These functions feed both training and the live service, so a silent change here
shifts every prediction. They need no model, no network and no database.
"""

import numpy as np
import pytest

from app.ml.indicators import FEATURES, bollinger_width, features, macd_histogram, rsi


def rising(n=60, start=100.0, step=1.0):
    """A strictly increasing close series."""
    return start + step * np.arange(n)


def falling(n=60, start=160.0, step=1.0):
    """A strictly decreasing close series."""
    return start - step * np.arange(n)


def random_closes(n=120, seed=0):
    """A random walk that stays above zero."""
    return 100 * np.exp(np.cumsum(np.random.default_rng(seed).normal(0, 0.01, n)))


class TestRSI:
    """RSI must stay in range and follow the direction."""

    def test_only_gains_and_only_losses_are_the_extremes(self):
        assert rsi(rising())[-1] == 100.0
        assert rsi(falling())[-1] == pytest.approx(0.0)

    def test_stays_within_bounds(self):
        values = rsi(random_closes())[14:]

        assert np.all((values >= 0) & (values <= 100))

    def test_has_no_value_without_enough_candles(self):
        assert np.isnan(rsi(rising(14))).all()
        assert not np.isnan(rsi(rising(15))[-1])


class TestMACD:
    """The sign of the MACD histogram follows the momentum."""

    def test_is_zero_when_the_price_is_flat(self):
        assert macd_histogram(np.full(60, 100.0))[-1] == pytest.approx(0.0, abs=1e-9)

    def test_uptrend_and_downtrend_have_opposite_signs(self):
        assert macd_histogram(rising())[-1] > 0
        assert macd_histogram(falling())[-1] < 0


class TestBollingerWidth:
    """The width measures volatility, in percent."""

    def test_is_zero_when_the_price_is_flat(self):
        assert bollinger_width(np.full(60, 100.0))[-1] == pytest.approx(0.0)

    def test_is_a_percentage_of_the_mean(self):
        closes = random_closes(60)
        last = closes[-20:]

        # (mean + 2 std) - (mean - 2 std) = 4 std
        assert bollinger_width(closes)[-1] == pytest.approx(4 * last.std() / last.mean() * 100)


class TestFeatures:
    """What reaches the model."""

    def test_one_row_per_candle_and_one_column_per_feature(self):
        matrix = features(random_closes(120), np.arange(1.0, 121.0))

        assert matrix.shape == (120, len(FEATURES))
        assert np.isfinite(matrix[33:]).all(), "33 candles are the longest warm-up"

    def test_a_row_does_not_depend_on_later_candles(self):
        """Otherwise the training data would contain the answers."""
        closes, volumes = random_closes(120), np.random.default_rng(1).lognormal(5, 1, 120)
        whole = features(closes, volumes)

        for end in (40, 77, 119):
            np.testing.assert_allclose(features(closes[:end], volumes[:end]), whole[:end])

    def test_do_not_depend_on_the_price_level(self):
        """Bitcoin cost 4,000 dollars when the training data starts, and 50,000 later."""
        closes, volumes = random_closes(120), np.ones(120)

        np.testing.assert_allclose(
            features(closes, volumes)[33:], features(closes * 12.5, volumes)[33:]
        )
