import axios from 'axios';
import { ConfigService } from '@nestjs/config';
import { BinanceHistoricalService } from './binance-historical.service';

jest.mock('axios', () => ({ __esModule: true, default: { get: jest.fn() } }));
const getMock = axios.get as unknown as jest.Mock;

/** One Binance kline row, the array shape the REST API returns. */
const row = (openTime: number) => [
  openTime,
  '1',
  '2',
  '0.5',
  '1.5',
  '10',
  openTime + 59_999,
  '15',
];

/** A response that resolves only when the test says so. */
function deferred() {
  let resolve!: (v: unknown) => void;
  let reject!: (e: unknown) => void;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

function makeService(config: Record<string, number> = {}) {
  return new BinanceHistoricalService(
    new ConfigService({ historical: config }),
  );
}

beforeEach(() => {
  jest.useFakeTimers();
  getMock.mockReset();
  getMock.mockResolvedValue({ data: [row(0), row(60_000)] });
});

afterEach(() => {
  jest.useRealTimers();
});

describe('BinanceHistoricalService cache', () => {
  it('coalesces concurrent requests for the same snapshot into one REST call', async () => {
    const service = makeService();
    const pending = deferred();
    getMock.mockReturnValueOnce(pending.promise);

    // 1,000 clients subscribing at once.
    const calls = Array.from({ length: 1000 }, () =>
      service.getHistoricalKlines('btcusdt', '1m', 500),
    );
    pending.resolve({ data: [row(0)] });
    const results = await Promise.all(calls);

    expect(getMock).toHaveBeenCalledTimes(1);
    expect(results.every((r) => r === results[0] && r.length === 1)).toBe(true);
    expect(service.getStats()).toMatchObject({
      restCalls: 1,
      coalesced: 999,
      cacheHits: 0,
    });
  });

  it('serves later requests from cache until the TTL expires', async () => {
    const service = makeService({ cacheTtlMs: 30_000 });

    await service.getHistoricalKlines('BTCUSDT', '1m');
    jest.advanceTimersByTime(29_999);
    await service.getHistoricalKlines('BTCUSDT', '1m');
    expect(getMock).toHaveBeenCalledTimes(1);

    jest.advanceTimersByTime(1);
    await service.getHistoricalKlines('BTCUSDT', '1m');
    expect(getMock).toHaveBeenCalledTimes(2);
    expect(service.getStats()).toMatchObject({ restCalls: 2, cacheHits: 1 });
  });

  it('caps the TTL at one candle so a snapshot never misses a closed candle', async () => {
    const service = makeService({ cacheTtlMs: 30_000 });

    await service.getHistoricalKlines('BTCUSDT', '1s');
    jest.advanceTimersByTime(1_000);
    await service.getHistoricalKlines('BTCUSDT', '1s');

    expect(getMock).toHaveBeenCalledTimes(2);
  });

  it('keeps separate snapshots per symbol, interval and limit', async () => {
    const service = makeService();

    await Promise.all([
      service.getHistoricalKlines('BTCUSDT', '1m', 500),
      service.getHistoricalKlines('ETHUSDT', '1m', 500),
      service.getHistoricalKlines('BTCUSDT', '5m', 500),
      service.getHistoricalKlines('BTCUSDT', '1m', 100),
    ]);

    expect(getMock).toHaveBeenCalledTimes(4);
  });

  it('does not cache failures or empty responses, and shares the failure while in flight', async () => {
    const service = makeService();
    const pending = deferred();
    getMock.mockReturnValueOnce(pending.promise);

    const calls = [1, 2, 3].map(() =>
      service.getHistoricalKlines('BTCUSDT', '1m'),
    );
    pending.reject(new Error('429 Too Many Requests'));
    expect(await Promise.all(calls)).toEqual([[], [], []]);
    expect(getMock).toHaveBeenCalledTimes(1);

    getMock.mockResolvedValueOnce({ data: [] });
    expect(await service.getHistoricalKlines('BTCUSDT', '1m')).toEqual([]);

    // Both outcomes were dropped, so the next request goes to Binance again.
    expect(await service.getHistoricalKlines('BTCUSDT', '1m')).toHaveLength(2);
    expect(getMock).toHaveBeenCalledTimes(3);
    expect(service.getStats()).toMatchObject({
      restCalls: 3,
      failures: 2,
      entries: 1,
    });
  });

  it('evicts the oldest snapshot beyond maxEntries', async () => {
    const service = makeService({ cacheMaxEntries: 2 });

    await service.getHistoricalKlines('AAAUSDT', '1m');
    await service.getHistoricalKlines('BBBUSDT', '1m');
    await service.getHistoricalKlines('CCCUSDT', '1m');
    expect(service.getStats().entries).toBe(2);

    await service.getHistoricalKlines('BBBUSDT', '1m'); // still cached
    expect(getMock).toHaveBeenCalledTimes(3);
    await service.getHistoricalKlines('AAAUSDT', '1m'); // evicted, refetched
    expect(getMock).toHaveBeenCalledTimes(4);
  });

  it("keeps '1M' (month) distinct from '1m' (minute)", async () => {
    const service = makeService();

    await service.getHistoricalKlines('BTCUSDT', '1M');
    await service.getHistoricalKlines('BTCUSDT', '1m');

    expect(getMock.mock.calls.map(([, opts]) => opts.params.interval)).toEqual([
      '1M',
      '1m',
    ]);
  });
});
