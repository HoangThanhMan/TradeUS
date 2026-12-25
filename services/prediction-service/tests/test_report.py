"""
Tests for the evaluation of the direction model, and for the committed report.

The numbers in eval/report.md are quoted elsewhere, so the arithmetic behind them is
checked on data with a known answer.
"""

import numpy as np
import pytest

from eval import report


@pytest.fixture(scope="module")
def saved():
    """The committed predictions."""
    return report.load()


class TestInterval:
    """The 95% interval treats a day as one observation."""

    def test_is_the_usual_one_when_hours_are_independent(self):
        hour = np.arange(24_000)
        correct = np.random.default_rng(0).random(len(hour)) < 0.53

        low, high = report.interval(correct, hour)

        usual = 1.96 * np.sqrt(correct.mean() * (1 - correct.mean()) / len(hour))
        assert low == pytest.approx(correct.mean() - usual, abs=5e-4)
        assert high == pytest.approx(correct.mean() + usual, abs=5e-4)

    def test_is_wider_when_the_hours_of_a_day_share_their_fate(self):
        """24 copies of one observation hold no more information than one."""
        day = np.random.default_rng(0).random(1000) < 0.53
        low, high = report.interval(np.repeat(day, 24), np.arange(24_000))

        single = 1.96 * np.sqrt(day.mean() * (1 - day.mean()) / 1000)
        assert (high - low) / 2 == pytest.approx(single, rel=1e-6)


class TestCalibration:
    """One factor corrects how sure the model is, never what it says."""

    def test_finds_how_much_too_confident_the_model_is(self):
        rng = np.random.default_rng(0)
        output = rng.normal(0, 1, 200_000)
        up = rng.random(len(output)) < report.sigmoid(0.4 * output)

        assert report.calibration_factor(output, up) == pytest.approx(0.4, abs=0.02)

    def test_the_factor_of_a_half_year_comes_from_the_two_before_it(self, saved):
        changed = dict(saved)
        last = report.period_of(saved["hour"]) == 7
        changed["next_return"] = np.where(last, -saved["next_return"], saved["next_return"])

        before = report.calibration_factors(saved)
        after = report.calibration_factors(changed)

        assert before.shape == (8, 3)
        assert np.isnan(before[:2]).all(), "nothing to learn from yet"
        np.testing.assert_array_equal(before, after)


class TestSummary:
    """What the service quotes next to every prediction."""

    def test_counts_only_the_last_two_years(self):
        hour = np.array([report.to_ms(day) // report.HOUR_MS for day in report.PERIODS])
        returns = np.array([1, 1, 1, 1, 1, 1, 1, -1.0])  # one hour per half-year
        output = np.ones((8, 3))
        output[:4] = -1  # always wrong before 2025
        output[7, 2] = -1  # one of the seeds sees the last fall coming

        summary = report.summary({"hour": hour, "next_return": returns, "lstm": output})

        assert (summary["since"], summary["until"]) == ("2025-01-01", report.UNTIL)
        assert summary["hours"] == 4
        assert summary["always_up"] == 0.75
        assert summary["accuracy"] == pytest.approx(10 / 12, abs=5e-4)


class TestTrading:
    """What the direction would have earned, hour by hour."""

    def test_pays_for_every_change_of_position(self):
        said_up = np.array([True, True, False])  # buy, hold, sell and go short
        returns = np.log([1.01, 1.02, 0.97])

        free = report.earned_per_hour(said_up, returns, fee=0.0)
        paid = report.earned_per_hour(said_up, returns, fee=0.001)

        assert free == pytest.approx((0.01 + 0.02 + 0.03) / 3)
        assert free - paid == pytest.approx((1 + 0 + 2) * 0.001 / 3)


class TestCommittedReport:
    """The report must belong to the predictions next to it."""

    def test_is_up_to_date(self, saved):
        assert report.REPORT.read_text(encoding="utf-8") == report.render(saved), (
            "run `python -m eval.report`"
        )

    def test_covers_every_hour_of_the_eight_half_years(self, saved):
        """Except the ones after the outage of the exchange in March 2023."""
        hours = np.diff(saved["hour"])

        assert np.bincount(report.period_of(saved["hour"]), minlength=8).min() > 4000
        assert (hours > 1).sum() == 1
        assert saved["lstm"].shape == (len(saved["hour"]), 3)
