import { BacktestEngine, HistoricalDataFetcher } from '../src/utils/backtestEngine';
import { STRATEGY_TEMPLATES } from '../src/types/backtest.types';
import type { BacktestConfig, CandleData, Strategy } from '../src/types/backtest.types';

const HOUR = 60 * 60 * 1000;
const START = Date.UTC(2026, 0, 1);

/** Binance: at most 1,000 hourly candles per request, from startTime on. */
function binance(url: string) {
  const query = new URL(url).searchParams;
  const candles: number[][] = [];
  let time = Math.ceil(Number(query.get('startTime')) / HOUR) * HOUR;
  while (time <= Number(query.get('endTime')) && candles.length < 1000) {
    candles.push([time, 100, 101, 99, 100, 5]);
    time += HOUR;
  }
  return { ok: true, status: 200, json: async () => candles };
}

describe('Loading prices', () => {
  const request = jest.fn();

  beforeEach(() => {
    request.mockReset().mockImplementation(async (url: string) => binance(url));
    global.fetch = request;
  });

  const load = (interval: string, end: string) =>
    HistoricalDataFetcher.fetchHistoricalData('BTCUSDT', interval, '01/01/2026', end);

  it('covers the whole period, not only the first 1,000 candles', async () => {
    const candles = await load('1h', '11/04/2026');

    expect(candles).toHaveLength(100 * 24 + 1);
    expect(candles[0].time).toBe(START);
    expect(candles.every((c, i) => c.time === START + i * HOUR)).toBe(true);
  });

  it('fails when Binance does, instead of inventing prices', async () => {
    request.mockResolvedValue({ ok: false, status: 503 });

    await expect(load('1h', '02/01/2026')).rejects.toThrow('503');
  });

  it('refuses a period with too many candles before asking for any', async () => {
    await expect(load('1m', '01/01/2027')).rejects.toThrow('525,601 candles');
    expect(request).not.toHaveBeenCalled();
  });
});

describe('Running a strategy', () => {
  const candle = (index: number, price: number, volume = 5): CandleData => ({
    time: START + index * HOUR, open: price, high: price, low: price, close: price, volume,
  });

  const MA_CROSS: Strategy = {
    type: 'template',
    name: 'MA Cross',
    templateId: 'ma_cross',
    conditions: [
      { id: '1', indicator1: 'SMA', indicator1Params: [10], action: 'cross_above', indicator2: 'SMA', indicator2Params: [30] },
    ],
  };

  const run = async (
    candles: CandleData[],
    strategy: Strategy = MA_CROSS,
    advancedOptions: BacktestConfig['advancedOptions'] = { splitCapital: false },
  ) => {
    const config: BacktestConfig = {
      symbol: 'BTCUSDT', interval: '1h', startDate: '01/01/2026', endDate: '06/01/2026',
      capital: 1000, lots: 1, stopLoss: 50, takeProfit: 500, strategy, advancedOptions,
    };
    return (await new BacktestEngine(config, candles).execute()).trades;
  };

  /** Falls, then rises, so that the fast average crosses the slow one once. */
  const valley = Array.from({ length: 120 }, (_, i) => candle(i, 100 + Math.abs(i - 60)));

  beforeAll(() => jest.spyOn(console, 'log').mockImplementation(() => undefined));

  it('enters where the averages cross', async () => {
    const trades = await run(valley);

    expect(trades.map((t) => t.type)).toEqual(['BUY', 'SELL']);
    expect(trades[0].amount).toBe(950);
  });

  it('invests one of the parts the capital is split into', async () => {
    const trades = await run(valley, MA_CROSS, { splitCapital: true, splitParts: 4 });

    expect(trades[0].amount).toBe(250);
  });

  it('compares volume with the average volume, not with the average price', async () => {
    const quiet = Array.from({ length: 100 }, (_, i) => candle(i, 100, i === 70 ? 50 : 5));
    const trades = await run(quiet, {
      type: 'custom',
      name: 'Busy hour',
      conditions: [{ id: '1', indicator1: 'Volume', action: 'above', indicator2: 'SMA', indicator2Params: [20] }],
    });

    expect(trades[0].timestamp).toBe(quiet[70].time);
  });

  /** The same rising random walk in every run. */
  const walk = (() => {
    let seed = 7;
    const random = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
    let price = 1000;
    return Array.from({ length: 1500 }, (_, i) => {
      price *= 1 + (random() - 0.48) * 0.03;
      return candle(i, price, 1 + 10 * random());
    });
  })();

  it.each(STRATEGY_TEMPLATES)('$name finds trades', async ({ id, name, conditions }) => {
    const trades = await run(walk, { type: 'template', name, templateId: id, conditions });

    expect(trades.length).toBeGreaterThan(0);
  });
});
