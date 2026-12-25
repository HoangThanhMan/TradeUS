# Prediction Service

Serves an experimental LSTM for the next hourly BTCUSDT return, and measured market data for the chat agent. The model does not beat chance on direction; read its [model card](models/README.md) before using the output.

## Overview

The Prediction Service is part of the TradeUS microservices architecture. It:

1. **Subscribes** to the prices `collector-price` publishes and keeps the last 200 closed hourly candles of each pair
2. **Reads** the current news sentiment from `sentiment-service` over HTTP
3. **Predicts** the next hourly return of BTCUSDT
4. **Reports** the last close, 24-hour change, range, RSI and volatility of every pair it holds

## Architecture

```
┌─────────────────┐     RabbitMQ      ┌────────────────────┐
│ collector-price │ ───────────────▶  │ prediction-service │
└─────────────────┘   tradex.prices   │                    │
                                      │  ┌──────────────┐  │
                                      │  │ LSTM Model   │  │
┌──────────────────┐   HTTP API       │  │              │  │
│ sentiment-service│ ◀─────────────── │  └──────────────┘  │
└──────────────────┘                  │         │          │
                                      │         ▼          │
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
2. **Sentiment Data**: `prediction-service` → HTTP API → `sentiment-service`
3. **Predictions**: `API Gateway` → HTTP API → `prediction-service`
4. **Frontend**: `Frontend` → `API Gateway` → Prediction Results

## Features

- **BTCUSDT 1h only**: The checkpoint was trained on this pair; any other pair or interval gets a 422
- **Closed candles only**: Updates of an unfinished candle are dropped, and a gap in the history blocks predictions until it is refilled
- **Backfill**: Loads the last 200 hourly candles from the Binance spot API at startup, after a gap, and when a request finds that the live stream has missed a candle
- **No outdated prices**: When a closed candle is missing and cannot be loaded, snapshot and prediction answer 503 and name the time of the last price
- **Training-equivalent indicators**: RSI, MACD and Bollinger width are tested against the `ta` library used in training
- **Experimental signal**: The model does not beat a majority-class baseline on direction; see [eval/report.md](eval/report.md)

## API Endpoints

### Health Checks
- `GET /health` - Basic health check
- `GET /health/ready` - Readiness check (model + RabbitMQ)
- `GET /health/live` - Liveness check

### Predictions
- `GET /predictions/predict?symbol=BTCUSDT&interval=1h` - Get prediction
- `GET /predictions/buffer-status` - Check data buffer status
- `GET /predictions/model-info` - Get model information
- `GET /predictions/symbols` - List available symbols
- `POST /predictions/update-sentiment` - Manual sentiment update; through the API gateway for admins only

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

# Sentiment Service
SENTIMENT_SERVICE_URL=http://localhost:8001
```

### Training the Model

Use the Jupyter notebook at `notebook/train_v3.ipynb` to train the model:

1. Prepare sentiment data (CSV with Date and Accurate Sentiments columns)
2. Run all cells in the notebook
3. Copy the saved file to `services/prediction-service/models/crypto_predictor_btcusdt.pt`
4. Run `python -m app.ml.evaluate` and update the [model card](models/README.md)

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

- `sentiment-service`: `GET /sentiments/symbol/{symbol}`
- Binance spot REST API: hourly candles at startup and after a gap

## Response Format

### Prediction Response

```json
{
  "symbol": "BTCUSDT",
  "interval": "1h",
  "current_price": 43250.50,
  "predicted_price": 43450.25,
  "price_change": 199.75,
  "price_change_percent": 0.46,
  "signal": "BUY",
  "signal_color": "lightgreen",
  "message": "Giá có xu hướng tăng nhẹ",
  "sentiment": 0.25,
  "timestamp": "2024-01-15T10:30:00Z",
  "model_info": {
    "window_size": 24,
    "buffer_size": 199
  }
}
```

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
