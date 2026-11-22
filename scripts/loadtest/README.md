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
