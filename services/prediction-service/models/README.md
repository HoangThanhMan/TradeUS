# Model card: hourly BTCUSDT LSTM

**Status: experimental. It does not call the direction of the next hour better than
chance.** The chat agent does not use it, and the dashboard labels its output
"Experimental" together with the measured accuracy.

| | |
|---|---|
| File | `crypto_predictor_btcusdt.pt`: PyTorch weights, scaler parameters, feature list |
| Predicts | Log return of the next closed one-hour candle of BTCUSDT |
| Architecture | LSTM, 2 layers of 64 units, dropout 0.2, linear output: 51,777 parameters |
| Input | The last 24 closed candles with 6 features: log return, log volume, news sentiment, RSI, MACD histogram, Bollinger Band width |
| Trained on | 19,979 windows from November 2021 on: Binance USD-M futures candles and hourly news sentiment from [a CSV file](../../../notebook/bitcoin_sentiments_21_24.csv) |
| Tested on | The next 4,995 hours, 17 February to 12 September 2024 |
| Training | Squared error on the scaled return, Adam at 0.001, batches of 64, 10 epochs, in [`notebook/train_v3.ipynb`](../../../notebook/train_v3.ipynb) |

## Results

| | Direction correct | RMSE of the log return |
|---|---|---|
| **This model** | **49.1%** | 0.005883 |
| This model behind the live service's inputs | 49.6% | 0.005882 |
| Always "up" | 50.9% | – |
| Always "no change" | – | 0.005874 |

Both baselines are better. Details: [`eval/report.md`](../eval/report.md), written by
`python -m app.ml.evaluate`.

## What it is good for

Showing how a time-series model is served correctly: only finished candles, no
prediction across a gap in the data, and live indicators that a test compares with
the library used in training. It is no basis for a trading decision.

## Known problems

- The scalers were fitted on all data before the split, so a little information about
  the test period leaked into training. The model fails even with that help.
- It was trained on futures volume and is served spot volume, which has another scale.
- In training every hour has its own sentiment; live there is one current value for
  the whole window.
- One coin, one interval and one test period. Fees and slippage are ignored.

## Before training it again

Fit the scalers on the training part only, use spot data, test on several periods in
a row, and compare with a simple model on the same features. Ship it only if its
direction accuracy is above always "up" in most of these periods.
