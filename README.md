# TradeUS 📈

> **Trade Smarter, Not Harder** — A real-time cryptocurrency trading platform powered by AI-driven sentiment analysis, price prediction, and advanced backtesting.

---

## Table of Contents

- [Overview](#overview)
- [Features](#features)
- [Architecture](#architecture)
- [Real-time Price Pipeline](#real-time-price-pipeline)
- [Tech Stack](#tech-stack)
- [Database Design](#database-design)
- [Design Patterns](#design-patterns)
- [Getting Started](#getting-started)
- [Services](#services)
- [Advanced Modules](#advanced-modules)
- [Team](#team)

---

## Overview

TradeUS is a full-stack microservices-based trading platform built for cryptocurrency market analysis. It combines real-time price data streaming, machine learning price prediction, AI-powered sentiment analysis, and a comprehensive backtesting engine — all in a single, unified interface.

The system was designed to evolve through three architectural versions, scaling from a monolithic backend to a fully distributed microservices architecture with message broker, load balancing, and container orchestration.

🎬 [Watch Demo on YouTube](https://www.youtube.com/watch?v=X3NT7YbfFSU)

---

## Features

### 📊 Charts & Analysis
- **Single Chart** — Real-time candlestick/line/bar/area charts with live 1-second updates
- **Multi Chart** — Monitor 2–4 trading pairs simultaneously on one screen
- **Multi Timeframe** — View the same symbol across multiple timeframes (1s, 1m, 1h, 1d) side by side
- **Technical Indicators** — MA, EMA, SMA, BOLL, SAR, BBI, RSI, MACD, VOL and more
- **Drawing Tools** — Trendlines, Fibonacci Retracement, geometric shapes

### 🤖 AI-Powered Tools
- **Price Prediction** — Experimental LSTM for the next BTCUSDT 1h log return, with a published [evaluation](services/prediction-service/eval/report.md) that shows no directional edge
- **Sentiment Analysis** — News classified into Optimism, Greed, Excitement, Fear, Anger, Pessimism with a continuous sentiment score (-1 to +1). Gemini is the default backend; a local RoBERTa encoder can be swapped in with `SENTIMENT_BACKEND=local`
- **AI Chatbot Assistant** — A tool-calling agent that answers market questions from live system data: it queries market and sentiment data and retrieves real headlines from a vector index, then streams a grounded answer
- **News Feed** — Aggregated news from Yahoo Finance, CryptoNews, Reddit with AI-generated summaries and per-article sentiment scores

### 🧪 Backtesting
- Test strategies against historical OHLCV data from Binance
- Pre-built strategy templates: Moving Average Crossover, Bollinger Bands Bounce, RSI Overbought/Oversold, MACD Cross, Volume Breakout
- Custom strategy builder with multi-condition logic (SMA, EMA, Price, RSI, MACD, Bollinger Bands, Keltner Channel, candlestick patterns)
- AI-assisted signal filtering integrated into backtest engine
- Full trade history, win rate, P&L, and visual BUY/SELL/EXIT markers on chart

### 👤 User Management & VIP
- JWT-based authentication (login/register)
- Role-based access: Standard User, VIP Member, Administrator
- VIP subscription (Monthly / Yearly) with VietQR payment integration
- Admin dashboard to approve/reject VIP requests and configure QR payment settings
- Account management with password change and VIP membership details

---

## Architecture

The system evolved through three architectural versions:

### Version 1 — Monolith
Simple Next.js frontend communicating directly with a single backend server via API Gateway. Suitable for early development and small user counts.

### Version 2 — Microservices
System split into independent services: `User Service`, `Sentiment Service`, `Prediction Service`. Added API Gateway for routing. AI/ML tasks separated into Python-based services.

### Version 3 — Production-Ready (Current)
![Architecture](assets/images/architecture.png)


**Key architectural properties:**
- **Performance**: RabbitMQ async processing + Redis caching reduce DB load and latency
- **Scalability**: Each service scales independently; pub/sub allows new consumers without modifying publishers
- **Reliability**: Service isolation prevents cascading failures. Alert emails go through durable RabbitMQ queues; live prices deliberately do not (see below), because a price that arrives late is already stale

---

## Real-time Price Pipeline

```mermaid
flowchart LR
  B["Binance spot WebSocket<br/>klines 1m–1w + 1s trades"] --> C[collector-price]
  C -- "price.{symbol}" --> X{{"RabbitMQ topic exchange<br/>tradex.prices"}}
  X -- "price.#" --> Q1[["queue ws-gateway.ws-gateway-1<br/>non-durable, auto-delete"]]
  X -- "price.#" --> Q2[["queue ws-gateway.ws-gateway-2<br/>non-durable, auto-delete"]]
  Q1 --> G1["ws-gateway-1<br/>NestJS + Socket.IO"]
  Q2 --> G2["ws-gateway-2<br/>NestJS + Socket.IO"]
  R["Binance REST klines"] -.->|"snapshot on subscribe<br/>shared cache + coalescing"| G1 & G2
  G1 & G2 --> N["Nginx (ip_hash)"]
  N --> U["Browsers<br/>one room per symbol:interval"]
```

**Design choices:**
- **One queue per gateway replica.** Every gateway receives every price, and Nginx spreads *connections*, not messages. A shared queue would round-robin, and each update would reach only the clients of one replica.
- **Non-durable, auto-delete queues with auto-ack.** A price is worthless a second later, so nothing is persisted and a dead gateway leaves no queue filling up behind it.
- **Nginx `ip_hash`.** Subscriptions live in the gateway's memory, and Socket.IO can fall back to HTTP long-polling, so a client must keep reaching the same replica.
- **Snapshots on subscribe.** New subscribers get 500 historical candles from Binance REST. Concurrent requests for one `symbol:interval` share one call, and results are cached for up to one candle.
- **Broker outages.** The gateway reconnects to RabbitMQ with exponential backoff and jitter, and restores each subscription with its original options. `/health/ready` returns 503 while the broker is unreachable.

### Measured

All numbers come from scripts in [`scripts/loadtest/`](scripts/loadtest/), and each table links to the raw JSON. They were measured on one laptop (i7-11800H, 16 threads, 7 GB RAM), with the load generator and the services on the same host.

**Capacity** ([`capacity.mjs`](scripts/loadtest/capacity.mjs), [`results/capacity-{1gw,2gw}-run*.json`](scripts/loadtest/results/)):
- Each gateway is capped at 1 vCPU.
- Every client receives 10 price updates/s.
- The SLO is p99 publish→client latency ≤ 100 ms, with ≤ 0.1% of messages missing.
- Each configuration was run three times.

| Gateways | Max clients within SLO | p99 at max | Deliveries/s | Lost messages |
|---|---|---|---|---|
| 1 | 5,000 (3/3 runs; fails at 5,500) | 49–51 ms | 50,000 | 0 |
| 2 | 10,000 (3/3 runs; fails at 11,000) | 55–56 ms | 100,000 | 0 |

**Bugs found and fixed while measuring:**

| Problem | Before | After | Evidence |
|---|---|---|---|
| Each connect/disconnect broadcast `stats` to every client: O(N²) in a reconnect storm | 4k→8k clients: 758 s, 891 timeouts | 42.5 s, 0 failed | [`capacity-{baseline,after}-1gw.json`](scripts/loadtest/results/) |
| A duplicate NestJS provider put a second, handler-less consumer on the price queue | 200 of 400 prices delivered | 400 of 400 | [`delivery-*.json`](scripts/loadtest/results/) |
| The AMQP client gave up after one failed reconnect | 0 / 100 clients streaming after a 33 s broker outage | 100 / 100, all within 5.6 s | [`chaos-rabbit-outage-*.json`](scripts/loadtest/results/) |
| One Binance REST call per symbol per subscribe | 250 calls for 50 clients | 10 calls for 1,000 clients | [`historical-cache-*.json`](scripts/loadtest/results/) |

**Limits:**
- Load tests connect to the gateways directly. With a single source IP, Nginx's `ip_hash` would send every client to one replica.
- A gateway restart drops its clients' subscriptions. Clients must reconnect and subscribe again.

### How to reproduce

```bash
cd scripts/loadtest && npm install

# capacity: RabbitMQ + 2 gateways capped at 1 vCPU each, synthetic feed
docker compose -f bench/docker-compose.bench.yml up -d --build
node capacity.mjs --steps 4500,5000,5500,6000 --rate 10                      # 1 gateway
node capacity.mjs --targets http://127.0.0.1:3002,http://127.0.0.1:3003 \
  --containers tradeus-bench-ws-gateway-1-1,tradeus-bench-ws-gateway-2-1 \
  --steps 9000,10000,11000,12000 --rate 10                                     # 2 gateways
docker compose -f bench/docker-compose.bench.yml down

# delivery check and broker outage, against the dev stack
docker compose -f ../../docker-compose.dev.yml up -d rabbitmq ws-gateway-1 ws-gateway-2
node delivery-check.mjs --count 400
node chaos-rabbit-outage.mjs --clients 100 --outage 30
```

Method, every option, and the caveats for each test: [`scripts/loadtest/README.md`](scripts/loadtest/README.md).

---

## Tech Stack

| Layer | Technology |
|---|---|
| Frontend | Next.js (React) |
| API Gateway | NestJS |
| User Service | NestJS + TypeScript |
| Sentiment Service | Python (FastAPI, Gemini API + optional local RoBERTa) |
| Prediction Service | Python (PyTorch LSTM, TorchScript) |
| Chat Agent Service | Python (FastAPI, LangGraph, Gemini function calling) |
| Message Broker | RabbitMQ |
| Primary Database | MongoDB (Mongoose) |
| Cache | Redis |
| Vector Database | Qdrant (news retrieval for the chat agent) |
| Load Balancer | Nginx (IP Hash) |
| Containerization | Docker + Docker Compose |
| Price Data Source | Binance WebSocket & REST API |
| News Sources | Yahoo Finance, CryptoNews, Reddit |
| AI / LLM | Gemini API (chat agent + sentiment), RoBERTa encoder (local sentiment backend) |
| Payment | VietQR |

---

## Database Design

The system uses **MongoDB** with five main collections:

### `users`
Stores user credentials, roles (`user`, `vip`, `admin`), and VIP subscription metadata (`vipStatus`, `vipPlan`, `vipExpiry`).

### `vip_requests`
Tracks VIP upgrade requests from users including payment plan, amount, and processing status (`PENDING`, `APPROVED`, `REJECTED`).

### `qr_configs`
Admin-managed bank account and QR template configuration for monthly/yearly VIP payment generation via VietQR.

### `collected_news`
Raw news articles scraped from external sources. Includes `metadata.analyzed` flag and reference to the corresponding sentiment record.

### `sentiments`
Stores AI-generated sentiment analysis results per article: numeric `sentiment` score, emotion label, affected trading `symbol`, and the model's `reason`.

### Indexes
```js
// Fast login lookups and duplicate checks
userSchema.index({ email: 1 });
userSchema.index({ username: 1 });

// Efficient news queries by source, sorted newest first
collectedNewsSchema.index({ source: 1, published_at: -1 });
```

---

## Design Patterns

| Pattern | Usage in TradeUS |
|---|---|
| **Singleton** | `RedisService` — single shared Redis connection across the app |
| **Factory** | `PaymentFactory` — creates `MonthlyPayment` or `YearlyPayment` handler by type |
| **Dependency Injection** | NestJS `@Injectable()` — services receive dependencies via constructor |
| **Repository** | `UserRepository` — encapsulates all Mongoose CRUD; services never touch DB directly |
| **Observer / Pub-Sub** | `BinanceKlineClient` publishes kline events; consumers (storage, alerts, analysis) subscribe via callbacks |
| **Adapter** | `BinanceKlineAdapter` — normalizes raw Binance data into the unified `MarketKline` interface |
| **Builder** | `UserBuilder` / `PaymentBuilder` — fluent API for constructing complex objects step by step |
| **Template Method** | `PassportStrategy` base class; `JwtStrategy` and `LocalStrategy` implement only their specific `validate()` logic |
| **Strategy** | `CanActivate` interface with interchangeable guards: `JwtAuthGuard`, `RolesGuard`, `AdminGuard` |
| **Facade** | `AuthService` — exposes `login`, `register`, `refreshTokens`, `getProfile` while hiding JWT, hashing, and microservice calls |

---

## Getting Started

### Prerequisites
- Docker & Docker Compose
- Node.js 18+
- Python 3.10+

### Run the full stack

```bash
git clone https://github.com/HoangThanhMan/TradeUS.git
cd TradeUS
docker-compose -f docker-compose.dev.yml up --build
```

This will spin up:
- MongoDB
- Redis
- RabbitMQ
- API Gateway (NestJS)
- User Service
- Collector Price Service
- Sentiment Service
- Prediction Service
- WebSocket Gateway (×2 instances)
- Nginx Load Balancer
- Next.js Frontend

### Environment Variables

Each service has its own `.env` file. Copy from the provided `.env.example`:

```bash
cp .env.example .env
```

Key variables:

```env
# API Gateway
JWT_SECRET=your_jwt_secret
JWT_REFRESH_EXPIRY=7d

# MongoDB
MONGO_URI=mongodb://localhost:27017/tradex

# Redis
REDIS_HOST=localhost
REDIS_PORT=6379

# RabbitMQ
RABBITMQ_URL=amqp://localhost:5672

# Gemini (AI Chatbot + embeddings)
GEMINI_API_KEY=your_gemini_api_key

# Chat agent (the /api/chatbot route proxies to this service)
CHAT_AGENT_SERVICE_URL=http://localhost:8006

# Qdrant (news retrieval index)
QDRANT_URL=http://localhost:6333

# Sentiment backend: gemini (default) | local
# `local` runs the RoBERTa encoder on CPU and needs no key. LOCAL_MODEL_VARIANT
# picks base (the public checkpoint, currently the more accurate one) or student
# (the LoRA fine-tune).
SENTIMENT_BACKEND=gemini
LOCAL_MODEL_VARIANT=base

# Binance
BINANCE_WS_URL=wss://stream.binance.com:9443
```

---

## Services

Ports are the ones published by `docker-compose.dev.yml`.

| Service | Port | Description |
|---|---|---|
| `nginx` | 80 | Load balancer and single entry point |
| `api-gateway` | 3001 | Central routing, auth, JWT validation |
| `user-service` | 3010 | User CRUD, VIP management, Redis caching |
| `collector-price` | — | Binance WebSocket listener, publishes to RabbitMQ |
| `sentiment-service` | 8001 | News collection + sentiment analysis (Gemini or local RoBERTa) |
| `prediction-service` | 8002 | LSTM model inference, RESTful prediction endpoint |
| `email-service` | 8003 | Consumes RabbitMQ events, sends alert mail |
| `symbol-alert-service` | 8004 | Consumes RabbitMQ alerts, stores to Redis |
| `symbol-subscription-service` | 8005 | Per-user symbol subscriptions |
| `chat-agent-service` | 8006 | Tool-calling market agent with news retrieval, SSE streaming |
| `ws-gateway-1/2` | 3002/3003 | WebSocket gateways behind Nginx load balancer |
| `qdrant` | 6333 | Vector index of news articles |
| `frontend` | 3000 | Next.js web app |

---

## Advanced Modules

### 🧠 Sentiment Analysis (Gemini + local RoBERTa)

Two interchangeable backends sit behind one API, selected with `SENTIMENT_BACKEND`:

- **`gemini`** *(default)* — Gemini 3.1 Flash-Lite classifies each article into one of six emotions (Optimism, Greed, Excitement, Fear, Anger, Pessimism), gives a score in `[-1, +1]`, and names the affected trading pairs of high-volatility news. When Gemini fails, the article stays unscored and is retried later; no substitute score is stored. Every stored document records which backend produced it.
- **`local`** — a RoBERTa encoder on CPU, without an API key or a cost per article. `LOCAL_MODEL_VARIANT` picks the public checkpoint (`base`) or the fine-tune described below (`student`).

#### Which one to use

Every system scored the same 150 articles through the code that scores live news. **The labels are drafts written by a language model and no person has checked them yet**, so the table shows agreement with those drafts, not accuracy.

| System | Agreement (95% interval) | Neutral articles recognised | Latency p50 | Tokens in / out |
|---|---|---|---|---|
| **Gemini 3.1 Flash-Lite, short prompt** *(default)* | **71.3%** (64–78%) | 33% | 1,255 ms | 382 / 82 |
| Gemini 3.1 Flash-Lite, first prompt | 69.3% (62–76%) | 24% | 2,013 ms | 1,172 / 275 |
| Gemini 3.5 Flash-Lite, short prompt | 67.3% (59–74%) | 31% | 1,275 ms | 382 / 81 |
| Local checkpoint, `base` | 59.3% (51–67%) | 44% | 22 ms | – |
| Local fine-tune, `student` | 54.0% (46–62%) | 18% | 26 ms | – |
| Keyword rules (removed from the service) | 46.0% (38–54%) | 49% | 0 ms | – |

*(Always answering "neutral" would reach 36.7%.)*

- The short prompt agrees as often as the first one and needs a third of its tokens.
- The newer Gemini model is not better at this task, so the older one stays.
- Every system struggles with neutral articles. Gemini calls about half of them bullish.

Full comparison: [`eval/report.md`](services/sentiment-service/eval/report.md).

#### The RoBERTa fine-tune

`training/train_distill.py` trains LoRA adapters (rank 16) and two heads, one for the score and one for the emotion, on top of `mrm8488/distilroberta-finetuned-financial-news-sentiment-analysis`.

**The fine-tune does not beat the checkpoint it started from**, so `base` is the default. The Gemini key was suspended when the training set was exported, and its 176 rows carry labels from the keyword rules: the student learned to imitate a rule that is worse than the model it was trained from. Training it again on Gemini labels is open. First write-up, on 50 articles: [`training/report.md`](services/sentiment-service/training/report.md).

### 📉 Price Prediction (LSTM)
- Input features: OHLCV + technical indicators (RSI, MACD, Bollinger Bands) + sentiment score
- Target: Log Return (stabilizes time series, avoids large absolute price swings)
- Preprocessing: `RobustScaler` (IQR-based, resistant to pump/dump outliers)
- Sliding window: 24 past candles → predict 1 future candle
- Training: PyTorch + CUDA on Colab, Adam optimizer, MSE loss
- Deployment: TorchScript (`.pt`) compiled model served via FastAPI microservice with zero-downtime model swapping

**Measured, and it does not yet beat a coin flip.** On the notebook's own chronological test split (4,995 BTCUSDT 1h bars) the model calls direction correctly on **49.1%** of bars, against a 50.9% majority-class floor, and its RMSE on log returns (0.005883) does not improve on the zero-change baseline (0.005874). The harness also scores the live serving path, which gives **49.6%**. An earlier version of the service fed the model unfinished candles and indicators on a different scale; a test now compares every live indicator with the `ta` library used in training. Full write-up: [`eval/report.md`](services/prediction-service/eval/report.md).

### 💬 Grounded Chat Agent (tool calling + retrieval)

`chat-agent-service` answers market questions from live system state instead of the model's own memory. Gemini is given three tools and decides which to call:

| Tool | Backed by |
|---|---|
| `get_market_snapshot(symbol)` | `prediction-service`, measured 24-hour data |
| `get_sentiment_summary(symbol, days?)` | `sentiment-service` |
| `search_news(query, symbol?)` | Qdrant top-k over the `news_chunks` index |

The turn is a LangGraph state machine: at most 3 tool rounds, tools of one round run concurrently, and the text streams to the browser while Gemini is still writing. Conversations are kept in MongoDB for 7 days, so "and ETH?" works. Every turn ends with a trace of the tools that ran, their arguments and duration, and the tokens used.

Only signed-in users can ask, at most 5 questions a minute each. When everybody together asks more than the free model quota allows, the answer comes from fixed rules instead of an error.

**Answers can be checked.** The model cites articles by number and never sees a link; the links under an answer come from the index. After the last word, every figure is compared with the tool results, and one that is not there is named in a notice.

**A failure never becomes a made-up answer.** A tool that fails returns an error the model can report. When Gemini fails before the first word, a keyword planner answers from the same tools and says that no model wrote the text; when it fails later, the user sees that the answer was cut off.

How it works and why: [`services/chat-agent-service/README.md`](services/chat-agent-service/README.md).

### 🐳 Docker Compose
All services are containerized and declared in `docker-compose.dev.yml` with explicit network topology, port bindings, and dependency ordering. Services include infrastructure (MongoDB, Redis, RabbitMQ, Qdrant), data collection, AI/ML, backend, WebSocket cluster, and load balancer. `docker-compose.prod.yml` is the deployment variant.

### 💳 VietQR Payment
Admin configures bank account details once via the Admin Panel. The system uses the VietQR library to encode payment metadata into a standard QR code, which is rendered on the VIP checkout page. Users scan with any Vietnamese banking app — all fields pre-populated.

---

## Team

| Student ID | Name |
|---|---|
| 22120192 | Nguyễn Đăng Long |
| 22120200 | Hoàng Thanh Mẫn |
| 22120212 | Trần Đức Minh |

**Faculty of Information Technology — University of Science, VNU-HCM**
Designed & developed: February 2026

---

## References

1. Sam Newman, *Building Microservices*, O'Reilly Media, 2015
2. Martin Fowler, "Microservices Architecture", martinfowler.com
3. Docker Documentation — docker.com
4. RabbitMQ Documentation — rabbitmq.com
5. Redis Documentation — redis.io
6. NestJS Official Documentation — docs.nestjs.com
7. Binance API Documentation — binance-docs.github.io
8. Next.js Documentation — nextjs.org
9. Ian Goodfellow et al., *Deep Learning*, MIT Press, 2016
10. AWS Auto Scaling and Load Balancing — aws.amazon.com

---

> ⚠️ *Price predictions and sentiment scores are for informational purposes only and do not constitute financial advice.*