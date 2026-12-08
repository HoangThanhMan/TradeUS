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
- **Tested is not maximum.** A clean run at N clients does not mean N is the
  limit. Use `capacity.mjs` (below), which raises the load step by step until
  the SLO breaks.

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

**Before the fix** the shared `@tradeus/amqp-client` made one reconnect attempt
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


## Capacity test: how many clients per gateway?

`capacity.mjs` finds the most concurrent clients a gateway serves within an SLO.

**How it works:**
- **Messages.** It publishes synthetic prices to `tradex.prices` at a fixed `--rate`. Each message has the same fields `collector-price` sends, plus `seq` and `publishedAt`, so latency is measured end to end: publish → RabbitMQ → gateway → Socket.IO → client.
- **Steps.** It adds clients step by step. Each step waits for every new client to connect and get its `subscribe` ack, waits `--settle` seconds, then measures for `--window` seconds.
- **Clients.** Clients run in `--workers` child processes. They speak the Socket.IO v5 / Engine.IO v4 wire protocol directly over `ws`: namespace connect, acked subscribe, ping/pong. This keeps each client cheap, so the generator is not what breaks first. Each worker reports its own CPU and event-loop delay, so this can be checked in every result.
- **Gateway CPU.** It is read from each container's cgroup `cpu.stat`, including the share of 100 ms periods in which the container hit its CPU limit and was throttled.

**SLO** (a step passes only if all four hold):
- p99 latency ≤ 100 ms;
- ≤ 0.1% of expected messages missing;
- no backlog on the gateway queues;
- no failed connections.

The capacity is the last step that passes.

### Setup

The stack is RabbitMQ plus two gateways and nothing else (`bench/docker-compose.bench.yml`):
- Each gateway is capped at **1 vCPU** (`cpus: "1.0"`).
- It uses the same image, `NODE_ENV` and logging driver as `docker-compose.prod.yml`.
- It uses host networking, so Docker's port proxy is not on the path.
- `collector-price` is not running.

```bash
docker compose -f bench/docker-compose.bench.yml up -d --build

# one gateway
node capacity.mjs --steps 4500,5000,5500,6000,6500,7000 --rate 10

# two gateways, clients split evenly
node capacity.mjs --targets http://127.0.0.1:3002,http://127.0.0.1:3003 \
  --containers tradeus-bench-ws-gateway-1-1,tradeus-bench-ws-gateway-2-1 \
  --steps 9000,10000,11000,12000 --rate 10
```

**Workload.** Every client subscribes to `BTCUSDT` `1m` and receives 10 price updates per second. That is a heavier stream per client than a chart on the live feed gets. The rate was chosen so that the gateway's CPU, not this machine's ~2 GB of free RAM, is what runs out. The figure that carries over to other workloads is deliveries per second per vCPU.

**Machine.** i7-11800H (16 threads), 7 GB RAM, Docker, Node 20 in the gateway image.

### Bug found with it: `stats` broadcast made connect storms O(N²)

**The bug.** On every connect and every disconnect, `PriceGateway` and `SentimentGateway` sent a `stats` event with the client count to every connected client. As a result:
- N clients connecting at once (for example after a deploy or a gateway restart) cost about N²/2 packets.
- The frontend never listens for `stats`, so none of that traffic was used.

**The profile.** The baseline run was profiled with `bench/docker-compose.profile.yml` while ramping to 4,000 clients (`results/profile-baseline-4000.cpuprofile.gz`; summarise it with `node bench/profile/top.mjs`). Inclusive time:
- `broadcastStats`: **35.4%** of the gateway's sampled time;
- `handlePriceEvent`, the actual price delivery: **21.5%**.

**The fix.** `stats` is now coalesced: at most one broadcast per `STATS_BROADCAST_INTERVAL_MS` (1 s), carrying the latest count. A unit test checks that 1,000 connections produce 1 broadcast; the old code produced 1,000.

Ramping one gateway (1 vCPU, 10 msg/s per client):

| Step | Before: ramp time | Before: `stats` packets | After: ramp time | After: `stats` packets |
|---|---|---|---|---|
| 0 → 1,000 | 5.5 s | 493,250 | 2.1 s | 1,440 |
| 1,000 → 2,000 | 15.0 s | 1,492,750 | 2.1 s | 3,458 |
| 2,000 → 4,000 | 81.7 s | 5,987,000 | 4.8 s | 12,294 |
| 4,000 → 8,000 | **758 s, 891 clients timed out** | 21,694,512 | **42.5 s, 0 failed** | 212,593 |

**Memory.** Before the fix, the gateway's memory reached 1,233 MB during the last ramp; after the fix it reached 849 MB. Raw output: `results/capacity-baseline-1gw.json`, `results/capacity-after-1gw.json`.

### Results: 1 vs 2 gateways

Each configuration was run three times. The gateways were restarted before each run, and each step used a 5 s settle.

| Gateways (1 vCPU each) | Max clients within SLO | First failing step | p99 at max | Deliveries/s at max | Gateway CPU at max |
|---|---|---|---|---|---|
| 1 | **5,000** in 3 of 3 runs | 5,500 | 48.6 / 49.1 / 50.8 ms | 50,000 | 0.56–0.59 cores |
| 2 | **10,000** in 3 of 3 runs | 11,000 | 55.3 / 56.1 / 56.3 ms | 100,000 | 0.61–0.64 cores each |

What the runs show:
- **Scaling is linear.** Two replicas serve exactly twice the clients, because each one has its own queue and does not share work with the other.
- **Nothing was lost.** No messages were dropped and no duplicates arrived at any step, including the failing ones: past the limit, messages arrive late rather than going missing.
- **The generator was not the limit.** Each worker stayed at or below 22% CPU, with event-loop delay p99 ≤ 1.3 ms.

Raw output: `results/capacity-{1gw,2gw}-run{1,2,3}.json`.

**Where the limit comes from.** In the profile, the largest self time is `writev`: Socket.IO writes each message to each socket with its own syscall. The rest is engine.io's per-packet work.

**Why it fails below 1.0 cores.** One price message fans out to ~5,500 sockets in a single synchronous loop of roughly 70 ms. When CFS throttling or GC lands in that loop, later messages queue up behind it, and p99 jumps from ~50 ms to over a second.

**Sensitivity to settle time.** With a 60 s settle instead of 5 s, one gateway passed 5,500 clients (p99 48.8 ms, 0.56 cores) and failed at 6,000 (`results/capacity-1gw-settle60.json`, one run). With a 5 s settle, the 500 clients that just joined are still being sent their 500-candle snapshots during the window. The 3-run figures above are therefore the conservative ones: they include clients that are still arriving.

`results/capacity-after-1gw-fine.json` and `results/capacity-after-2gw.json` are the exploratory single runs that came before the repeats. In one of them, two gateways also passed 11,000.

### Caveats

- **Single host.** The generator and the gateways share one machine, so there is no real network latency. The gateways are held to 1 vCPU each; the generator has the rest of the cores.
- **Nginx is bypassed.** Nginx uses `ip_hash`, and every generated client comes from one source IP, so nginx would send all of them to the same gateway. Its `limit_conn 50` would also cap the run.
- **One room.** All clients subscribe to the same symbol and interval. A message to a room is encoded once and written to every socket in it, so this measures fan-out cost.
