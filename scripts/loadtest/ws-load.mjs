#!/usr/bin/env node
/**
 * WebSocket load test for ws-gateway.
 *
 * Opens N concurrent Socket.IO clients against the `/prices` namespace,
 * subscribes each one to the same symbols/interval the frontend uses, and
 * measures — over a fixed window after ramp-up and warm-up:
 *
 *   - connection outcome: connected / failed / subscribe failed / dropped
 *   - gateway distribution (from the `connected` event's instanceId)
 *   - throughput: total, per client, and per symbol per client
 *   - latency: gateway emit -> client receive, from the `timestamp` the
 *     gateway sets in the `price` payload (price.gateway.ts). This is NOT
 *     end-to-end from Binance, and it is only valid when client and gateway
 *     share a clock (same host).
 *   - optional RabbitMQ queue backlog, sampled from the management API
 *
 * Usage: see README.md in this directory.
 */

import { io } from 'socket.io-client';
import { parseArgs } from 'node:util';
import { mkdir, writeFile } from 'node:fs/promises';
import { dirname } from 'node:path';

// ---------------------------------------------------------------------------
// Config
// ---------------------------------------------------------------------------

const { values: args } = parseArgs({
  options: {
    targets: { type: 'string', default: 'http://localhost:3002,http://localhost:3003' },
    namespace: { type: 'string', default: '/prices' },
    clients: { type: 'string', default: '100' },
    symbols: { type: 'string', default: 'BTCUSDT,ETHUSDT,BNBUSDT,SOLUSDT,XRPUSDT' },
    interval: { type: 'string', default: '1m' },
    ramp: { type: 'string', default: '50' }, // new connections per second
    warmup: { type: 'string', default: '10' }, // seconds, after ramp, not measured
    duration: { type: 'string', default: '60' }, // seconds, measured
    'connect-timeout': { type: 'string', default: '10' }, // seconds
    'rabbit-api': { type: 'string' }, // e.g. http://localhost:15672
    'rabbit-auth': { type: 'string', default: 'guest:guest' },
    out: { type: 'string' },
    help: { type: 'boolean', short: 'h', default: false },
  },
});

if (args.help) {
  console.log(`Usage: node ws-load.mjs [options]

  --targets <urls>         Comma-separated base URLs; clients are spread round-robin
                           (default: http://localhost:3002,http://localhost:3003)
                           Through nginx: --targets http://localhost
  --namespace <ns>         Socket.IO namespace (default: /prices)
  --clients <n>            Concurrent clients (default: 100)
  --symbols <list>         Symbols each client subscribes to
                           (default: BTCUSDT,ETHUSDT,BNBUSDT,SOLUSDT,XRPUSDT)
  --interval <i>           Kline interval to subscribe to (default: 1m)
  --ramp <n>               New connections per second (default: 50; use <= 8 via nginx)
  --warmup <s>             Seconds to wait after ramp before measuring (default: 10)
  --duration <s>           Measurement window in seconds (default: 60)
  --connect-timeout <s>    Per-client connect + subscribe timeout (default: 10)
  --rabbit-api <url>       RabbitMQ management API, enables backlog sampling
  --rabbit-auth <u:p>      Management API credentials (default: guest:guest)
  --out <file>             JSON result path (default: results/<timestamp>.json)
`);
  process.exit(0);
}

const cfg = {
  targets: args.targets.split(',').map((s) => s.trim()).filter(Boolean),
  namespace: args.namespace,
  clients: toPositiveInt(args.clients, 'clients'),
  symbols: args.symbols.split(',').map((s) => s.trim().toUpperCase()).filter(Boolean),
  interval: args.interval,
  ramp: toPositiveInt(args.ramp, 'ramp'),
  warmupSec: toNonNegativeInt(args.warmup, 'warmup'),
  durationSec: toPositiveInt(args.duration, 'duration'),
  connectTimeoutMs: toPositiveInt(args['connect-timeout'], 'connect-timeout') * 1000,
  rabbitApi: args['rabbit-api']?.replace(/\/$/, ''),
  rabbitAuth: args['rabbit-auth'],
  out: args.out ?? `results/${new Date().toISOString().replace(/[:.]/g, '-')}.json`,
};

function toPositiveInt(v, name) {
  const n = Number.parseInt(v, 10);
  if (!Number.isFinite(n) || n <= 0) fail(`--${name} must be a positive integer, got "${v}"`);
  return n;
}
function toNonNegativeInt(v, name) {
  const n = Number.parseInt(v, 10);
  if (!Number.isFinite(n) || n < 0) fail(`--${name} must be a non-negative integer, got "${v}"`);
  return n;
}
function fail(msg) {
  console.error(`error: ${msg}`);
  process.exit(2);
}

const nonLocal = cfg.targets.filter((t) => !/\/\/(localhost|127\.0\.0\.1|\[::1\])(:|\/|$)/.test(t));
if (nonLocal.length > 0) {
  console.warn(
    `warning: non-local target(s) ${nonLocal.join(', ')}. Latency compares the gateway's ` +
      `clock with this machine's; any clock skew goes straight into the numbers.`,
  );
}

// ---------------------------------------------------------------------------
// State
// ---------------------------------------------------------------------------

/** Phases: ramp -> warmup -> measure -> done */
let phase = 'ramp';
let measureStartedAt = 0;
let measureEndedAt = 0;

const clients = []; // { id, target, socket, state, instanceId, priceInWindow }
const errors = new Map(); // message -> count
const latencies = []; // ms, measured window only
const perSymbolCount = Object.fromEntries(cfg.symbols.map((s) => [s, 0]));
let otherPriceCount = 0; // price events for symbols/intervals we did not ask for
let historicalReceived = 0;
const historicalLatencies = []; // ms, subscribe sent -> each historical snapshot received
let droppedDuringMeasure = 0;
const rabbitSamples = []; // { t, totalBacklog, queues: { name: backlog } }

function recordError(kind, err) {
  const key = `${kind}: ${err?.message ?? String(err)}`;
  errors.set(key, (errors.get(key) ?? 0) + 1);
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// ---------------------------------------------------------------------------
// Client
// ---------------------------------------------------------------------------

function startClient(index) {
  const target = cfg.targets[index % cfg.targets.length];
  const c = {
    id: index,
    target,
    socket: null,
    state: 'connecting', // connecting | subscribed | failed | dropped
    instanceId: null,
    priceInWindow: 0,
  };
  clients.push(c);

  const socket = io(`${target}${cfg.namespace}`, {
    transports: ['websocket'],
    reconnection: false, // a drop must show up as a drop, not be hidden by a reconnect
    forceNew: true, // one TCP connection per client, like separate browsers
    timeout: cfg.connectTimeoutMs,
  });
  c.socket = socket;

  const giveUp = setTimeout(() => {
    if (c.state === 'connecting') {
      c.state = 'failed';
      recordError('timeout', new Error(`no subscribe ack within ${cfg.connectTimeoutMs} ms`));
      socket.close();
    }
  }, cfg.connectTimeoutMs);

  socket.on('connect_error', (err) => {
    if (c.state !== 'connecting') return;
    c.state = 'failed';
    clearTimeout(giveUp);
    recordError('connect_error', err);
  });

  socket.on('connected', (msg) => {
    c.instanceId = msg?.instanceId ?? null;
  });

  socket.on('connect', () => {
    c.subscribeSentAt = Date.now();
    socket
      .timeout(cfg.connectTimeoutMs)
      .emit('subscribe', { symbols: cfg.symbols, interval: cfg.interval }, (err, res) => {
        if (c.state !== 'connecting') return;
        clearTimeout(giveUp);
        if (err) {
          c.state = 'failed';
          recordError('subscribe', err);
        } else if (!res?.success) {
          c.state = 'failed';
          recordError('subscribe', new Error(res?.error ?? 'success=false'));
        } else {
          c.state = 'subscribed';
        }
      });
  });

  socket.on('historical', () => {
    historicalReceived += 1;
    if (c.subscribeSentAt) historicalLatencies.push(Date.now() - c.subscribeSentAt);
  });

  socket.on('price', (msg) => {
    if (phase !== 'measure') return;
    const now = Date.now();
    const symbol = msg?.symbol;
    if (msg?.interval === cfg.interval && symbol in perSymbolCount) {
      perSymbolCount[symbol] += 1;
    } else {
      otherPriceCount += 1;
    }
    c.priceInWindow += 1;
    if (typeof msg?.timestamp === 'number') latencies.push(now - msg.timestamp);
  });

  socket.on('disconnect', (reason) => {
    if (c.state === 'subscribed' && reason !== 'io client disconnect') {
      c.state = 'dropped';
      recordError('disconnect', new Error(reason));
      if (phase === 'measure') droppedDuringMeasure += 1;
    }
  });
}

// ---------------------------------------------------------------------------
// RabbitMQ backlog sampling (optional)
// ---------------------------------------------------------------------------

async function sampleRabbit() {
  if (!cfg.rabbitApi) return;
  try {
    const res = await fetch(`${cfg.rabbitApi}/api/queues`, {
      headers: { Authorization: `Basic ${Buffer.from(cfg.rabbitAuth).toString('base64')}` },
      signal: AbortSignal.timeout(3000),
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const queues = await res.json();
    const sample = { t: Date.now(), totalBacklog: 0, queues: {} };
    for (const q of queues) {
      // ready = waiting for a consumer; unacknowledged = delivered, not yet acked
      const backlog = (q.messages_ready ?? 0) + (q.messages_unacknowledged ?? 0);
      sample.queues[q.name] = backlog;
      sample.totalBacklog += backlog;
    }
    rabbitSamples.push(sample);
  } catch (err) {
    recordError('rabbit-api', err);
  }
}

// ---------------------------------------------------------------------------
// Stats helpers
// ---------------------------------------------------------------------------

function percentile(sorted, p) {
  if (sorted.length === 0) return null;
  const rank = Math.ceil((p / 100) * sorted.length) - 1;
  return sorted[Math.min(Math.max(rank, 0), sorted.length - 1)];
}

const round = (n, d = 2) => (n == null ? null : Math.round(n * 10 ** d) / 10 ** d);

function countBy(items, key) {
  const out = {};
  for (const it of items) {
    const k = key(it) ?? 'unknown';
    out[k] = (out[k] ?? 0) + 1;
  }
  return out;
}

// ---------------------------------------------------------------------------
// Main
// ---------------------------------------------------------------------------

async function main() {
  console.log(
    `Load test: ${cfg.clients} clients -> ${cfg.targets.join(', ')}${cfg.namespace} | ` +
      `symbols=${cfg.symbols.join(',')} interval=${cfg.interval} | ` +
      `ramp=${cfg.ramp}/s warmup=${cfg.warmupSec}s duration=${cfg.durationSec}s`,
  );

  // Phase 1: ramp
  const rampStart = Date.now();
  const gapMs = 1000 / cfg.ramp;
  for (let i = 0; i < cfg.clients; i++) {
    startClient(i);
    if (i < cfg.clients - 1) await sleep(gapMs);
  }
  // Let the last batch finish connecting/subscribing (or time out).
  const settleUntil = Date.now() + cfg.connectTimeoutMs;
  while (clients.some((c) => c.state === 'connecting') && Date.now() < settleUntil) {
    await sleep(200);
  }
  const rampSec = (Date.now() - rampStart) / 1000;
  const subscribedAfterRamp = clients.filter((c) => c.state === 'subscribed').length;
  console.log(
    `Ramp done in ${round(rampSec, 1)}s: ${subscribedAfterRamp}/${cfg.clients} subscribed, ` +
      `${clients.filter((c) => c.state === 'failed').length} failed`,
  );

  // Phase 2: warm-up (historical snapshots arrive here, not measured)
  phase = 'warmup';
  if (cfg.warmupSec > 0) {
    console.log(`Warm-up ${cfg.warmupSec}s...`);
    await sleep(cfg.warmupSec * 1000);
  }

  // Phase 3: measure
  const aliveAtStart = clients.filter((c) => c.state === 'subscribed').length;
  phase = 'measure';
  measureStartedAt = Date.now();
  console.log(`Measuring for ${cfg.durationSec}s with ${aliveAtStart} live clients...`);

  await sampleRabbit();
  const rabbitTimer = cfg.rabbitApi ? setInterval(sampleRabbit, 2000) : null;
  let lastCount = 0;
  const progressTimer = setInterval(() => {
    const elapsed = (Date.now() - measureStartedAt) / 1000;
    const delta = latencies.length - lastCount;
    lastCount = latencies.length;
    console.log(
      `  t=${round(elapsed, 0)}s  msgs=${latencies.length}  (~${round(delta / 5, 0)}/s last 5s)  ` +
        `dropped=${droppedDuringMeasure}`,
    );
  }, 5000);

  await new Promise((resolve) => {
    const stop = () => resolve();
    setTimeout(stop, cfg.durationSec * 1000);
    process.once('SIGINT', () => {
      console.log('\nSIGINT: stopping early and reporting what was measured.');
      stop();
    });
  });

  phase = 'done';
  measureEndedAt = Date.now();
  clearInterval(progressTimer);
  if (rabbitTimer) clearInterval(rabbitTimer);
  await sampleRabbit();

  for (const c of clients) c.socket?.close();

  // -------------------------------------------------------------------------
  // Report
  // -------------------------------------------------------------------------

  const windowSec = (measureEndedAt - measureStartedAt) / 1000;
  const totalPrice = latencies.length;
  const sorted = Float64Array.from(latencies).sort();
  const measuredClients = clients.filter((c) => c.state === 'subscribed' || c.state === 'dropped');
  const perClient = measuredClients.map((c) => c.priceInWindow).sort((a, b) => a - b);
  const denom = aliveAtStart * windowSec;

  const result = {
    config: { ...cfg, rabbitAuth: cfg.rabbitApi ? '<redacted>' : undefined },
    startedAt: new Date(rampStart).toISOString(),
    rampSeconds: round(rampSec, 1),
    measureWindowSeconds: round(windowSec, 1),
    connections: {
      attempted: cfg.clients,
      subscribed: subscribedAfterRamp,
      failed: clients.filter((c) => c.state === 'failed').length,
      liveAtMeasureStart: aliveAtStart,
      droppedDuringMeasure,
      byTarget: countBy(clients, (c) => c.target),
      byGatewayInstance: countBy(
        clients.filter((c) => c.state !== 'failed'),
        (c) => c.instanceId,
      ),
    },
    messages: {
      priceTotal: totalPrice,
      priceOtherSymbolsOrIntervals: otherPriceCount,
      perSecond: round(totalPrice / windowSec),
      perClientPerSecond: denom ? round(totalPrice / denom, 3) : null,
      perSymbolPerClientPerSecond: Object.fromEntries(
        Object.entries(perSymbolCount).map(([s, n]) => [s, denom ? round(n / denom, 3) : null]),
      ),
      perClientInWindow: {
        min: perClient[0] ?? null,
        median: percentile(perClient, 50),
        max: perClient.at(-1) ?? null,
        clientsWithZero: perClient.filter((n) => n === 0).length,
      },
      historicalSnapshotsReceived: historicalReceived,
      historicalSnapshotsExpected: subscribedAfterRamp * cfg.symbols.length,
      historicalLatencyMs: (() => {
        // subscribe sent -> historical snapshot received, per symbol; spans the
        // gateway's Binance REST fetch (or its cache), so it is end-to-end.
        const h = Float64Array.from(historicalLatencies).sort();
        return {
          samples: h.length,
          p50: round(percentile(h, 50)),
          p95: round(percentile(h, 95)),
          p99: round(percentile(h, 99)),
          max: h.length ? round(h[h.length - 1]) : null,
        };
      })(),
    },
    latencyMs: {
      measures: 'gateway emit -> client receive (not end-to-end from Binance)',
      samples: sorted.length,
      min: sorted.length ? round(sorted[0]) : null,
      p50: round(percentile(sorted, 50)),
      p95: round(percentile(sorted, 95)),
      p99: round(percentile(sorted, 99)),
      max: sorted.length ? round(sorted[sorted.length - 1]) : null,
      mean: sorted.length ? round(sorted.reduce((a, b) => a + b, 0) / sorted.length) : null,
    },
    rabbitmq: cfg.rabbitApi
      ? {
          samples: rabbitSamples.length,
          backlogAtStart: rabbitSamples[0]?.totalBacklog ?? null,
          backlogAtEnd: rabbitSamples.at(-1)?.totalBacklog ?? null,
          backlogMax: rabbitSamples.length
            ? Math.max(...rabbitSamples.map((s) => s.totalBacklog))
            : null,
          perQueueMax: rabbitSamples.reduce((acc, s) => {
            for (const [q, n] of Object.entries(s.queues)) acc[q] = Math.max(acc[q] ?? 0, n);
            return acc;
          }, {}),
        }
      : 'not sampled (pass --rabbit-api)',
    errors: Object.fromEntries(errors),
  };

  printSummary(result);

  await mkdir(dirname(cfg.out), { recursive: true });
  await writeFile(cfg.out, JSON.stringify(result, null, 2));
  console.log(`\nFull result written to ${cfg.out}`);

  // Socket.IO handles can keep the loop alive briefly after close().
  setTimeout(() => process.exit(0), 500).unref();
}

function printSummary(r) {
  const l = r.latencyMs;
  const m = r.messages;
  console.log('\n================ RESULT ================');
  console.log(
    `Connections   attempted=${r.connections.attempted} subscribed=${r.connections.subscribed} ` +
      `failed=${r.connections.failed} dropped=${r.connections.droppedDuringMeasure}`,
  );
  console.log(`Gateways      ${JSON.stringify(r.connections.byGatewayInstance)}`);
  console.log(
    `Throughput    ${m.perSecond} msg/s total | ${m.perClientPerSecond} msg/s per client`,
  );
  console.log(`Per symbol    ${JSON.stringify(m.perSymbolPerClientPerSecond)} msg/s per client`);
  console.log(
    `Per client    min=${m.perClientInWindow.min} median=${m.perClientInWindow.median} ` +
      `max=${m.perClientInWindow.max} zero=${m.perClientInWindow.clientsWithZero}`,
  );
  console.log(
    `Historical    ${m.historicalSnapshotsReceived}/${m.historicalSnapshotsExpected} snapshots  ` +
      `latency p50=${m.historicalLatencyMs.p50} p99=${m.historicalLatencyMs.p99} max=${m.historicalLatencyMs.max} ms`,
  );
  console.log(
    `Latency (ms)  p50=${l.p50} p95=${l.p95} p99=${l.p99} max=${l.max} (n=${l.samples})`,
  );
  if (typeof r.rabbitmq === 'object') {
    console.log(
      `RabbitMQ      backlog start=${r.rabbitmq.backlogAtStart} end=${r.rabbitmq.backlogAtEnd} ` +
        `max=${r.rabbitmq.backlogMax}`,
    );
  }
  const errs = Object.entries(r.errors);
  if (errs.length) {
    console.log('Errors');
    for (const [k, n] of errs) console.log(`  ${n} x ${k}`);
  }
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
