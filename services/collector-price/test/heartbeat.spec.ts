import { mkdtempSync, readFileSync, existsSync } from 'fs';
import { tmpdir } from 'os';
import { join } from 'path';
import { Heartbeat } from '../src/health/heartbeat';

// writeFile is fire-and-forget inside beat(); give it a turn of the loop.
const flush = () => new Promise((resolve) => setTimeout(resolve, 20));

describe('Heartbeat', () => {
  let file: string;
  let clock: number;

  beforeEach(() => {
    file = join(mkdtempSync(join(tmpdir(), 'heartbeat-')), 'beat');
    clock = 1_000_000;
  });

  it('writes the current time on the first beat', async () => {
    new Heartbeat(file, 5000, () => clock).beat();
    await flush();
    expect(readFileSync(file, 'utf8')).toBe(String(clock));
  });

  it('skips beats inside the interval and writes again after it', async () => {
    const heartbeat = new Heartbeat(file, 5000, () => clock);
    heartbeat.beat();
    await flush();

    clock += 4999;
    heartbeat.beat();
    await flush();
    expect(readFileSync(file, 'utf8')).toBe('1000000');

    clock += 1;
    heartbeat.beat();
    await flush();
    expect(readFileSync(file, 'utf8')).toBe('1005000');
  });

  it('does not throw when the file cannot be written', async () => {
    const heartbeat = new Heartbeat(join(file, 'missing-dir', 'beat'), 0, () => clock);
    expect(() => heartbeat.beat()).not.toThrow();
    await flush();
    expect(existsSync(join(file, 'missing-dir'))).toBe(false);
  });
});
