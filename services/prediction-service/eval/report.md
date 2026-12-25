# Will the next hour close higher?

> Written by `python -m eval.report` from the predictions in
> `eval/predictions.npz`, which `python -m training.walk_forward` makes.

The LSTM was right in **53.4%** of 34,745 hours (95% interval 52.9–53.8%), always saying "up" in 50.6%. In 2023 it was right in 55.2%, in 2026 in 52.1%. Gradient boosting with the same input reaches 53.3%. Following the LSTM would have returned -0.054% per hour with a fee of 0.1% per trade.

## How it was tested

- Closed one-hour candles of BTCUSDT on Binance spot, from 2019-01-01 to 2026-12-25.
- Eight half-years in a row. Each one is predicted by models that saw only the
  time before it, with a day left out in between. The newest tenth of that time
  decides when training stops.
- The input is the last 24 candles with five features: log return, log volume, RSI,
  MACD histogram relative to the price, and Bollinger Band width.
- Every LSTM is trained three times from different random starts. Its numbers are
  the average of the three.
- Hours of one day are not independent, so the intervals count a day as one
  observation.
- The rule was written down before the first run: use the LSTM only if it beats
  always "up" in most half-years, and if the lower end of its interval over all of
  them is above the better constant answer. **Met:** 8 of 8, and 52.9% against 50.6%.

## Results

Share of hours in which the direction was right:

| Half-year | Hours | Always "up" | Against the last hour | Logistic regression | Boosting | **LSTM** |
|---|---:|---:|---:|---:|---:|---:|
| 2023 H1 | 4,193 | 51.3% | 54.0% | 54.8% | 54.9% | 55.1% |
| 2023 H2 | 4,416 | 51.3% | 54.1% | 54.3% | 54.8% | 55.4% |
| 2024 H1 | 4,368 | 51.1% | 53.1% | 53.8% | 54.4% | 54.2% |
| 2024 H2 | 4,416 | 51.2% | 53.4% | 54.1% | 53.8% | 53.7% |
| 2025 H1 | 4,344 | 50.2% | 51.3% | 52.3% | 51.7% | 51.8% |
| 2025 H2 | 4,416 | 50.5% | 51.2% | 51.7% | 53.1% | 52.7% |
| 2026 H1 | 4,344 | 49.2% | 52.1% | 53.1% | 52.6% | 53.1% |
| 2026 H2 | 4,248 | 49.7% | 51.4% | 51.1% | 51.1% | 51.1% |
| **All** | 34,745 | **50.6%** | **52.6%** | **53.1%** | **53.3%** | **53.4%** |
| 95% interval |  | 50.1–51.0% | 52.1–53.1% | 52.6–53.7% | 52.8–53.8% | 52.9–53.8% |
| **2025 and 2026** | 17,352 | **49.9%** | **51.5%** | **52.1%** | **52.1%** | **52.2%** |
| 95% interval |  | 49.2–50.6% | 50.8–52.2% | 51.4–52.8% | 51.4–52.9% | 51.5–52.8% |

## What was wrong with the first model

The first model of this service had the same network and was no better than a coin
flip. It learned how far the price moves instead of whether it rises, and its input
ended one candle too early. The same test with each combination:

| The LSTM learns | Newest candle included | Newest candle missing |
|---|---:|---:|
| whether the price rises | **53.4%** | 52.1% |
| how far it moves | 50.1% | 49.9% |

To see whether the test itself gives answers away, the LSTM was also trained on
shuffled answers. It was right in 50.8%, and always saying "up" in 50.6%.

## Can the probability be trusted?

Before the output becomes a probability, it is multiplied by a factor that is learned
from the two half-years before the one that is predicted. The factors were between
0.41 and 1.32. Below 1, they make the network less sure of itself;
they never change the direction. From 2024 H1 on:

| The model said | It happened | Hours |
|---|---:|---:|
| 42.8% | 45.6% | 3,496 |
| 47.1% | 47.0% | 3,387 |
| 49.0% | 48.7% | 4,847 |
| 51.0% | 50.5% | 5,175 |
| 52.9% | 52.8% | 4,018 |
| 57.4% | 55.1% | 5,211 |

Nine out of ten probabilities lie between 42.9% and 59.0%. The Brier score, which is 0.25 for always saying 50% and lower for something better, is 0.2491; without the correction it is 0.2494.

## Would it earn money?

Holding the coin after "up" and being short after "down" would have returned
+0.0026% per hour before fees. The side changes in 28% of the hours, which takes two trades,
and with a fee of 0.1% per trade the result is -0.0542% per hour. It would break even
at a fee of 0.0046%.

## Limits

- One coin and one interval.
- The table tests the method: every half-year has a model of its own. The model in
  use is the first of the three from the last half-year. It was right in
  51.1% of the 4,248 hours after its training data (49.6–52.5%).
- The number of half-years behind the correction factor was picked by looking at
  2025 and 2026.
- Trades happen at the closing price, without delay or slippage.
