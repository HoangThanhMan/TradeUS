#!/usr/bin/env node
/**
 * Delivery check: does every price published to RabbitMQ reach the clients?
 *
 * Publishes --count synthetic prices to `tradex.prices` and counts how many
 * each connected Socket.IO client receives. Also lists the consumers on each
 * gateway price queue through the management API. Expected: every client gets
 * every message, and each gateway queue has exactly one consumer.
 *
 * Exits 0 when every client received every message, 1 otherwise.
 *
 *   node delivery-check.mjs --targets http://localhost:3002,http://localhost:3003 --count 400
 */

import { io } from 'socket.io-client';
import amqp from 'amqplib';
import { parseArgs } from 'node:util';
import { mkdir, writeFile } from 'node:fs/promises';
import { dirname } from 'node:path';

const { values: args } = parseArgs({
  options: {
    targets: {
      type: 'string',
      default: 'http://localhost:3002,http://localhost:3003',
    },
    clients: { type: 'string', default: '1' }, // per target
    count: { type: 'string', default: '400' },
    'gap-ms': { type: 'string', default: '5' },
    symbol: { type: 'string', default: 'BTCUSDT' },
    interval: { type: 'string', default: '1m' },
    'amqp-url': {
      type: 'string',
      default: 'amqp://guest:guest@localhost:5672',
    },
    exchange: { type: 'string', default: 'tradex.prices' },
    'rabbit-api': { type: 'string', default: 'http://localhost:15672' },
    'rabbit-auth': { type: 'string', default: 'guest:guest' },
    out: { type: 'string' },
  },
});

const cfg = {
  targets: args.targets
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean),
  clientsPerTarget: Number.parseInt(args.clients, 10),
  count: Number.parseInt(args.count, 10),
  gapMs: Number.parseInt(args['gap-ms'], 10),
  symbol: args.symbol.toUpperCase(),
  interval: args.interval,
  amqpUrl: args['amqp-url'],
  exchange: args.exchange,
  rabbitApi: args['rabbit-api'].replace(/\/$/, ''),
  rabbitAuth: args['rabbit-auth'],
  out:
    args.out ??
    `results/delivery-${new Date().toISOString().replace(/[:.]/g, '-')}.json`,
};

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function priceQueueConsumers() {
  try {
    const res = await fetch(`${cfg.rabbitApi}/api/consumers`, {
      headers: {
        Authorization: `Basic ${Buffer.from(cfg.rabbitAuth).toString('base64')}`,
      },
      signal: AbortSignal.timeout(3000),
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const out = {};
    for (const c of await res.json()) {
      const q = c.queue?.name ?? '';
      // Price queues are ws-gateway.<instance>; sentiment/alert queues have a
      // second segment (ws-gateway.sentiment.*, ws-gateway.alert.*).
      if (/^ws-gateway\.ws-gateway-/.test(q)) out[q] = (out[q] ?? 0) + 1;
    }
    return out;
  } catch (err) {
    return { error: err.message };
  }
}

async function main() {
  const clients = [];
  for (const target of cfg.targets) {
    for (let i = 0; i < cfg.clientsPerTarget; i++) {
      const c = { target, received: 0, instanceId: null };
      c.socket = io(`${target}/prices`, {
        transports: ['websocket'],
        reconnection: false,
        forceNew: true,
      });
      c.socket.on('connected', (m) => (c.instanceId = m?.instanceId ?? null));
      c.socket.on('price', (m) => {
        if (m?.data?.synthetic) c.received++;
      });
      await new Promise((resolve, reject) => {
        c.socket.once('connect', resolve);
        c.socket.once('connect_error', reject);
      });
      const ack = await c.socket
        .timeout(10000)
        .emitWithAck('subscribe', {
          symbols: [cfg.symbol],
          interval: cfg.interval,
        });
      if (!ack?.success) throw new Error(`subscribe failed on ${target}`);
      clients.push(c);
    }
  }

  const conn = await amqp.connect(cfg.amqpUrl);
  const ch = await conn.createChannel();
  await ch.assertExchange(cfg.exchange, 'topic', { durable: true });
  const routingKey = `price.${cfg.symbol.toLowerCase()}`;
  for (let seq = 0; seq < cfg.count; seq++) {
    const msg = {
      symbol: cfg.symbol,
      interval: cfg.interval,
      close: 1,
      timestamp: Date.now(),
      synthetic: true,
      seq,
    };
    ch.publish(cfg.exchange, routingKey, Buffer.from(JSON.stringify(msg)));
    await sleep(cfg.gapMs);
  }
  await sleep(2000); // let the tail drain
  await conn.close();

  const consumers = await priceQueueConsumers();
  for (const c of clients) c.socket.close();

  const perClient = clients.map((c) => ({
    target: c.target,
    instanceId: c.instanceId,
    received: c.received,
    pct: Math.round((c.received / cfg.count) * 1000) / 10,
  }));
  const pass = perClient.every((c) => c.received === cfg.count);
  const result = {
    config: {
      ...cfg,
      amqpUrl: cfg.amqpUrl.replace(/:[^:@/]+@/, ':***@'),
      rabbitAuth: '<redacted>',
    },
    published: cfg.count,
    perClient,
    priceQueueConsumers: consumers,
    pass,
  };

  for (const c of perClient) {
    console.log(
      `${c.instanceId ?? c.target}: received ${c.received}/${cfg.count} (${c.pct}%)`,
    );
  }
  console.log(`Price queue consumers: ${JSON.stringify(consumers)}`);
  console.log(`Verdict: ${pass ? 'PASS' : 'FAIL'}`);

  await mkdir(dirname(cfg.out), { recursive: true });
  await writeFile(cfg.out, JSON.stringify(result, null, 2));
  console.log(`Result written to ${cfg.out}`);
  setTimeout(() => process.exit(pass ? 0 : 1), 300).unref();
}

main().catch((err) => {
  console.error(err);
  process.exit(2);
});
