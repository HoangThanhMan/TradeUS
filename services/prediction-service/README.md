# Prediction Service

Says how likely the next hourly BTCUSDT candle closes higher, with an experimental LSTM, and serves measured market data for the chat agent. The model is right only slightly more often than a coin flip; read its [model card](models/README.md) before using the output.

## Overview

The Prediction Service is part of the TradeUS microservices architecture. It:

1. **Subscribes** to the prices `collector-price` publishes and keeps the last 200 closed hourly candles of each pair
2. **Predicts** whether the next hourly candle of BTCUSDT closes higher
3. **Reports** the last close, 24-hour change, range, RSI and volatility of every pair it holds

## Architecture

```
┌─────────────────┐     RabbitMQ      ┌────────────────────┐
│ collector-price │ ───────────────▶  │ prediction-service │
└─────────────────┘   tradex.prices   │                    │
                                      │  ┌──────────────┐  │
                                      │  │ LSTM Model   │  │
┌──────────────────┐     REST API     │  │              │  │
│ Binance (candles │ ◀─────────────── │  └──────────────┘  │
│ missed earlier)  │                  │         │          │
└──────────────────┘                  │         ▼          │
                                      │  ┌──────────────┐  │
                                      │  │  Prediction  │  │
                                      │  └──────────────┘  │
                                      └────────┬───────────┘
                                               │
                                          HTTP API
                                               │
                                      ┌────────▼────────┐
                                      │   API Gateway   │
                                      └────────┬────────┘
                                               │
                                               ▼
                                          Frontend
```

## Data Flow

1. **Price Data**: `collector-price` → RabbitMQ → `prediction-service`
2. **Predictions**: `API Gateway` → HTTP API → `prediction-service`
3. **Frontend**: `Frontend` → `API Gateway` → Prediction Results

## Features

- **BTCUSDT 1h only**: The model was trained on this pair; any other pair or interval gets a 422
- **Closed candles only**: Updates of an unfinished candle are dropped, and a gap in the history blocks predictions until it is refilled
- **Backfill**: Loads the last 200 hourly candles from the Binance spot API at startup, after a gap, and when a request finds that the live stream has missed a candle
- **No outdated prices**: When a closed candle is missing and cannot be loaded, snapshot and prediction answer 503 and name the time of the last price
- **One source of features**: Training and serving call the same functions in `app/ml/indicators.py`, which a test compares with the `ta` library
- **A probability, no trading signal**: The answer is the chance of a higher close, corrected so that it is not overconfident; [eval/report.md](eval/report.md) shows how far to trust it

## API Endpoints

### Health Checks
- `GET /health` - Basic health check
- `GET /health/ready` - Readiness check (model + RabbitMQ)
- `GET /health/live` - Liveness check

### Predictions
- `GET /predictions/predict?symbol=BTCUSDT&interval=1h` - Chance that the next candle closes higher
- `GET /predictions/buffer-status` - Check data buffer status
- `GET /predictions/model-info` - Inputs, end of the training data and measured hit rate of the model
- `GET /predictions/symbols` - List available symbols

### Market
- `GET /market/snapshot?symbol=ETHUSDT` - Last close, 24h change and range, RSI and volatility from closed hourly candles; 404 for an unknown symbol, 503 with fewer than 25 candles or without current prices

## Setup

### Prerequisites

- Python 3.11+
- RabbitMQ server
- Trained model file (`.pt` checkpoint)

### Installation

```bash
# Navigate to service directory
cd services/prediction-service

# Create virtual environment
python -m venv venv
source venv/bin/activate  # Linux/Mac
# or
.\venv\Scripts\activate  # Windows

# Install dependencies
pip install -r requirements.txt
pip install -e ../../packages/py-common   # shared RabbitMQ connection
```

### Configuration

Copy `.env.example` to `.env` and configure:

```env
# Service
SERVICE_NAME=prediction-service
PORT=8002

# RabbitMQ
RABBITMQ_URL=amqp://guest:guest@localhost:5672

# Model
MODEL_PATH=models/crypto_predictor_btcusdt.pt
```

### Training the Model

```bash
pip install -r training/requirements.txt
python -m training.walk_forward   # about half an hour on ten CPU cores
python -m eval.report
```

`walk_forward` downloads the candles from Binance, trains and tests on eight half-years in a row, and writes `eval/predictions.npz` and the model file. `report` writes [eval/report.md](eval/report.md) from these predictions, and a test fails when the two do not match. Update the [model card](models/README.md) afterwards. To test on newer data, move `UNTIL` and `PERIODS` in `training/data.py`.

### Running

```bash
# Development
uvicorn app.main:app --reload --port 8002

# Production
uvicorn app.main:app --host 0.0.0.0 --port 8002
```

Keep it to one worker. The candles live in the memory of the process, and several workers would share one queue, so each would see only part of the prices.

## Docker

```bash
# Build
docker build -t tradeus/prediction-service .

# Run
docker run -p 8002:8002 --env-file .env tradeus/prediction-service
```

## RabbitMQ Exchanges

The reference for all queues is [`docs/messaging.md`](../../docs/messaging.md).

- Subscribed: `tradex.prices` (topic), routing key `price.#`
- Published: `prediction.exchange` (topic), routing key `prediction.{symbol}.{interval}`; nothing consumes it yet

## HTTP APIs it calls

- Binance spot REST API: hourly candles at startup and after a gap

## Response Format

### Prediction Response

```json
{
  "symbol": "BTCUSDT",
  "interval": "1h",
  "as_of": "2024-01-15T10:00:00Z",
  "last_close": 43250.50,
  "probability_up": 0.5132
}
```

`probability_up` is the chance that the next candle closes higher than `last_close`. `as_of` is the time when the last candle closed.

## Development

```bash
# Run tests
pytest tests/

# Format code
black app/
ruff check app/

# Type checking
mypy app/
```

## Related Services

- [collector-price](../collector-price/README.md) - Price data collection
- [sentiment-service](../sentiment-service/README.md) - Sentiment analysis
- [ws-gateway](../../apps/ws-gateway/README.md) - WebSocket gateway
