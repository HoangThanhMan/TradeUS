# WebSocket load test

Opens N concurrent Socket.IO clients against `ws-gateway` (`/prices` namespace),
subscribes each to the same symbols and interval the frontend uses, and reports
connection outcomes, throughput, latency, and optionally RabbitMQ backlog.

## Setup

```bash
cd scripts/loadtest
npm install
```

Start only what the price path needs:

```bash
docker compose -f docker-compose.dev.yml up -d \
  rabbitmq redis mongodb collector-price ws-gateway-1 ws-gateway-2 nginx
```

## Runs

Direct to both gateways (bypasses nginx's per-IP limits):

```bash
node ws-load.mjs --clients 1000 --ramp 50 --duration 60 \
  --rabbit-api http://localhost:15672 --out results/direct-1000.json
```

Through nginx. All clients share one source IP, so `limit_req` (10 r/s, burst 20)
and `limit_conn` (50) apply to the whole run, and `ip_hash` sends every client to
the same gateway:

```bash
node ws-load.mjs --targets http://localhost --clients 50 --ramp 8 \
  --out results/nginx-50.json
```

`node ws-load.mjs --help` lists every option.

## What the numbers mean

| Field | Meaning |
|---|---|
| `connections.failed` | Connect error, or no subscribe ack within `--connect-timeout` |
| `connections.droppedDuringMeasure` | Subscribed, then disconnected by the server or network during the window. Reconnection is disabled so drops are visible |
| `connections.byGatewayInstance` | From the gateway's `connected` event. Through nginx this shows the `ip_hash` distribution |
| `messages.perClientPerSecond` | `price` events received per live client per second |
| `messages.perSymbolPerClientPerSecond` | Same, split by symbol. Use this to check the per-client rate against what the collector publishes |
| `messages.perClientInWindow.clientsWithZero` | Live clients that got no price data at all. Should be 0 |
| `latencyMs` | Gateway emit to client receipt, from the `timestamp` set in `price.gateway.ts`. Not end-to-end from Binance. Valid only on the same host (shared clock) |
| `messages.historicalLatencyMs` | `subscribe` sent → each `historical` snapshot received. Includes the gateway's Binance REST call, or its cache |
| `rabbitmq.backlog*` | `messages_ready + messages_unacknowledged` summed over all queues. Flat near 0 means consumers keep up; growing means they do not |

Only `price` events inside the measurement window count. Ramp-up and warm-up are
excluded, and so are the `historical` snapshots sent on subscribe.

## Caveats

- **Binance REST load.** Each subscribe sends a historical snapshot per symbol.
  The gateway shares those snapshots (see *Historical snapshot cache* below), so
  a burst of subscribes costs one Binance REST call per symbol × interval per TTL
  rather than one per client. `GET /health` → `historical.restCalls` shows the
  real count; check it, and `historicalSnapshotsReceived` against
  `historicalSnapshotsExpected`, after every run.
- **Single host.** Client and server share the machine. This leaves out real
  network latency, and the load generator competes with the containers for CPU.
- **Tested is not maximum.** A clean run at N clients does not mean N is the limit.
  To find the limit, raise `--clients` until failures, drops, latency or backlog
  start to climb.

## Chaos test: RabbitMQ outage

`chaos-rabbit-outage.mjs` checks that the gateways survive a broker outage. It
publishes synthetic prices straight to `tradex.prices` (no Binance, no
`collector-price` needed), connects N clients, stops the RabbitMQ container for
`--outage` seconds, starts it again, and measures:

- how many clients get prices again, and how long after the broker accepts
  connections the first one arrives
- whether any Socket.IO client was dropped (it should not be: only the gateway's
  broker connection breaks, not the client's)
- `/health/ready` before, during and after (expected 200 / 503 / 200), and how
  long until every gateway is fully ready again
- the gateway queues afterwards: still non-durable + auto-delete, one consumer each

It exits 0 on PASS, 1 on FAIL.

```bash
docker compose -f docker-compose.dev.yml up -d rabbitmq ws-gateway-1 ws-gateway-2
node chaos-rabbit-outage.mjs --clients 100 --outage 30
```

Each subscribe gets a historical snapshot, which the gateway serves from its
shared cache (see below), so this costs only a handful of Binance REST calls.

### Results

Same host, 2 gateway processes, 100 clients, broker stopped for ~33 s
(`docker stop` itself takes ~6 s), synthetic feed at 10 msg/s.
Raw output is in `results/chaos-rabbit-outage-*.json`.

| Run | Clients streaming again | Sockets dropped | First price after broker up (p50 / max) | All gateways ready after broker up | `/health/ready` during outage |
|---|---|---|---|---|---|
| Before fix | **0 / 100** (none within 60 s) | 0 | — | never | 200 (wrongly healthy) |
| After fix, run 1 | 100 / 100 | 0 | 4.7 s / 5.6 s | 5.8 s | 503 |
| After fix, run 2 | 100 / 100 | 0 | 0.9 s / 3.9 s | 4.0 s | 503 |
| After fix, run 3 | 100 / 100 | 0 | 2.5 s / 2.7 s | 8.3 s | 503 |

**Before the fix** the shared `@tradex/amqp-client` made one reconnect attempt
and gave up when it failed, so a gateway kept every Socket.IO client connected
but never streamed again, while its health check stayed green. A successful
reconnect also resubscribed without the original options, turning the
non-durable auto-delete queues into durable ones that kept filling after the
gateway was gone.

**After the fix** reconnection backs off exponentially with jitter
(1 s doubling up to 10 s), resubscribes with the original options, and exits the
process after 30 failed attempts so the container restarts. Recovery is bounded
by the backoff cap: each of the gateway's three consumers (prices, sentiment,
alerts) retries on its own schedule, which is why full readiness can trail the
price stream by a few seconds.

Environment: Intel i7-11800H (16 threads), 7 GB RAM, Node 24, RabbitMQ
3.12 in Docker, gateways run as host processes. The before-fix run used an
earlier revision of this script that did not yet report time-to-ready; its
outcome (0 clients recovered) does not depend on that.

## Historical snapshot cache

On every `subscribe` the gateway sends each client 500 historical candles per
symbol. It used to fetch them from Binance REST once per symbol per subscribe:
N clients × 5 symbols = 5N requests, so a 1,000-client burst meant ~5,000
requests against Binance's per-IP rate limit.

`BinanceHistoricalService` now shares snapshots across subscribers:

- **In-flight coalescing**: concurrent requests for one `symbol:interval:limit`
  share a single Binance call.
- **TTL cache** (30 s, `HISTORICAL_CACHE_TTL_MS`), capped at one candle of the
  interval so a snapshot never misses a closed candle (`1s` → 1 s TTL). The
  still-open last candle may be up to one TTL old; the realtime stream updates it.
- Failures and empty responses are not cached; at most 200 snapshots
  (`HISTORICAL_CACHE_MAX_ENTRIES`), oldest evicted, since symbols come from clients.
- `GET /health` → `historical`: `restCalls`, `cacheHits`, `coalesced`, `failures`.

### Results

2 gateways on one host, 5 symbols per client, ramp 10/s (50 clients) and
50/s (1,000 clients). Binance REST calls are counted from the gateway logs (one
line per call) and, after the fix, `/health`. Raw output:
`results/historical-cache-*.json`.

| Run | Clients | Snapshots sent | Binance REST calls | Subscribe → snapshot p50 / p99 |
|---|---|---|---|---|
| Before | 50 | 250 | **250** (1 per symbol per subscribe) | 131 ms / 415 ms |
| After | 50 | 250 | **10** (5 per gateway) | 4 ms / 334 ms |
| After | 1,000 | 5,000 | **10** (5 per gateway), 0 errors | 6 ms / 110 ms |

The 1,000-client run was not done before the fix on purpose: at one call per
snapshot it would have sent ~5,000 requests to Binance. The p99 after the fix is
the first subscriber per symbol, who still waits for the one real REST call;
everyone else is served from memory.

## Delivery check: duplicate price consumer

`delivery-check.mjs` publishes `--count` synthetic prices to `tradex.prices`
and counts how many reach each subscribed client, plus how many consumers sit on
each gateway price queue. Every client should get every message, and each
queue should have exactly one consumer.

```bash
node delivery-check.mjs --targets http://localhost:3002,http://localhost:3003 --count 400
```

**Bug found with it.** `PriceGatewayModule` re-declared `PriceConsumerService`,
which `RabbitMQModule` already provides, so Nest built two instances. Both
subscribed to the gateway's price queue, RabbitMQ round-robined messages between
the two consumers, and the instance with no handlers discarded its half.

| Run | Published | Received by the client | Consumers on `ws-gateway.ws-gateway-1` |
|---|---|---|---|
| Before fix | 400 | **200 (50%)** | 2 |
| After fix | 400 | **400 (100%)**, also after a broker restart | 1 |

The fix drops the duplicate provider. `AmqpConsumer.subscribe()` now also throws
on a second subscribe to the same queue, so a repeat of this mistake fails at
startup instead of silently losing data. A module test asserts a single
`PriceConsumerService` instance. Raw output: `results/delivery-*.json`.

Throughput numbers recorded before this fix count only the half of the stream
that reached clients.

