import { mkdtempSync, readFileSync, existsSync } from 'fs';
import { tmpdir } from 'os';
import { join } from 'path';
import { Heartbeat } from '../src/health/heartbeat';

describe('Heartbeat', () => {
  let file: string;
  let clock: number;

  beforeEach(() => {
    file = join(mkdtempSync(join(tmpdir(), 'heartbeat-')), 'beat');
    clock = 1_000_000;
  });

  it('writes the current time on the first beat', async () => {
    await new Heartbeat(file, 5000, () => clock).beat();
    expect(readFileSync(file, 'utf8')).toBe(String(clock));
  });

  it('skips beats inside the interval and writes again after it', async () => {
    const heartbeat = new Heartbeat(file, 5000, () => clock);
    await heartbeat.beat();

    clock += 4999;
    await heartbeat.beat();
    expect(readFileSync(file, 'utf8')).toBe('1000000');

    clock += 1;
    await heartbeat.beat();
    expect(readFileSync(file, 'utf8')).toBe('1005000');
  });

  it('does not fail when the file cannot be written', async () => {
    const heartbeat = new Heartbeat(join(file, 'missing-dir', 'beat'), 0, () => clock);
    await expect(heartbeat.beat()).resolves.toBeUndefined();
    expect(existsSync(join(file, 'missing-dir'))).toBe(false);
  });
});
