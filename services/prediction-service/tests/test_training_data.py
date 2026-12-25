"""
Tests for the training samples.

The first model was trained on inputs that missed the newest candle and on scalers
that had seen the test period. Neither raises an error, so both are pinned here.
"""

import numpy as np
import pytest

from app.ml.candle_buffer import MIN_CANDLES
from app.ml.indicators import FEATURES, WINDOW, features
from training.data import HOUR_MS, build_samples, split

T0 = 1_700_000_000_000 // HOUR_MS * HOUR_MS
CLOSE = FEATURES.index("log_ret")


def candles(n, seed=0):
    """Consecutive hourly candles: open times, closes and volumes."""
    rng = np.random.default_rng(seed)
    closes = 100 * np.exp(np.cumsum(rng.normal(0, 0.01, n)))
    return T0 + HOUR_MS * np.arange(n), closes, rng.lognormal(5, 1, n)


class TestSamples:
    """A sample is an hour in which the live service could have predicted."""

    def test_the_input_ends_with_the_newest_candle_and_the_answer_is_the_next(self):
        hours, closes, volumes = candles(200)

        samples = build_samples(hours, closes, volumes)

        newest = MIN_CANDLES - 1
        assert samples.hour[0] == hours[newest + 1], "the hour that is predicted"
        assert samples.next_return[0] == pytest.approx(np.log(closes[newest + 1] / closes[newest]))
        assert samples.inputs()[0, -1, CLOSE] == pytest.approx(
            np.log(closes[newest] / closes[newest - 1])
        )
        assert samples.inputs().shape == (50, WINDOW, len(FEATURES))

    def test_it_is_what_the_service_would_compute(self):
        hours, closes, volumes = candles(260)

        samples = build_samples(hours, closes, volumes)

        last = -1  # predicts the last candle from everything before it
        np.testing.assert_allclose(
            samples.inputs()[last], features(closes[:-1], volumes[:-1])[-WINDOW:], rtol=1e-5
        )

    def test_no_sample_reaches_across_missing_hours(self):
        hours, closes, volumes = candles(400)
        kept = np.r_[0:200, 203:400]  # the exchange was down for three hours

        samples = build_samples(hours[kept], closes[kept], volumes[kept])

        assert len(samples.hour) == (200 - MIN_CANDLES) + (197 - MIN_CANDLES)
        after = samples.hour > hours[203]
        assert samples.hour[after].min() == hours[203 + MIN_CANDLES]


class TestSplit:
    """Nothing from the test period may reach training."""

    @pytest.fixture
    def samples(self):
        return build_samples(*candles(3000))

    def test_training_ends_a_day_before_the_first_predicted_hour(self, samples):
        start = samples.hour[2000]
        parts = split(samples, start, samples.hour[2500])

        assert samples.hour[parts.train].max() < samples.hour[parts.validation].min()
        assert samples.hour[parts.validation].max() < start - WINDOW * HOUR_MS
        assert samples.hour[parts.test].min() == start
        assert samples.hour[parts.test].max() < samples.hour[2500]

    def test_inputs_of_validation_do_not_overlap_the_training_answers(self, samples):
        parts = split(samples, samples.hour[2000], samples.hour[2500])

        gap = samples.hour[parts.validation].min() - samples.hour[parts.train].max()
        assert gap > WINDOW * HOUR_MS

    def test_scaling_does_not_see_later_data(self, samples):
        start, end = samples.hour[2000], samples.hour[2500]
        before = split(samples, start, end)
        samples.rows[samples.hour >= start - 48 * HOUR_MS] *= 1000

        after = split(samples, start, end)

        np.testing.assert_array_equal(before.center, after.center)
        np.testing.assert_array_equal(before.scale, after.scale)
