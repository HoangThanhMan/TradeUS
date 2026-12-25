"""
Write eval/report.md from the saved predictions.

    python -m eval.report

``training/walk_forward.py`` makes the predictions. This part needs neither torch nor
a network, so a test can check that the committed report belongs to the committed data.
"""

from pathlib import Path

import numpy as np

from training.data import HOUR_MS, PERIODS, START, UNTIL, to_ms

HERE = Path(__file__).parent
PREDICTIONS = HERE / "predictions.npz"
REPORT = HERE / "report.md"

NAMES = [f"{day[:4]} H{1 if day[5:7] == '01' else 2}" for day in PERIODS]
FEE = 0.001  # 0.1% per trade, what Binance charges a normal account on the spot market
LAST_TWO_YEARS = 4  # the first of the periods that the dashboard quotes


def load() -> dict[str, np.ndarray]:
    """
    The predictions of every system for the same hours.

    ``hour`` counts from 1970, ``lstm`` holds the raw output of the three seeds, and
    every other system is a column (or three) of "said up".
    """
    with np.load(PREDICTIONS) as data:
        return dict(data)


def period_of(hour: np.ndarray) -> np.ndarray:
    """Number of the half-year each hour belongs to."""
    starts = [to_ms(day) // HOUR_MS for day in PERIODS]
    return np.searchsorted(starts, hour, side="right") - 1


def sigmoid(x: np.ndarray) -> np.ndarray:
    """Turn a raw output into a probability."""
    return 1 / (1 + np.exp(-x))


def interval(correct: np.ndarray, hour: np.ndarray) -> tuple[float, float]:
    """95% interval of the share of correct hours, with whole days as observations."""
    _, day = np.unique(hour // 24, return_inverse=True)
    deviation = np.bincount(day, correct - correct.mean())
    margin = 1.96 * np.sqrt(np.sum(deviation**2)) / len(correct)
    return correct.mean() - margin, correct.mean() + margin


def calibration_factor(output: np.ndarray, up: np.ndarray) -> float:
    """The k for which sigmoid(k * output) fits best what happened."""
    output = output.astype(np.float64)
    k = 1.0
    for _ in range(25):  # Newton's method on the likelihood
        p = sigmoid(k * output)
        k += np.sum(output * (up - p)) / np.sum(output**2 * p * (1 - p))
    return float(k)


def calibration_factors(saved: dict[str, np.ndarray]) -> np.ndarray:
    """Per half-year and seed, learned from the two half-years before it."""
    period, up = period_of(saved["hour"]), saved["next_return"] > 0
    factors = np.full((len(PERIODS), 3), np.nan)
    for i in range(2, len(PERIODS)):
        past = (period == i - 1) | (period == i - 2)
        for seed in range(3):
            factors[i, seed] = calibration_factor(saved["lstm"][past, seed], up[past])
    return factors


def earned_per_hour(said_up: np.ndarray, next_return: np.ndarray, fee: float) -> float:
    """Mean return of holding the coin after "up" and being short after "down"."""
    position = np.where(said_up, 1, -1)
    traded = np.abs(np.diff(position, prepend=0))
    return float(np.mean(position * np.expm1(next_return) - fee * traded))


def share_correct(said_up: np.ndarray, next_return: np.ndarray) -> np.ndarray:
    """Per hour, the share of the seeds that were right."""
    up = next_return > 0
    return np.mean(said_up.reshape(len(up), -1) == up[:, None], axis=1)


def summary(saved: dict[str, np.ndarray]) -> dict[str, str | int | float]:
    """The result of the last two years, which the service quotes with every prediction."""
    recent = period_of(saved["hour"]) >= LAST_TWO_YEARS
    hour, returns = saved["hour"][recent], saved["next_return"][recent]
    correct = share_correct(saved["lstm"][recent] > 0, returns)
    low, high = interval(correct, hour)
    return {
        "since": PERIODS[LAST_TWO_YEARS],
        "until": UNTIL,
        "hours": len(hour),
        "accuracy": round(float(correct.mean()), 3),
        "low": round(float(low), 3),
        "high": round(float(high), 3),
        "always_up": round(float(np.mean(returns > 0)), 3),
    }


def calibrated(saved: dict[str, np.ndarray]) -> tuple[np.ndarray, np.ndarray]:
    """Corrected probabilities per hour and seed, and the hours that have one."""
    factors = calibration_factors(saved)[period_of(saved["hour"])]
    known = ~np.isnan(factors[:, 0])
    return sigmoid(factors[known] * saved["lstm"][known]), known


def percent(share: float) -> str:
    """Format a share with one decimal."""
    return f"{100 * share:.1f}%"


def _range(low: float, high: float) -> str:
    return f"{100 * low:.1f}–{100 * high:.1f}%"


def _row(*cells: str) -> str:
    return "| " + " | ".join(cells) + " |"


def _results(saved: dict[str, np.ndarray]) -> list[str]:
    """One row per half-year, then all of them and the last two years with intervals."""
    hour, returns = saved["hour"], saved["next_return"]
    period = period_of(hour)
    answers = {
        'Always "up"': np.ones(len(hour), dtype=bool),
        "Against the last hour": saved["reversal"],
        "Logistic regression": saved["logistic"],
        "Boosting": saved["boosting"],
        "**LSTM**": saved["lstm"] > 0,
    }
    correct = [share_correct(said_up, returns) for said_up in answers.values()]
    lines = [_row("Half-year", "Hours", *answers), "|---|" + "---:|" * (len(answers) + 1)]
    parts = [(name, period == i) for i, name in enumerate(NAMES)]
    for name, rows in parts:
        lines.append(_row(name, f"{rows.sum():,}", *(percent(c[rows].mean()) for c in correct)))
    for name, rows in [("All", period >= 0), ("2025 and 2026", period >= LAST_TWO_YEARS)]:
        shares = [f"**{percent(c[rows].mean())}**" for c in correct]
        ranges = [_range(*interval(c[rows], hour[rows])) for c in correct]
        lines.append(_row(f"**{name}**", f"{rows.sum():,}", *shares))
        lines.append(_row("95% interval", "", *ranges))
    return lines


def _calibration(saved: dict[str, np.ndarray]) -> list[str]:
    """What the model said against what happened."""
    said, known = calibrated(saved)
    up = np.repeat(saved["next_return"][known] > 0, 3)
    raw, said = sigmoid(saved["lstm"][known].astype(np.float64)).ravel(), said.ravel()
    lines = [_row("The model said", "It happened", "Hours"), "|---|---:|---:|"]
    edges = [0, 0.46, 0.48, 0.5, 0.52, 0.54, 1]
    for low, high in zip(edges, edges[1:], strict=False):
        rows = (said >= low) & (said < high)
        lines.append(
            _row(percent(said[rows].mean()), percent(up[rows].mean()), f"{rows.sum() // 3:,}")
        )
    middle = np.percentile(said, [5, 95])
    return [
        *lines,
        "",
        f"Nine out of ten probabilities lie between {percent(middle[0])} and "
        f"{percent(middle[1])}. The Brier score, which is 0.25 for always saying 50% and "
        f"lower for something better, is {np.mean((said - up) ** 2):.4f}; without the "
        f"correction it is {np.mean((raw - up) ** 2):.4f}.",
    ]


def render(saved: dict[str, np.ndarray]) -> str:
    """The whole report."""
    hour, returns = saved["hour"], saved["next_return"]
    period = period_of(hour)
    up = np.mean(returns > 0)
    lstm = share_correct(saved["lstm"] > 0, returns)
    low, high = interval(lstm, hour)
    better = [lstm[period == i].mean() > np.mean(returns[period == i] > 0) for i in range(8)]
    constant = max(up, 1 - up)
    met = sum(better) > 4 and low > constant

    def right(system: str) -> str:
        return percent(share_correct(saved[system], returns).mean())

    factors = calibration_factors(saved)
    said_up = (saved["lstm"] > 0).T
    gross = np.mean([earned_per_hour(seed, returns, 0) for seed in said_up])
    net = np.mean([earned_per_hour(seed, returns, FEE) for seed in said_up])
    changes = np.mean(said_up[:, 1:] != said_up[:, :-1])
    last = period == len(PERIODS) - 1
    in_use = share_correct(saved["lstm"][last, 0] > 0, returns[last])
    by_year = [percent(lstm[(period // 2) == year].mean()) for year in range(4)]

    return "\n".join(
        [
            "# Will the next hour close higher?",
            "",
            "> Written by `python -m eval.report` from the predictions in",
            "> `eval/predictions.npz`, which `python -m training.walk_forward` makes.",
            "",
            f"The LSTM was right in **{percent(lstm.mean())}** of {len(hour):,} hours (95% "
            f'interval {_range(low, high)}), always saying "up" in {percent(up)}. In 2023 it '
            f"was right in {by_year[0]}, in 2026 in {by_year[3]}. Gradient boosting with the "
            f"same input reaches {right('boosting')}. Following the LSTM would have returned "
            f"{100 * net:+.3f}% per hour with a fee of 0.1% per trade.",
            "",
            "## How it was tested",
            "",
            f"- Closed one-hour candles of BTCUSDT on Binance spot, from {START} to {UNTIL}.",
            "- Eight half-years in a row. Each one is predicted by models that saw only the",
            "  time before it, with a day left out in between. The newest tenth of that time",
            "  decides when training stops.",
            "- The input is the last 24 candles with five features: log return, log volume, RSI,",
            "  MACD histogram relative to the price, and Bollinger Band width.",
            "- Every LSTM is trained three times from different random starts. Its numbers are",
            "  the average of the three.",
            "- Hours of one day are not independent, so the intervals count a day as one",
            "  observation.",
            "- The rule was written down before the first run: use the LSTM only if it beats",
            '  always "up" in most half-years, and if the lower end of its interval over all of',
            f"  them is above the better constant answer. **{'Met' if met else 'Not met'}:** "
            f"{sum(better)} of 8, and {percent(low)} against {percent(constant)}.",
            "",
            "## Results",
            "",
            "Share of hours in which the direction was right:",
            "",
            *_results(saved),
            "",
            "## What was wrong with the first model",
            "",
            "The first model of this service had the same network and was no better than a coin",
            "flip. It learned how far the price moves instead of whether it rises, and its input",
            "ended one candle too early. The same test with each combination:",
            "",
            _row("The LSTM learns", "Newest candle included", "Newest candle missing"),
            "|---|---:|---:|",
            _row(
                "whether the price rises",
                f"**{percent(lstm.mean())}**",
                right("lstm_old_window"),
            ),
            _row("how far it moves", right("lstm_size"), right("lstm_size_old_window")),
            "",
            "To see whether the test itself gives answers away, the LSTM was also trained on",
            f"shuffled answers. It was right in {right('lstm_shuffled')}, and always saying "
            f'"up" in {percent(up)}.',
            "",
            "## Can the probability be trusted?",
            "",
            "Before the output becomes a probability, it is multiplied by a factor that is learned",
            "from the two half-years before the one that is predicted. The factors were between",
            f"{np.nanmin(factors):.2f} and {np.nanmax(factors):.2f}. Below 1, they make the "
            "network less sure of itself;",
            f"they never change the direction. From {NAMES[2]} on:",
            "",
            *_calibration(saved),
            "",
            "## Would it earn money?",
            "",
            'Holding the coin after "up" and being short after "down" would have returned',
            f"{100 * gross:+.4f}% per hour before fees. The side changes in "
            f"{100 * changes:.0f}% of the hours, which takes two trades,",
            f"and with a fee of 0.1% per trade the result is {100 * net:+.4f}% per hour. It would "
            "break even",
            f"at a fee of {100 * gross / ((gross - net) / FEE):.4f}%.",
            "",
            "## Limits",
            "",
            "- One coin and one interval.",
            "- The table tests the method: every half-year has a model of its own. The model in",
            "  use is the first of the three from the last half-year. It was right in",
            f"  {percent(in_use.mean())} of the {last.sum():,} hours after its training data "
            f"({_range(*interval(in_use, hour[last]))}).",
            "- The number of half-years behind the correction factor was picked by looking at",
            "  2025 and 2026.",
            "- Trades happen at the closing price, without delay or slippage.",
            "",
        ]
    )


if __name__ == "__main__":
    REPORT.write_text(render(load()), encoding="utf-8")
