#!/usr/bin/env node
/**
 * Capacity test for ws-gateway: how many concurrent clients can one gateway
 * serve before latency or delivery breaks?
 *
 * - Publishes synthetic prices to `tradex.prices` at a fixed --rate, each
 *   stamped with `seq` and `publishedAt`, so latency is end to end:
 *   publish -> RabbitMQ -> gateway -> Socket.IO -> client.
 * - Ramps clients in steps (--steps). At each step it waits for the new
 *   clients to connect and subscribe, settles, then measures a --window.
 * - A step passes the SLO when p99 latency <= --slo-p99-ms, drops <=
 *   --slo-drop-pct, and no gateway queue builds a backlog. The answer is the
 *   last step that passed.
 * - Clients run in --workers child processes. They speak the Socket.IO v5 /
 *   Engine.IO v4 wire protocol directly over `ws` (connect, namespace, acked
 *   subscribe, ping/pong), which costs far less per client than
 *   socket.io-client and keeps the generator off the critical path. Each
 *   worker reports its own CPU and event-loop delay so that can be checked.
 * - Gateway CPU comes from the container's cgroup (cpu.stat), including how
 *   often it was throttled at its CPU limit.
 *
 *   node capacity.mjs --targets http://127.0.0.1:3002 --rate 10 \
 *     --steps 1000,2000,4000,8000 --containers tradeus-bench-ws-gateway-1-1
 *
 * See scripts/loadtest/bench/docker-compose.bench.yml for the stack.
 */

import { fork, execFile } from 'node:child_process';
import { parseArgs, promisify } from 'node:util';
import { performance, monitorEventLoopDelay } from 'node:perf_hooks';
import { readFile, mkdir, writeFile } from 'node:fs/promises';
import { dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import os from 'node:os';

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const now = () => performance.timeOrigin + performance.now();
const round = (x, d = 1) => (Number.isFinite(x) ? Math.round(x * 10 ** d) / 10 ** d : x);

// ---------------------------------------------------------------------------
// Latency histogram: 0.1 ms buckets up to 1 s, 10 ms buckets up to 60 s.
// Workers send sparse [bucket, count] pairs; the primary merges them.
// ---------------------------------------------------------------------------
const FINE = 10_000;
const COARSE = 5_900;
const HIST_SIZE = FINE + COARSE + 1;

function bucketOf(ms) {
  if (!(ms > 0)) return 0;
  if (ms < 1000) return Math.floor(ms * 10);
  if (ms < 60_000) return FINE + Math.floor((ms - 1000) / 10);
  return FINE + COARSE;
}

function bucketUpperMs(b) {
  if (b < FINE) return (b + 1) / 10;
  if (b < FINE + COARSE) return 1000 + (b - FINE + 1) * 10;
  return Infinity;
}

function percentiles(hist, total, ps) {
  const out = {};
  const targets = ps.map((p) => [p, Math.ceil((p / 100) * total)]);
  let cum = 0;
  let i = 0;
  for (let b = 0; b < hist.length && i < targets.length; b++) {
    cum += hist[b];
    while (i < targets.length && cum >= targets[i][1] && targets[i][1] > 0) {
      out[`p${targets[i][0]}`] = round(bucketUpperMs(b));
      i++;
    }
  }
  let max = 0;
  for (let b = hist.length - 1; b >= 0; b--) {
    if (hist[b] > 0) {
      max = bucketUpperMs(b);
      break;
    }
  }
  out.max = round(max);
  return out;
}

// ---------------------------------------------------------------------------
// Worker: holds a share of the clients.
// ---------------------------------------------------------------------------
async function runWorker() {
  const { default: WebSocket } = await import('ws');
  const cfg = JSON.parse(process.env.CAPACITY_WORKER_CFG);
  const NS = '/prices';
  const SUBSCRIBE = `42${NS},1${JSON.stringify([
    'subscribe',
    { symbols: [cfg.symbol], interval: cfg.interval },
  ])}`;

  const clients = new Set();
  const hist = new Uint32Array(HIST_SIZE);
  const m = {
    from: Infinity,
    to: Infinity,
    received: 0,
    duplicates: 0,
    disconnects: 0,
    statsMsgs: 0,
    historicalMsgs: 0,
    priceMsgs: 0,
  };
  const eld = monitorEventLoopDelay({ resolution: 10 });
  eld.enable();
  let cpuMark = process.cpuUsage();
  let wallMark = performance.now();

  function onPrice(c, s) {
    m.priceMsgs++;
    const si = s.indexOf('"seq":');
    const pi = s.indexOf('"publishedAt":');
    if (si < 0 || pi < 0) return; // not synthetic
    const seq = parseInt(s.slice(si + 6, si + 26), 10);
    const publishedAt = parseFloat(s.slice(pi + 14, pi + 40));
    if (seq <= c.lastSeq) {
      m.duplicates++;
      return;
    }
    c.lastSeq = seq;
    if (seq >= m.from && seq <= m.to) {
      m.received++;
      hist[bucketOf(now() - publishedAt)]++;
    }
  }

  function openClient(target) {
    return new Promise((resolve) => {
      const url = `${target.replace(/^http/, 'ws')}/socket.io/?EIO=4&transport=websocket`;
      const ws = new WebSocket(url, { perMessageDeflate: false });
      const c = { ws, ready: false, lastSeq: -1 };
      let settled = false;
      const settle = (ok, why) => {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        if (!ok) {
          ws.terminate();
        }
        resolve(ok ? null : why);
      };
      const timer = setTimeout(() => settle(false, 'timeout'), cfg.connectTimeoutMs);

      ws.on('message', (data) => {
        // Cheap prefix checks first: historical snapshots are tens of KB.
        const b0 = data[0];
        if (b0 === 0x32 /* '2' ping */ && data.length === 1) {
          ws.send('3');
          return;
        }
        if (b0 === 0x34 /* '4' message */) {
          const head = data.toString('latin1', 0, 24);
          if (head.startsWith('42/prices,["price"')) {
            onPrice(c, data.toString());
          } else if (head.startsWith('42/prices,["stats"')) {
            m.statsMsgs++;
          } else if (head.startsWith('42/prices,["historical"')) {
            m.historicalMsgs++;
          } else if (head.startsWith('40/prices,')) {
            ws.send(SUBSCRIBE);
          } else if (head.startsWith('43/prices,1')) {
            c.ready = true;
            clients.add(c);
            settle(true);
          } else if (head.startsWith('44/prices')) {
            settle(false, 'connect_error');
          }
          return;
        }
        if (b0 === 0x30 /* '0' open */) {
          ws.send(`40${NS},`);
        }
      });
      ws.on('close', () => {
        if (c.ready) {
          c.ready = false;
          clients.delete(c);
          m.disconnects++;
        }
        settle(false, 'closed');
      });
      ws.on('error', (err) => settle(false, err.code || err.message));
    });
  }

  async function open(targets, count, ratePerSec) {
    const started = performance.now();
    const errors = {};
    let failed = 0;
    let launched = 0;
    const inflight = new Set();
    const perTick = Math.max(1, Math.round(ratePerSec / 20));
    while (launched < count) {
      for (let k = 0; k < perTick && launched < count; k++) {
        if (inflight.size >= cfg.maxPending) break;
        const target = targets[launched % targets.length];
        launched++;
        const p = openClient(target).then((err) => {
          inflight.delete(p);
          if (err) {
            failed++;
            errors[err] = (errors[err] ?? 0) + 1;
          }
        });
        inflight.add(p);
      }
      await sleep(50);
    }
    await Promise.all(inflight);
    return { requested: count, failed, errors, ms: Math.round(performance.now() - started) };
  }

  process.on('message', async (msg) => {
    switch (msg.cmd) {
      case 'open': {
        const before = m.statsMsgs;
        const r = await open(msg.targets, msg.count, msg.rate);
        process.send({ id: msg.id, ...r, statsMsgs: m.statsMsgs - before, connected: clients.size });
        break;
      }
      case 'measure': {
        m.from = msg.from;
        m.to = Infinity;
        m.received = 0;
        m.duplicates = 0;
        m.disconnects = 0;
        hist.fill(0);
        eld.reset();
        cpuMark = process.cpuUsage();
        wallMark = performance.now();
        process.send({ id: msg.id, readyAtStart: clients.size });
        break;
      }
      case 'stop': {
        m.to = msg.to;
        const cpu = process.cpuUsage(cpuMark);
        const wallUs = (performance.now() - wallMark) * 1000;
        process.send({
          id: msg.id,
          cpuPct: round(((cpu.user + cpu.system) / wallUs) * 100),
          // The histogram includes the 10 ms sampling interval itself.
          loopDelayP99Ms: round(Math.max(0, eld.percentile(99) / 1e6 - 10), 2),
        });
        break;
      }
      case 'report': {
        const sparse = [];
        for (let b = 0; b < HIST_SIZE; b++) if (hist[b]) sparse.push([b, hist[b]]);
        process.send({
          id: msg.id,
          received: m.received,
          duplicates: m.duplicates,
          disconnects: m.disconnects,
          readyAtEnd: clients.size,
          hist: sparse,
          rssMB: Math.round(process.memoryUsage().rss / 1048576),
        });
        m.from = Infinity; // late messages are counted as dropped
        break;
      }
      case 'exit': {
        for (const c of clients) c.ws.terminate();
        setTimeout(() => process.exit(0), 100);
        break;
      }
    }
  });
  process.send({ workerReady: true });
}

// ---------------------------------------------------------------------------
// Primary
// ---------------------------------------------------------------------------
async function runPrimary() {
  const { values: args } = parseArgs({
    options: {
      targets: { type: 'string', default: 'http://127.0.0.1:3002' },
      steps: { type: 'string', default: '1000,2000,4000,8000,12000,16000' },
      rate: { type: 'string', default: '10' },
      window: { type: 'string', default: '30' },
      settle: { type: 'string', default: '5' },
      grace: { type: 'string', default: '3' },
      workers: { type: 'string', default: String(Math.min(8, Math.max(2, os.cpus().length / 2))) },
      'connect-rate': { type: 'string', default: '500' },
      'connect-timeout-ms': { type: 'string', default: '60000' },
      'max-pending': { type: 'string', default: '200' },
      'slo-p99-ms': { type: 'string', default: '100' },
      'slo-drop-pct': { type: 'string', default: '0.1' },
      'keep-going': { type: 'boolean', default: false },
      symbol: { type: 'string', default: 'BTCUSDT' },
      interval: { type: 'string', default: '1m' },
      'amqp-url': { type: 'string', default: 'amqp://guest:guest@127.0.0.1:5672' },
      exchange: { type: 'string', default: 'tradex.prices' },
      'rabbit-api': { type: 'string', default: 'http://127.0.0.1:15672' },
      'rabbit-auth': { type: 'string', default: 'guest:guest' },
      containers: { type: 'string', default: 'tradeus-bench-ws-gateway-1-1' },
      label: { type: 'string', default: '' },
      out: { type: 'string' },
    },
  });

  const cfg = {
    targets: args.targets.split(',').map((s) => s.trim()).filter(Boolean),
    steps: args.steps.split(',').map((s) => Number.parseInt(s, 10)),
    rate: Number(args.rate),
    windowS: Number(args.window),
    settleS: Number(args.settle),
    graceS: Number(args.grace),
    workers: Number.parseInt(args.workers, 10),
    connectRate: Number(args['connect-rate']),
    connectTimeoutMs: Number(args['connect-timeout-ms']),
    maxPending: Number(args['max-pending']),
    sloP99Ms: Number(args['slo-p99-ms']),
    sloDropPct: Number(args['slo-drop-pct']),
    keepGoing: args['keep-going'],
    symbol: args.symbol.toUpperCase(),
    interval: args.interval,
    amqpUrl: args['amqp-url'],
    exchange: args.exchange,
    rabbitApi: args['rabbit-api'].replace(/\/$/, ''),
    rabbitAuth: args['rabbit-auth'],
    containers: args.containers.split(',').map((s) => s.trim()).filter(Boolean),
    label: args.label,
  };
  cfg.out =
    args.out ??
    `results/capacity-${cfg.label ? `${cfg.label}-` : ''}${new Date().toISOString().replace(/[:.]/g, '-')}.json`;

  // --- workers -------------------------------------------------------------
  const self = fileURLToPath(import.meta.url);
  const workerCfg = JSON.stringify({
    symbol: cfg.symbol,
    interval: cfg.interval,
    connectTimeoutMs: cfg.connectTimeoutMs,
    maxPending: Math.max(1, Math.floor(cfg.maxPending / cfg.workers)),
  });
  const workers = [];
  let shuttingDown = false;
  for (let i = 0; i < cfg.workers; i++) {
    const w = fork(self, ['--worker'], {
      env: { ...process.env, CAPACITY_WORKER_CFG: workerCfg },
      stdio: ['ignore', 'inherit', 'inherit', 'ipc'],
    });
    const pending = new Map();
    let nextId = 1;
    w.call = (msg) =>
      new Promise((resolve) => {
        const id = nextId++;
        pending.set(id, resolve);
        w.send({ ...msg, id });
      });
    await new Promise((resolve) => {
      w.on('message', (msg) => {
        if (msg.workerReady) return resolve();
        const r = pending.get(msg.id);
        if (r) {
          pending.delete(msg.id);
          r(msg);
        }
      });
    });
    w.on('exit', (code) => {
      if (code && !shuttingDown) {
        console.error(`worker ${i} exited with ${code}`);
      }
    });
    workers.push(w);
  }
  const all = (msg) => Promise.all(workers.map((w) => w.call(msg)));

  // --- publisher -----------------------------------------------------------
  const { default: amqp } = await import('amqplib');
  const conn = await amqp.connect(cfg.amqpUrl);
  const ch = await conn.createChannel();
  await ch.assertExchange(cfg.exchange, 'topic', { durable: true });
  const routingKey = `price.${cfg.symbol.toLowerCase()}`;
  let seq = 0;
  let publishing = true;
  const periodMs = 1000 / cfg.rate;
  const pubStart = performance.now();
  let lastPrice = 97_000;
  const publisherDone = (async () => {
    while (publishing) {
      const due = pubStart + seq * periodMs;
      const wait = due - performance.now();
      if (wait > 0) await sleep(wait);
      lastPrice += (Math.random() - 0.5) * 20;
      const t = Date.now();
      // Same fields collector-price publishes for a kline update.
      const msg = {
        symbol: cfg.symbol,
        timestamp: t,
        open: 97_000,
        high: Math.max(97_000, lastPrice),
        low: Math.min(97_000, lastPrice),
        close: round(lastPrice, 2),
        volume: 12.345,
        quoteVolume: 1_197_465.12,
        interval: cfg.interval,
        source: 'synthetic',
        streamType: 'kline',
        isClosed: false,
        openTime: t - (t % 60_000),
        seq,
        publishedAt: now(),
      };
      ch.publish(cfg.exchange, routingKey, Buffer.from(JSON.stringify(msg)));
      seq++;
    }
  })();

  // --- gateway / broker probes ----------------------------------------------
  const exec = promisify(execFile);
  const cgroups = {};
  for (const name of cfg.containers) {
    try {
      const { stdout } = await exec('docker', ['inspect', '-f', '{{.Id}}', name]);
      cgroups[name] = `/sys/fs/cgroup/system.slice/docker-${stdout.trim()}.scope`;
    } catch {
      console.warn(`warning: no container ${name}; gateway CPU will not be reported`);
    }
  }

  async function cgroupSample() {
    const out = {};
    for (const [name, dir] of Object.entries(cgroups)) {
      try {
        const stat = Object.fromEntries(
          (await readFile(`${dir}/cpu.stat`, 'utf8'))
            .trim()
            .split('\n')
            .map((l) => l.split(' '))
            .map(([k, v]) => [k, Number(v)]),
        );
        const mem = Number((await readFile(`${dir}/memory.current`, 'utf8')).trim());
        out[name] = { ...stat, memBytes: mem, at: performance.now() };
      } catch {
        // container gone
      }
    }
    return out;
  }

  function cgroupDelta(a, b) {
    const out = {};
    for (const name of Object.keys(b)) {
      if (!a[name]) continue;
      const wallUs = (b[name].at - a[name].at) * 1000;
      const periods = b[name].nr_periods - a[name].nr_periods;
      out[name] = {
        cpuCores: round((b[name].usage_usec - a[name].usage_usec) / wallUs, 2),
        throttledPeriodsPct: periods > 0 ? round(((b[name].nr_throttled - a[name].nr_throttled) / periods) * 100) : 0,
        memMB: Math.round(b[name].memBytes / 1048576),
      };
    }
    return out;
  }

  async function brokerQueues() {
    try {
      const res = await fetch(`${cfg.rabbitApi}/api/queues`, {
        headers: { Authorization: `Basic ${Buffer.from(cfg.rabbitAuth).toString('base64')}` },
        signal: AbortSignal.timeout(3000),
      });
      const out = {};
      for (const q of await res.json()) {
        if (/^ws-gateway\.ws-gateway-/.test(q.name)) {
          out[q.name] = { messages: q.messages ?? 0, consumers: q.consumers ?? 0 };
        }
      }
      return out;
    } catch (err) {
      return { error: err.message };
    }
  }

  // --- steps ----------------------------------------------------------------
  const env = {
    cpu: os.cpus()[0]?.model,
    hostThreads: os.cpus().length,
    hostMemGB: round(os.totalmem() / 1073741824, 1),
    node: process.version,
    platform: `${os.type()} ${os.release()}`,
  };
  console.log(
    `capacity: targets=${cfg.targets.join(',')} rate=${cfg.rate}/s window=${cfg.windowS}s workers=${cfg.workers} steps=${cfg.steps.join(',')}`,
  );

  const steps = [];
  let current = 0;
  for (const target of cfg.steps) {
    const add = target - current;
    if (add <= 0) continue;
    // Spread new clients over workers; each worker spreads over targets in
    // round-robin, offset so the per-target split stays even.
    const share = workers.map((_, i) => Math.floor(add / workers.length) + (i < add % workers.length ? 1 : 0));
    const rampCg0 = await cgroupSample();
    const rampStart = performance.now();
    const opened = await Promise.all(
      workers.map((w, i) =>
        share[i] > 0
          ? w.call({
              cmd: 'open',
              count: share[i],
              rate: cfg.connectRate / workers.length,
              targets: cfg.targets.map((_, k) => cfg.targets[(k + i + current) % cfg.targets.length]),
            })
          : { requested: 0, failed: 0, errors: {}, ms: 0, statsMsgs: 0, connected: 0 },
      ),
    );
    const rampMs = Math.round(performance.now() - rampStart);
    const rampGateways = cgroupDelta(rampCg0, await cgroupSample());
    current = target;
    const ramp = {
      added: add,
      failed: opened.reduce((s, r) => s + r.failed, 0),
      errors: opened.reduce((acc, r) => {
        for (const [k, v] of Object.entries(r.errors)) acc[k] = (acc[k] ?? 0) + v;
        return acc;
      }, {}),
      ms: rampMs,
      statsPacketsReceived: opened.reduce((s, r) => s + r.statsMsgs, 0),
      gateways: rampGateways,
    };

    await sleep(cfg.settleS * 1000);

    const from = seq;
    const starts = await all({ cmd: 'measure', from });
    const readyAtStart = starts.reduce((s, r) => s + r.readyAtStart, 0);
    const cg0 = await cgroupSample();
    const q0 = await brokerQueues();
    await sleep(cfg.windowS * 1000);
    const to = seq - 1;
    const cg1 = await cgroupSample();
    const stops = await all({ cmd: 'stop', to });
    await sleep(cfg.graceS * 1000);
    const q1 = await brokerQueues();
    const reports = await all({ cmd: 'report' });

    const hist = new Float64Array(HIST_SIZE);
    for (const r of reports) for (const [b, n] of r.hist) hist[b] += n;
    const published = to - from + 1;
    const expected = readyAtStart * published;
    const received = reports.reduce((s, r) => s + r.received, 0);
    const dropPct = expected > 0 ? ((expected - received) / expected) * 100 : 0;
    const latency = percentiles(hist, received, [50, 95, 99, 99.9]);
    const backlog = Object.values(q1)
      .filter((q) => typeof q === 'object')
      .reduce((s, q) => s + q.messages, 0);
    const backlogBefore = Object.values(q0)
      .filter((q) => typeof q === 'object')
      .reduce((s, q) => s + q.messages, 0);

    const reasons = [];
    if (!(latency.p99 <= cfg.sloP99Ms)) reasons.push(`p99 ${latency.p99} ms > ${cfg.sloP99Ms} ms`);
    if (dropPct > cfg.sloDropPct) reasons.push(`drops ${round(dropPct, 3)}% > ${cfg.sloDropPct}%`);
    if (backlog > Math.max(cfg.rate, backlogBefore)) reasons.push(`queue backlog ${backlog} msgs`);
    if (ramp.failed > 0) reasons.push(`${ramp.failed} clients failed to connect`);

    const step = {
      clients: target,
      readyAtStart,
      ramp,
      window: {
        seconds: cfg.windowS,
        published,
        expected,
        received,
        dropPct: round(dropPct, 3),
        duplicates: reports.reduce((s, r) => s + r.duplicates, 0),
        disconnects: reports.reduce((s, r) => s + r.disconnects, 0),
        deliveriesPerSec: Math.round(received / cfg.windowS),
        latencyMs: latency,
      },
      gateways: cgroupDelta(cg0, cg1),
      broker: { before: q0, after: q1 },
      generator: {
        workers: cfg.workers,
        maxWorkerCpuPct: Math.max(...stops.map((s) => s.cpuPct)),
        maxLoopDelayP99Ms: Math.max(...stops.map((s) => s.loopDelayP99Ms)),
        rssMB: reports.reduce((s, r) => s + r.rssMB, 0),
      },
      slo: { pass: reasons.length === 0, reasons },
    };
    steps.push(step);

    const gw = Object.entries(step.gateways)
      .map(([n, g]) => `${n.replace(/^tradeus-bench-/, '')}: ${g.cpuCores} cores, thr ${g.throttledPeriodsPct}%, ${g.memMB} MB`)
      .join(' | ');
    console.log(
      `[${target} clients] ramp ${(rampMs / 1000).toFixed(1)}s (${ramp.failed} failed, ${ramp.statsPacketsReceived} stats pkts) | ` +
        `p50 ${latency.p50} p95 ${latency.p95} p99 ${latency.p99} max ${latency.max} ms | ` +
        `drop ${round(dropPct, 3)}% | ${step.window.deliveriesPerSec} msg/s | ${gw} | ` +
        `gen cpu ${step.generator.maxWorkerCpuPct}% lag p99 ${step.generator.maxLoopDelayP99Ms} ms | ` +
        `${step.slo.pass ? 'PASS' : `FAIL (${reasons.join('; ')})`}`,
    );
    if (!step.slo.pass && !cfg.keepGoing) break;
  }

  publishing = false;
  await publisherDone;
  await conn.close().catch(() => undefined);
  shuttingDown = true;
  for (const w of workers) w.send({ cmd: 'exit' });

  const passed = steps.filter((s) => s.slo.pass);
  const result = {
    config: { ...cfg, amqpUrl: cfg.amqpUrl.replace(/:[^:@/]+@/, ':***@'), rabbitAuth: '<redacted>' },
    environment: env,
    maxClientsWithinSlo: passed.length ? Math.max(...passed.map((s) => s.clients)) : 0,
    firstFailure: steps.find((s) => !s.slo.pass)?.clients ?? null,
    steps,
  };
  console.log(
    `Max clients within SLO (p99 <= ${cfg.sloP99Ms} ms, drops <= ${cfg.sloDropPct}%): ${result.maxClientsWithinSlo}` +
      (result.firstFailure ? `, first failure at ${result.firstFailure}` : ''),
  );
  await mkdir(dirname(cfg.out), { recursive: true });
  await writeFile(cfg.out, JSON.stringify(result, null, 2));
  console.log(`Result written to ${cfg.out}`);
  setTimeout(() => process.exit(0), 300).unref();
}

if (process.argv.includes('--worker')) {
  runWorker().catch((err) => {
    console.error(err);
    process.exit(2);
  });
} else {
  runPrimary().catch((err) => {
    console.error(err);
    process.exit(2);
  });
}
