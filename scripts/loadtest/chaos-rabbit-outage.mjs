#!/usr/bin/env node
/**
 * Chaos test: RabbitMQ outage while clients are streaming.
 *
 * 1. Publishes synthetic prices to `tradex.prices` at a fixed rate (no
 *    Binance dependency) and connects N Socket.IO clients to the gateways.
 * 2. Stops the RabbitMQ container for --outage seconds, then starts it again.
 * 3. Measures, per client, how long after the broker accepts connections
 *    again the first price arrives; plus gateway readiness during and after
 *    the outage and the queue properties RabbitMQ ends up with.
 *
 * Pass criteria: every client receives prices again, no Socket.IO client is
 * dropped, /health/ready reports 503 during the outage and 200 after, and the
 * gateway queues are still non-durable + auto-delete.
 *
 * Usage: see README.md in this directory.
 */

import { io } from 'socket.io-client';
import amqp from 'amqplib';
import { execFileSync } from 'node:child_process';
import { parseArgs } from 'node:util';
import { mkdir, writeFile } from 'node:fs/promises';
import { dirname } from 'node:path';

const { values: args } = parseArgs({
  options: {
    targets: {
      type: 'string',
      default: 'http://localhost:3002,http://localhost:3003',
    },
    namespace: { type: 'string', default: '/prices' },
    clients: { type: 'string', default: '100' },
    symbol: { type: 'string', default: 'BTCUSDT' },
    interval: { type: 'string', default: '1m' },
    'amqp-url': {
      type: 'string',
      default: 'amqp://guest:guest@localhost:5672',
    },
    exchange: { type: 'string', default: 'tradex.prices' },
    rate: { type: 'string', default: '10' }, // synthetic messages per second
    container: { type: 'string', default: 'tradex-rabbitmq' },
    outage: { type: 'string', default: '30' }, // seconds the broker is down
    observe: { type: 'string', default: '60' }, // seconds to wait for recovery
    'rabbit-api': { type: 'string', default: 'http://localhost:15672' },
    'rabbit-auth': { type: 'string', default: 'guest:guest' },
    out: { type: 'string' },
    help: { type: 'boolean', short: 'h', default: false },
  },
});

if (args.help) {
  console.log(`Usage: node chaos-rabbit-outage.mjs [options]

  --targets <urls>     Gateway base URLs, clients spread round-robin
                       (default: http://localhost:3002,http://localhost:3003)
  --clients <n>        Socket.IO clients (default: 100)
  --symbol <s>         Symbol to subscribe and publish (default: BTCUSDT)
  --interval <i>       Kline interval (default: 1m)
  --amqp-url <url>     Broker the synthetic publisher uses
                       (default: amqp://guest:guest@localhost:5672)
  --rate <n>           Synthetic price messages per second (default: 10)
  --container <name>   RabbitMQ container to stop/start (default: tradex-rabbitmq)
  --outage <s>         Seconds the broker stays down (default: 30)
  --observe <s>        Seconds to wait for every client to recover (default: 60)
  --rabbit-api <url>   Management API for the queue check (default: http://localhost:15672)
  --rabbit-auth <u:p>  Management API credentials (default: guest:guest)
  --out <file>         JSON result path (default: results/chaos-<timestamp>.json)
`);
  process.exit(0);
}

const cfg = {
  targets: args.targets
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean),
  namespace: args.namespace,
  clients: Number.parseInt(args.clients, 10),
  symbol: args.symbol.toUpperCase(),
  interval: args.interval,
  amqpUrl: args['amqp-url'],
  exchange: args.exchange,
  rate: Number.parseInt(args.rate, 10),
  container: args.container,
  outageSec: Number.parseInt(args.outage, 10),
  observeSec: Number.parseInt(args.observe, 10),
  rabbitApi: args['rabbit-api'].replace(/\/$/, ''),
  rabbitAuth: args['rabbit-auth'],
  out:
    args.out ??
    `results/chaos-${new Date().toISOString().replace(/[:.]/g, '-')}.json`,
};

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const now = () => Date.now();
const log = (msg) =>
  console.log(`[${new Date().toISOString().slice(11, 23)}] ${msg}`);

// ---------------------------------------------------------------------------
// Synthetic publisher: retries on its own so it is never the thing under test
// ---------------------------------------------------------------------------

let pubChannel = null;
let pubConnecting = false;
let seq = 0;

async function openPublisher() {
  if (pubConnecting) return;
  pubConnecting = true;
  try {
    const conn = await amqp.connect(cfg.amqpUrl);
    conn.on('error', () => {});
    conn.on('close', () => {
      pubChannel = null;
    });
    const ch = await conn.createChannel();
    ch.on('error', () => {});
    await ch.assertExchange(cfg.exchange, 'topic', { durable: true });
    pubChannel = ch;
  } catch {
    pubChannel = null;
  } finally {
    pubConnecting = false;
  }
}

function publishTick() {
  if (!pubChannel) {
    void openPublisher();
    return;
  }
  const price = 50000 + Math.random() * 100;
  const msg = {
    symbol: cfg.symbol,
    interval: cfg.interval,
    open: price,
    high: price,
    low: price,
    close: price,
    volume: 1,
    timestamp: now(),
    synthetic: true,
    seq: ++seq,
  };
  try {
    pubChannel.publish(
      cfg.exchange,
      `price.${cfg.symbol.toLowerCase()}`,
      Buffer.from(JSON.stringify(msg)),
    );
  } catch {
    pubChannel = null;
  }
}

/** Resolves with the time the broker first accepts an AMQP connection again. */
async function waitForBroker(deadlineMs) {
  while (now() < deadlineMs) {
    try {
      const conn = await amqp.connect(cfg.amqpUrl);
      const t = now();
      await conn.close().catch(() => {});
      return t;
    } catch {
      await sleep(250);
    }
  }
  return null;
}

// ---------------------------------------------------------------------------
// Clients
// ---------------------------------------------------------------------------

const clients = [];

function startClient(i) {
  const c = {
    target: cfg.targets[i % cfg.targets.length],
    instanceId: null,
    subscribed: false,
    dropped: false,
    lastPriceAt: 0,
    firstPriceAfterRecovery: null,
  };
  const socket = io(`${c.target}${cfg.namespace}`, {
    transports: ['websocket'],
    reconnection: false,
    forceNew: true,
    timeout: 10000,
  });
  c.socket = socket;
  socket.on('connected', (m) => {
    c.instanceId = m?.instanceId ?? null;
  });
  socket.on('connect', () => {
    socket
      .timeout(10000)
      .emit(
        'subscribe',
        { symbols: [cfg.symbol], interval: cfg.interval },
        (err, res) => {
          c.subscribed = !err && !!res?.success;
        },
      );
  });
  socket.on('price', (m) => {
    if (!m?.data?.synthetic) return; // ignore any real feed that may be running
    const t = now();
    c.lastPriceAt = t;
    if (brokerUpAt && c.firstPriceAfterRecovery === null && t >= brokerUpAt) {
      c.firstPriceAfterRecovery = t;
    }
  });
  socket.on('disconnect', (reason) => {
    if (reason !== 'io client disconnect') c.dropped = true;
  });
  clients.push(c);
}

// ---------------------------------------------------------------------------
// Probes
// ---------------------------------------------------------------------------

async function readiness() {
  const out = {};
  for (const t of cfg.targets) {
    try {
      const res = await fetch(`${t}/health/ready`, {
        signal: AbortSignal.timeout(3000),
      });
      const body = await res.json().catch(() => null);
      out[t] = {
        status: res.status,
        rabbitmq: body?.rabbitmq ?? body?.message?.rabbitmq ?? null,
      };
    } catch (err) {
      out[t] = { status: null, error: err.message };
    }
  }
  return out;
}

async function gatewayQueues() {
  try {
    const res = await fetch(`${cfg.rabbitApi}/api/queues`, {
      headers: {
        Authorization: `Basic ${Buffer.from(cfg.rabbitAuth).toString('base64')}`,
      },
      signal: AbortSignal.timeout(3000),
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const queues = await res.json();
    return queues
      .filter((q) => q.name.startsWith('ws-gateway'))
      .map((q) => ({
        name: q.name,
        durable: q.durable,
        autoDelete: q.auto_delete,
        consumers: q.consumers,
        messages: q.messages ?? 0,
      }));
  } catch (err) {
    return { error: err.message };
  }
}

function docker(...cmd) {
  execFileSync('docker', cmd, { stdio: 'ignore' });
}

function percentile(sorted, p) {
  if (sorted.length === 0) return null;
  return sorted[
    Math.min(
      sorted.length - 1,
      Math.max(0, Math.ceil((p / 100) * sorted.length) - 1),
    )
  ];
}

// ---------------------------------------------------------------------------
// Main
// ---------------------------------------------------------------------------

let brokerUpAt = null;

async function main() {
  log(
    `Chaos: ${cfg.clients} clients -> ${cfg.targets.join(', ')} | ${cfg.symbol}:${cfg.interval} | ` +
      `${cfg.rate} msg/s synthetic | stop '${cfg.container}' for ${cfg.outageSec}s`,
  );

  await openPublisher();
  if (!pubChannel) throw new Error(`cannot reach broker at ${cfg.amqpUrl}`);
  const pubTimer = setInterval(publishTick, 1000 / cfg.rate);

  for (let i = 0; i < cfg.clients; i++) {
    startClient(i);
    await sleep(50);
  }

  // Baseline: every client must be streaming before we break anything.
  const baselineDeadline = now() + 20000;
  while (
    now() < baselineDeadline &&
    clients.some((c) => now() - c.lastPriceAt > 2000)
  ) {
    await sleep(250);
  }
  const streamingBefore = clients.filter(
    (c) => now() - c.lastPriceAt <= 2000,
  ).length;
  const readyBefore = await readiness();
  log(`Baseline: ${streamingBefore}/${cfg.clients} clients streaming`);
  if (streamingBefore < cfg.clients)
    log('warning: not every client is streaming before the outage');

  // Outage
  log(`Stopping ${cfg.container}...`);
  const stopAt = now();
  docker('stop', cfg.container);
  log(`Broker down (stop took ${now() - stopAt} ms)`);
  await sleep(Math.min(5000, (cfg.outageSec * 1000) / 2));
  const readyDuring = await readiness();
  await sleep(Math.max(0, stopAt + cfg.outageSec * 1000 - now()));

  log(`Starting ${cfg.container}...`);
  docker('start', cfg.container);
  brokerUpAt = await waitForBroker(now() + 120000);
  if (!brokerUpAt) throw new Error('broker did not come back within 120 s');
  log(`Broker accepting connections ${brokerUpAt - stopAt} ms after stop`);

  // Recovery window
  const observeUntil = brokerUpAt + cfg.observeSec * 1000;
  while (
    now() < observeUntil &&
    clients.some((c) => c.firstPriceAfterRecovery === null && !c.dropped)
  ) {
    await sleep(250);
  }
  // Each consumer (prices, sentiment, alerts) backs off independently, so
  // prices can flow again before the gateway is fully ready. Poll until every
  // gateway reports ready and record how long that took.
  let readyAfter = await readiness();
  const readyDeadline = observeUntil + 15000;
  while (
    now() < readyDeadline &&
    Object.values(readyAfter).some((r) => r.status !== 200)
  ) {
    await sleep(500);
    readyAfter = await readiness();
  }
  const allReadyAt = Object.values(readyAfter).every((r) => r.status === 200)
    ? now()
    : null;
  // The management API refreshes queue stats every ~5 s, and right after a
  // broker restart `consumers` is missing or 0 for a while. Poll until it
  // reports a consumer on every gateway queue, or give up after 15 s.
  let queues = await gatewayQueues();
  const statsDeadline = now() + 15000;
  while (
    now() < statsDeadline &&
    (!Array.isArray(queues) || queues.some((q) => !(q.consumers >= 1)))
  ) {
    await sleep(1000);
    queues = await gatewayQueues();
  }

  clearInterval(pubTimer);
  for (const c of clients) c.socket.close();

  const recoveryMs = clients
    .filter((c) => c.firstPriceAfterRecovery !== null)
    .map((c) => c.firstPriceAfterRecovery - brokerUpAt)
    .sort((a, b) => a - b);
  const recovered = recoveryMs.length;
  const dropped = clients.filter((c) => c.dropped).length;
  const byTarget = Object.fromEntries(
    cfg.targets.map((t) => {
      const mine = clients.filter((c) => c.target === t);
      return [
        t,
        {
          clients: mine.length,
          recovered: mine.filter((c) => c.firstPriceAfterRecovery !== null)
            .length,
        },
      ];
    }),
  );

  const result = {
    config: {
      ...cfg,
      amqpUrl: cfg.amqpUrl.replace(/:[^:@/]+@/, ':***@'),
      rabbitAuth: '<redacted>',
    },
    startedAt: new Date(stopAt).toISOString(),
    clients: {
      total: cfg.clients,
      streamingBeforeOutage: streamingBefore,
      recovered,
      recoveredPct: Math.round((recovered / cfg.clients) * 1000) / 10,
      socketsDropped: dropped,
      byTarget,
    },
    recoveryAfterBrokerUpMs: {
      measures:
        'broker accepts AMQP connections -> first synthetic price at the client',
      p50: percentile(recoveryMs, 50),
      p95: percentile(recoveryMs, 95),
      max: recoveryMs.at(-1) ?? null,
    },
    brokerDowntimeMs: brokerUpAt - stopAt,
    // Upper bound: readiness is polled every 500 ms.
    allGatewaysReadyAfterBrokerUpMs: allReadyAt
      ? allReadyAt - brokerUpAt
      : null,
    readiness: { before: readyBefore, during: readyDuring, after: readyAfter },
    queuesAfter: queues,
  };

  const pass =
    recovered === cfg.clients &&
    dropped === 0 &&
    Object.values(readyDuring).every((r) => r.status === 503) &&
    Object.values(readyAfter).every((r) => r.status === 200) &&
    Array.isArray(queues) &&
    queues.length > 0 &&
    queues.every(
      (q) => q.durable === false && q.autoDelete === true && q.consumers >= 1,
    );
  result.pass = pass;

  console.log('\n================ RESULT ================');
  console.log(
    `Recovered     ${recovered}/${cfg.clients} clients (${result.clients.recoveredPct}%)  dropped sockets=${dropped}`,
  );
  console.log(
    `Recovery      p50=${result.recoveryAfterBrokerUpMs.p50} ms  p95=${result.recoveryAfterBrokerUpMs.p95} ms  ` +
      `max=${result.recoveryAfterBrokerUpMs.max} ms (after broker up)`,
  );
  console.log(
    `Downtime      broker unreachable for ${result.brokerDowntimeMs} ms`,
  );
  console.log(
    `Fully ready   all gateways ready ${result.allGatewaysReadyAfterBrokerUpMs ?? 'never'} ms after broker up`,
  );
  for (const t of cfg.targets) {
    console.log(
      `Ready         ${t}  before=${readyBefore[t].status} during=${readyDuring[t].status} after=${readyAfter[t].status}`,
    );
  }
  if (Array.isArray(queues)) {
    for (const q of queues) {
      console.log(
        `Queue         ${q.name} durable=${q.durable} autoDelete=${q.autoDelete} consumers=${q.consumers} messages=${q.messages}`,
      );
    }
  } else {
    console.log(`Queue         check failed: ${queues.error}`);
  }
  console.log(`Verdict       ${pass ? 'PASS' : 'FAIL'}`);

  await mkdir(dirname(cfg.out), { recursive: true });
  await writeFile(cfg.out, JSON.stringify(result, null, 2));
  console.log(`\nFull result written to ${cfg.out}`);
  setTimeout(() => process.exit(pass ? 0 : 1), 500).unref();
}

main().catch((err) => {
  console.error(err);
  // Never leave the broker stopped behind us.
  try {
    docker('start', cfg.container);
  } catch {}
  process.exit(2);
});
