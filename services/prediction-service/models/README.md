# Model card: direction of the next BTCUSDT hour

**Status: experimental. It is right slightly more often than a coin flip, and it is no
basis for a trade.** The chat agent does not use it. The dashboard shows its probability
with the label "Experimental" and the measured hit rate next to it.

| | |
|---|---|
| File | `crypto_predictor_btcusdt.pt`: PyTorch weights, scaling, correction factor, feature list, measured result |
| Predicts | The chance that the next one-hour candle of BTCUSDT closes higher than the last one |
| Architecture | LSTM, 2 layers of 64 units, dropout 0.2, one output: 51,521 parameters |
| Input | The last 24 closed candles with 5 features: log return, log volume, RSI, MACD histogram relative to the price, Bollinger Band width |
| Trained on | 56,295 hours of Binance spot candles, 2019-01-07 to 2025-10-11. The 6,258 hours after them, to 2026-06-29, decided when to stop |
| Training | Cross-entropy on the direction, Adam at 0.001, batches of 64, stops after four epochs without improvement: [`training/walk_forward.py`](../training/walk_forward.py) |

## Results

Share of hours in which the direction was right, with 95% intervals:

| | 2023 to 2026 | 2025 and 2026 |
|---|---:|---:|
| **LSTM** | **53.4%** (52.9–53.8%) | **52.2%** (51.5–52.8%) |
| Gradient boosting, same input | 53.3% (52.8–53.8%) | 52.1% (51.4–52.9%) |
| Always "up" | 50.6% (50.1–51.0%) | 49.9% (49.2–50.6%) |

These rows test the method: eight half-years in a row, each predicted by models that saw
only the time before it. The file here is one of the models of the last half-year. On the
4,248 hours after its training data it was right in 51.1% (49.6–52.5%), which alone cannot be told apart from a coin flip.
Details: [`eval/report.md`](../eval/report.md).

## What it is good for

Showing how a time-series model is tested and served: no test hour before the training
hours, the same feature code in training and in the service, only finished candles, no
prediction across a gap in the data, and a probability that is checked against what
happened. It is no basis for a trading decision, because a normal trading fee is many
times larger than what the model earns.

## Known problems

- The hit rate changes with the year: 55.2% in 2023, 53.9% in 2024, 52.2% in 2025, 52.1% in 2026.
- Gradient boosting on the same input is an equal. The LSTM stays because the service
  already runs one; boosting would make PyTorch unnecessary.
- One coin and one interval. It does not know the news.
- Nothing measures its hit rate while it runs. A new test needs a new run of the script.

## Before training it again

Keep the rule of the report: the model must beat always "up" in most half-years, and the
lower end of its interval must be above the better constant answer. When a feature in
`app/ml/indicators.py` changes, the old file no longer fits and must be trained again.
