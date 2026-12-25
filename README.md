# TradeUS 📈

> Real-time crypto analytics: live charts, backtesting, and an AI agent that answers from the platform's own data. Every AI part has an evaluation in this repository, including the ones that did not work.

---

## Table of Contents

- [Overview](#overview)
- [Results at a Glance](#results-at-a-glance)
- [Features](#features)
- [The Chat Agent](#the-chat-agent)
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

TradeUS is a microservices platform for watching and analysing the crypto market. It streams prices from Binance to the browser, collects news and scores its sentiment, tests trading strategies on historical data, and has a chat agent that looks all of this up to answer questions.

A Next.js web app talks to NestJS gateways; the AI parts are Python services (FastAPI). RabbitMQ, MongoDB, Redis and Qdrant connect and store the data.

🎬 [Watch Demo on YouTube](https://www.youtube.com/watch?v=X3NT7YbfFSU)

---

## Results at a Glance

| Part | Measured | Evidence |
|---|---|---|
| Chat agent | Passes every rule-based check on 28 of 30 test questions; the first version passed 13 | [Report](services/chat-agent-service/eval/report.md) |
| News search | Embedding search reaches a Recall@5 of 0.97 on 21 test queries. Keyword search, hybrid search and a reranker were tried and not better, so they were left out | [Report](services/chat-agent-service/eval/retrieval_report.md) |
| News sentiment | Gemini agrees with 71% of 150 labels, a local RoBERTa model with 59%, keyword rules with 46%. The LoRA fine-tune of the local model scored lower than the original (54%) | [Report](services/sentiment-service/eval/report.md), [model card](services/sentiment-service/training/artifacts/lora_adapter/README.md) |
| Price prediction | The LSTM calls the direction of the next hour right in 53.4% of 34,745 hours from 2023 to 2026; always guessing "up" gets 50.6%. Trading fees are larger than this edge, so it is marked experimental and the agent does not use it | [Report](services/prediction-service/eval/report.md), [model card](services/prediction-service/models/README.md) |
| Live prices | Two gateways serve 10,000 clients with 100,000 updates a second at a p99 latency of 55–56 ms, on one laptop | [Measurements](#measured) |

**The labels behind the first three rows are drafts written by a language model.** No person has checked them yet, so these numbers compare versions with each other; they are not accuracy against the truth.

---

## Features

### 📊 Charts & Analysis
- **Single Chart** — Real-time candlestick/line/bar/area charts with live 1-second updates
- **Multi Chart** — Monitor 2–4 trading pairs simultaneously on one screen
- **Multi Timeframe** — View the same symbol across multiple timeframes (1s, 1m, 1h, 1d) side by side
- **Technical Indicators** — MA, EMA, SMA, BOLL, SAR, BBI, RSI, MACD, VOL and more
- **Drawing Tools** — Trendlines, Fibonacci Retracement, geometric shapes

### 🤖 AI-Powered Tools
- **Price Prediction** — Experimental LSTM that gives the chance that the next BTCUSDT 1h candle closes higher, shown together with its [measured hit rate](services/prediction-service/eval/report.md)
- **Sentiment Analysis** — News classified into Optimism, Greed, Excitement, Fear, Anger, Pessimism with a continuous sentiment score (-1 to +1). Gemini is the default backend; a local RoBERTa encoder can be swapped in with `SENTIMENT_BACKEND=local`
- **AI Chat Assistant** — An agent that looks up prices, sentiment and news before it answers, cites its articles, remembers the conversation, and checks its own figures. [How it works](#the-chat-agent)
- **MCP Server** — The agent's three tools for Claude Code, Claude Desktop and other MCP clients
- **News Feed** — News from Yahoo Finance and Reddit, each article with a sentiment score and the reason for it

### 🧪 Backtesting
- Test strategies against historical OHLCV data from Binance
- 13 strategy templates, among them Moving Average Crossover, Bollinger Bands Bounce, RSI Overbought/Oversold, MACD Cross and Volume Breakout
- Custom strategy builder with multi-condition logic (SMA, EMA, price, RSI, MACD, Bollinger Bands, volume)
- Full trade history, win rate, P&L, and visual BUY/SELL/EXIT markers on chart

### 👤 User Management & VIP
- JWT-based authentication (login/register)
- Role-based access: Standard User, VIP Member, Administrator
- VIP subscription (Monthly / Yearly) with VietQR payment integration
- Admin dashboard to approve/reject VIP requests and configure QR payment settings
- Account management with password change and VIP membership details

---

## The Chat Agent

`chat-agent-service` answers market questions from the platform's own data instead of the model's memory. It is a [LangGraph](https://github.com/langchain-ai/langgraph) state machine around Gemini 3.5 Flash-Lite:

```mermaid
flowchart TB
  U["Browser"] -- "question, login token" --> A["Login and limits"]
  A --> M["model: Gemini"]
  M -- "asks for data" --> T["tools: in parallel, 3 rounds at most"]
  T --> M
  T --- P[("prediction-service<br/>24-hour market data")]
  T --- S[("sentiment-service<br/>mood of the news")]
  T --- Q[("Qdrant<br/>news articles")]
  M -- "figures without current data" --> V["ask again, a tool is required"]
  V --> M
  M -- "model unavailable" --> R["rules: answer without a model"]
  M -- "answer" --> F["finish: sources, check of every figure"]
  R --> F
  F -- "text, sources, notices" --> O["Browser"]
  F --- D[("MongoDB<br/>conversation, trace")]
```

| Tool | Backed by |
|---|---|
| `get_market_snapshot(symbol)` | `prediction-service`: last close, change, range, RSI and volatility of 24 hours |
| `get_sentiment_summary(symbol, days?)` | `sentiment-service`: average score and number of articles |
| `search_news(query, days?, sort?, limit?)` | Qdrant: articles by meaning, optionally the latest first |

- **Answers can be checked.** The model cites articles by number and never sees a link; the links under an answer come from the index. Every figure is compared with what the tools returned, and one that is not there is named in a notice.
- **No figures without data.** An answer for which nothing was looked up is held back. If it contains a figure that is not in the data, nobody sees it and the model has to call a tool. Data from earlier in the conversation counts only within the same hour.
- **Text streams while it is written**, and conversations are remembered for 7 days, so "and ETH?" works.
- **A failure never becomes a made-up answer.** When Gemini is unavailable, fixed rules answer from the same tools and say that no model wrote the text.
- **Use is limited and recorded.** Only signed-in users can ask: 5 questions a minute and 200,000 tokens a day each. Every turn leaves a record of its tools, tokens, cost and speed, without the question; the user appears only as a keyed hash.
- **The news index stays current.** New articles are searchable after about five minutes.

### How it is evaluated

80 questions run against frozen prices, scores and articles, and fixed rules score the answers; no model judges them. 50 questions were used while changing prompts, 30 only to compare versions. The table shows those 30:

| | First version | Now |
|---|---|---|
| **Passes every check that applies** | **13 of 30** (43%, 95% interval 27–61%) | **28 of 30** (93%, 79–98%) |
| Calls the right tools | 25 of 30 | 29 of 30 |
| Every figure is in the data | 25 of 25 | 25 of 25 |
| Cites a returned article and invents none | 6 of 12 | 10 of 12 |
| Cites an article that answers the question | 1 of 8 | 7 of 8 |
| News is recent, or its date is stated | 0 of 4 | 4 of 4 |
| Declines what it cannot answer | 5 of 6 | 6 of 6 |
| First text after, p50 / p95 | 5.0 s / 8.9 s | 3.5 s / 8.2 s |
| List price of 1,000 answers | $0.99 | $1.04 |

The path was not straight. The version in between that added numbered sources passed fewer questions (20) than the one before it (25), and three of its 80 answers contained invented figures. All three had looked nothing up, which is why such answers are now held back. Two of the three were test questions, so the current test result is a little optimistic. The two questions that still fail are about news. The [report](services/chat-agent-service/eval/report.md) has all four versions, every check and every failed question.

### Design decisions

| Decision | Why |
|---|---|
| LangGraph, but no LangChain code | The turn has branches, a loop and a memory that must survive a restart. The model is called through Google's SDK, because streaming, token counts and retries need fields of the raw response |
| Embedding search only | A rule fixed in advance: something more complex must raise Recall@5 by 0.05. Neither hybrid search nor a reranker did |
| No price forecast as a tool | The LSTM is right only slightly more often than a coin flip, and an agent would present it with confidence |
| Rules score the answers, not a model | A score can be recomputed and explained, and costs nothing |
| Checks warn after the answer instead of blocking it | Holding every answer back would give up streaming. Only answers without a lookup are held back, because that is where the model invents |
| Agent and tools in one process, MCP only for others | A protocol in between would only add a hop |

### Limitations

- **Labels**: no person has checked the evaluation labels yet, and 30 test questions leave wide intervals.
- **Checks** compare figures and source numbers. They cannot tell whether a sentence says what the cited article says.
- **News** comes as short summaries: half of the 412 articles in the evaluation have fewer than 152 characters. The agent knows no more about an event than its summary says.
- **Search period**: the agent sometimes looks only at the last days although nobody asked for that, and then misses older articles.
- **Coins**: market and sentiment data exist for BTC, ETH, BNB, SOL and XRP only.
- **One replica**: the limits per minute are counted in memory.
- **Free model tier**: Google may use prompts sent through it to improve its products. Personal data does not belong in the chat.

Events, configuration, failure cases and the MCP setup: [`services/chat-agent-service/README.md`](services/chat-agent-service/README.md).

---

## Architecture

```mermaid
flowchart LR
  B["Browser"] --> N["Nginx"]
  N --> W["web<br/>Next.js"]
  N -- "REST" --> G["api-gateway<br/>login, routing"]
  N -- "WebSocket" --> S["ws-gateway × 2"]
  W -- "chat" --> C["chat-agent-service<br/>LangGraph, Gemini"]
  G --> U["user-service"]
  G --> Y["symbol-subscription-service"]
  G --> E["sentiment-service<br/>Gemini or RoBERTa"]
  G --> P["prediction-service<br/>LSTM, market data"]
  C --> E
  C --> P
  C --- Q[("Qdrant")]
  F["Yahoo, Reddit"] --> E
  I["Binance"] --> K["collector-price"]
  K -- "prices" --> R{{"RabbitMQ"}}
  E -- "scores, alerts" --> R
  R -- "prices, scores, alerts" --> S
  R -- "prices" --> P
  R -- "alerts" --> A["symbol-alert-service"]
  A -- "e-mail jobs" --> R
  R --> L["email-service"]
  U --- D[("MongoDB")]
  Y --- D
  E --- D
  C --- D
  A --- X[("Redis")]
```

The project began as one backend, was split into services, and moved its events to RabbitMQ in the third version.

- **Events go through RabbitMQ.** A new consumer needs no change in the publisher. [`docs/messaging.md`](docs/messaging.md) lists every exchange, key and queue.
- **Services fail one at a time.** Without Gemini the chat answers from rules and news waits for its score. Without a price feed the rest keeps working.
- **What must not get lost is stored, what ages is not.** Alert e-mails go through durable queues. Live prices do not, because a price that arrives late is worthless.
- **The chat agent checks the login itself.** The web app calls it directly. The other Python services check no login of their own and are reached from outside only through the gateway.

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
| Prediction Service | Python (FastAPI, PyTorch LSTM) |
| Chat Agent Service | Python (FastAPI, LangGraph, Gemini function calling, MCP) |
| Message Broker | RabbitMQ |
| Primary Database | MongoDB (Mongoose) |
| Alert cooldowns | Redis |
| Vector Database | Qdrant (news retrieval for the chat agent) |
| Load Balancer | Nginx (IP Hash) |
| Containerization | Docker + Docker Compose |
| Price Data Source | Binance WebSocket & REST API |
| News Sources | Yahoo Finance, Reddit |
| AI / LLM | Gemini API (chat agent + sentiment), RoBERTa encoder (local sentiment backend) |
| Payment | VietQR |

---

## Database Design

**MongoDB** holds everything that has to survive a restart:

| Collection | Content |
|---|---|
| `users` | Login, role (`user`, `vip`, `admin`) and VIP status |
| `vip_requests` | Upgrade requests with plan, amount and status |
| `qr_configs` | Bank account and QR template for VIP payments, managed by an admin |
| `collected_news` | Articles from Yahoo and Reddit. `analyzed` and `sentiment_id` link an article to its score |
| `subscriptions` | Who wants alerts for which trading pair |
| `sentiments` | One score per article: value, emotion, trading pair, reason, and the `backend` that produced it |
| `agent_traces` | One record per chat turn: tools, tokens, cost, speed and outcome, without the question. Deleted after 30 days |
| `checkpoints`, `checkpoint_writes` | Conversations of the chat agent. Deleted after 7 days |

**Qdrant** holds the news a second time, as one vector per article in `news_chunks`. It can be rebuilt from MongoDB at any time.

---

## Design Patterns

| Pattern | Where |
|---|---|
| **State machine** | [`graph.py`](services/chat-agent-service/app/graph.py): one chat turn, with a loop for tools and a way out when the model fails |
| **Publish/subscribe** | Topic exchanges between the services: [`docs/messaging.md`](docs/messaging.md) |
| **Repository** | [`SentimentRepository`](services/sentiment-service/app/repositories/sentiment_repository.py): the only place that reads scores, so that keyword scores are filtered out once |
| **Strategy** | Two sentiment backends behind one call; `JwtStrategy` and `LocalStrategy` for the login |
| **Dependency injection** | NestJS providers; the chat agent gets its model as an argument, so the tests use a scripted one |
| **Guards** | `JwtAuthGuard` and `RolesGuard` in [`packages/auth-shared`](packages/auth-shared): who may call a route |
| **Facade** | [`AuthService`](apps/api-gateway/src/auth/auth.service.ts) hides tokens, password hashes and the calls to `user-service` |

---

## Getting Started

### Prerequisites
- Docker with Compose
- For work outside Docker: Node.js 20.9 or later and Python 3.11
- Optional: a [Gemini API key](https://aistudio.google.com/apikey). Without one the chat answers from fixed rules and news stays unscored

### Run the full stack

```bash
git clone https://github.com/HoangThanhMan/TradeUS.git
cd TradeUS
cp .env.example .env          # set GEMINI_API_KEY; the rest has defaults for development
docker compose -f docker-compose.dev.yml up -d --build
```

Then open http://localhost. The whole stack is heavy; to try only a part, name its services, for example the chat agent with its data:

```bash
docker compose -f docker-compose.dev.yml up -d --build \
  mongodb qdrant rabbitmq redis sentiment-service prediction-service chat-agent-service
```

`.env.example` explains every variable for the Compose files. A Python service that runs outside Docker reads its own `.env`; copy the `.env.example` next to it.

### Tests

```bash
npm ci && npm test                                     # shared packages, gateways, services in Node
cd services/chat-agent-service && python -m pytest     # the same in every Python service
```

No test needs a database, a broker or an API key. CI runs them for every pull request, together with type checks and linting.

---

## Services

Ports are the ones published by `docker-compose.dev.yml`.

| Service | Port | Description |
|---|---|---|
| `nginx` | 80 | Load balancer and single entry point |
| `api-gateway` | 3001 | Central routing, auth, JWT validation |
| `user-service` | 3010 | Users, VIP requests, payment settings |
| `collector-price` | — | Binance WebSocket listener, publishes to RabbitMQ |
| `sentiment-service` | 8001 | News collection + sentiment analysis (Gemini or local RoBERTa) |
| `prediction-service` | 8002 | LSTM model inference, RESTful prediction endpoint |
| `email-service` | 8003 | Consumes RabbitMQ events, sends alert mail |
| `symbol-alert-service` | 8004 | Turns sentiment alerts into e-mails and notifications, with a cooldown in Redis |
| `symbol-subscription-service` | 8005 | Per-user symbol subscriptions |
| `chat-agent-service` | 8006 | Chat agent: tools, news search, memory, SSE streaming |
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
| Keyword rules (for development only) | 46.0% (38–54%) | 49% | 0 ms | – |

*(Always answering "neutral" would reach 36.7%.)*

- The short prompt agrees as often as the first one and needs a third of its tokens.
- The newer Gemini model is not better at this task, so the older one stays.
- Every system struggles with neutral articles. Gemini calls about half of them bullish.

Full comparison: [`eval/report.md`](services/sentiment-service/eval/report.md).

#### The RoBERTa fine-tune

`training/train_distill.py` trains LoRA adapters (rank 16) and two heads, one for the score and one for the emotion, on top of `mrm8488/distilroberta-finetuned-financial-news-sentiment-analysis`.

**The fine-tune does not beat the checkpoint it started from**, so `base` is the default. The Gemini key was suspended when the training set was exported, and its 176 rows carry labels from the keyword rules: the student learned to imitate a rule that is worse than the model it was trained from. Training it again on Gemini labels is open. [Model card](services/sentiment-service/training/artifacts/lora_adapter/README.md); first write-up, on 50 articles: [`training/report.md`](services/sentiment-service/training/report.md).

### 📉 Price Prediction (LSTM)
- Question: will the next BTCUSDT 1h candle close higher than the last one?
- Input: the last 24 closed candles from Binance spot, as log return, log volume, RSI, MACD and Bollinger Band width
- Training: PyTorch, cross-entropy on the direction, early stopping, in [`training/walk_forward.py`](services/prediction-service/training/walk_forward.py). The service computes its inputs with the same functions
- Test: eight half-years in a row, each predicted by models that saw only the time before it
- Serving: FastAPI loads the weights once at startup, keeps the last 200 closed candles, and refuses to predict across a gap in the data

**Measured: slightly better than a coin flip, and not enough to trade on.** The LSTM is right in **53.4%** of 34,745 hours (95% interval 52.9–53.8%), always saying "up" in 50.6%. It was right in 55.2% of the hours in 2023 and in 52.1% in 2026. Gradient boosting reaches 53.3% with the same input, and a normal trading fee is many times larger than what the model earns.

The first version had no edge at all. It learned how far the price moves instead of whether it rises, and its input missed the newest candle; the report shows what each mistake cost. Full write-up: [`eval/report.md`](services/prediction-service/eval/report.md); summary: [model card](services/prediction-service/models/README.md).

### 🐳 Docker Compose
All services are containerized and declared in `docker-compose.dev.yml` with explicit network topology, port bindings, and dependency ordering. Services include infrastructure (MongoDB, Redis, RabbitMQ, Qdrant), data collection, AI/ML, backend, WebSocket cluster, and load balancer. `docker-compose.prod.yml` is the deployment variant.

### 💳 VietQR Payment
Admin configures bank account details once via the Admin Panel. The VIP checkout page shows a [VietQR](https://vietqr.io) code built from them, so a Vietnamese banking app fills in all fields after a scan. An admin approves the request once the money has arrived.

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