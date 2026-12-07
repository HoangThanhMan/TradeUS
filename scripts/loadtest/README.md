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
| `rabbitmq.backlog*` | `messages_ready + messages_unacknowledged` summed over all queues. Flat near 0 means consumers keep up; growing means they do not |

Only `price` events inside the measurement window count. Ramp-up and warm-up are
excluded, and so are the `historical` snapshots sent on subscribe.

## Caveats

- **Binance REST load.** Each subscribe makes the gateway fetch historical
  candles from Binance REST, one request per symbol with no cache
  (`fetchAndSendHistoricalData` in `price.gateway.ts`). 1,000 clients × 5 symbols
  is 5,000 requests during ramp-up, which can hit Binance's per-IP rate limit.
  Check `historicalSnapshotsReceived` against `historicalSnapshotsExpected`, and
  the gateway logs for 429/418 responses. A lower `--ramp` spreads the load out.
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

Each subscribe still makes the gateway fetch historical candles from Binance
REST (see Caveats above), so keep `--clients` modest.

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
