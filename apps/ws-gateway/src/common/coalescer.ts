/**
 * Runs `fn` at most once per `intervalMs`, on the trailing edge: every
 * schedule() call made while a run is pending is merged into that run.
 *
 * Used for the `stats` broadcast. It goes to every connected client, so
 * sending it on each connect and disconnect made a storm of N clients
 * reconnecting (after a deploy or a gateway restart) cost about N²/2 packets.
 */
export class Coalescer {
  private timer: NodeJS.Timeout | null = null;

  constructor(
    private readonly fn: () => void,
    private readonly intervalMs: number,
  ) {}

  schedule(): void {
    if (this.timer) return;
    this.timer = setTimeout(() => {
      this.timer = null;
      this.fn();
    }, this.intervalMs);
    this.timer.unref();
  }

  cancel(): void {
    if (this.timer) {
      clearTimeout(this.timer);
      this.timer = null;
    }
  }
}
