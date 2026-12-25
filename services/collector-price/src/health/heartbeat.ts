import { writeFile } from 'fs/promises';

/**
 * Liveness signal for a service with no HTTP server.
 *
 * `beat()` is called after every successful publish. It writes the current
 * time to a file at most once per `minIntervalMs`, and the Docker HEALTHCHECK
 * reports unhealthy when that timestamp gets too old: Binance stopped sending,
 * or RabbitMQ stopped accepting.
 */
export class Heartbeat {
  private lastWrite = 0;

  constructor(
    private readonly path: string,
    private readonly minIntervalMs = 5000,
    private readonly now: () => number = Date.now,
  ) {}

  /** Resolves once the time is written; it never fails, so nobody has to wait. */
  async beat(): Promise<void> {
    const now = this.now();
    if (now - this.lastWrite < this.minIntervalMs) return;
    this.lastWrite = now;
    // Best effort: a failed write only makes the next healthcheck fail.
    await writeFile(this.path, String(now)).catch(() => undefined);
  }
}
