// src/utils/backtestEngine.ts
import {
  BacktestConfig,
  BacktestResult,
  BacktestTrade,
  BacktestSummary,
  BacktestChartData,
  CandleData,
  SignalMarker,
  EquityPoint,
  StrategyCondition,
  IndicatorType,
} from '../types/backtest.types';

/**
 * ==========================================
 * RECOMMENDED DEFAULT PARAMETERS
 * ==========================================
 */
export const RECOMMENDED_DEFAULTS = {
  symbol: 'BTCUSDT',
  interval: '1h',
  startDate: '01/01/2024',
  endDate: '01/01/2025',
  capital: 10000,
  lots: 1,
  stopLoss: 3,
  takeProfit: 6,
  strategy: {
    type: 'template' as const,
    name: 'Moving Average Crossover',
    templateId: 'ma_cross',
    conditions: [
      {
        id: '1',
        indicator1: 'SMA',
        indicator1Params: [10],
        action: 'cross_above' as const,
        indicator2: 'SMA',
        indicator2Params: [30],
      },
    ],
  },
  advancedOptions: {
    splitCapital: false,
  },
};

/**
 * ==========================================
 * HISTORICAL DATA FETCHER
 * ==========================================
 */
export class HistoricalDataFetcher {
  private static readonly BINANCE_API = 'https://api.binance.com/api/v3';
  private static readonly PAGE_SIZE = 1000; // the most Binance returns at once
  private static readonly MAX_CANDLES = 50_000;

  /** Every candle of the period. Throws when Binance does not deliver them. */
  static async fetchHistoricalData(
    symbol: string,
    interval: string,
    startDate: string,
    endDate: string,
  ): Promise<CandleData[]> {
    const startTime = this.parseDate(startDate);
    const endTime = this.parseDate(endDate);

    const expected =
      Math.floor((endTime - startTime) / this.getIntervalMs(interval)) + 1;
    if (expected > this.MAX_CANDLES) {
      throw new Error(
        `This period has ${expected.toLocaleString('en-US')} candles, and ` +
          `${this.MAX_CANDLES.toLocaleString('en-US')} is the most a backtest takes. ` +
          'Choose a longer interval or a shorter period.',
      );
    }

    const candles: CandleData[] = [];
    let from = startTime;
    while (from <= endTime) {
      const page = await this.fetchPage(symbol, interval, from, endTime);
      candles.push(...page);
      if (page.length < this.PAGE_SIZE) break;
      from = page[page.length - 1].time + 1;
    }

    console.log(`✅ Fetched ${candles.length} candles from Binance`);
    return candles;
  }

  private static async fetchPage(
    symbol: string,
    interval: string,
    startTime: number,
    endTime: number,
  ): Promise<CandleData[]> {
    const response = await fetch(
      `${this.BINANCE_API}/klines?symbol=${symbol}&interval=${interval}&startTime=${startTime}&endTime=${endTime}&limit=${this.PAGE_SIZE}`,
    );
    if (!response.ok) {
      throw new Error(`Binance did not deliver the prices (${response.status})`);
    }

    const data = await response.json();
    return data.map((kline: any[]) => ({
      time: kline[0],
      open: parseFloat(kline[1]),
      high: parseFloat(kline[2]),
      low: parseFloat(kline[3]),
      close: parseFloat(kline[4]),
      volume: parseFloat(kline[5]),
    }));
  }

  /** dd/mm/yyyy, as the form has it, at midnight UTC. */
  private static parseDate(date: string): number {
    return new Date(date.split('/').reverse().join('-')).getTime();
  }

  private static getIntervalMs(interval: string): number {
    const unit = interval.slice(-1).toLowerCase();
    const value = parseInt(interval.slice(0, -1)) || 1;

    switch (unit) {
      case 's':
        return value * 1000;
      case 'm':
        return value * 60 * 1000;
      case 'h':
        return value * 60 * 60 * 1000;
      case 'd':
        return value * 24 * 60 * 60 * 1000;
      case 'w':
        return value * 7 * 24 * 60 * 60 * 1000;
      default:
        return 60 * 1000;
    }
  }
}

/**
 * ==========================================
 * BACKTEST ENGINE
 * ==========================================
 */
export class BacktestEngine {
  private config: BacktestConfig;
  private candles: CandleData[];
  private trades: BacktestTrade[] = [];
  private equity: number;
  private currentPosition: BacktestTrade | null = null;
  private indicators: Map<string, number[]> = new Map();

  constructor(config: BacktestConfig, candles: CandleData[]) {
    this.config = config;
    this.candles = candles;
    this.equity = config.capital;
  }

  static async executeWithHistoricalData(
    config: BacktestConfig,
  ): Promise<BacktestResult> {
    console.log('🚀 Starting backtest execution...');

    const candles = await HistoricalDataFetcher.fetchHistoricalData(
      config.symbol,
      config.interval,
      config.startDate,
      config.endDate,
    );

    if (candles.length === 0) {
      throw new Error('No historical data available');
    }

    const engine = new BacktestEngine(config, candles);
    return engine.execute();
  }

  async execute(): Promise<BacktestResult> {
    const startTime = Date.now();

    console.log(`📊 Backtesting ${this.candles.length} candles...`);

    // Calculate required indicators
    this.calculateRequiredIndicators();

    for (let i = 50; i < this.candles.length; i++) {
      const candle = this.candles[i];

      // Check exits
      if (this.currentPosition) {
        const shouldStrategyExit = this.checkStrategyExitSignal(i);

        if (shouldStrategyExit) {
          console.log(`🔄 Strategy exit signal at index ${i}`);
          this.exitPosition(i, candle, 'strategy');
          continue;
        }

        this.checkExitIntrabar(i, candle);
      }

      // Check entry if not in position
      if (!this.currentPosition) {
        this.checkEntry(i, candle);
      }
    }

    // Close any remaining position at end
    if (this.currentPosition) {
      const lastCandle = this.candles[this.candles.length - 1];
      this.exitPosition(this.candles.length - 1, lastCandle, 'end_of_test');
    }

    const executionTime = Date.now() - startTime;

    console.log(`✅ Backtest complete in ${executionTime}ms`);
    console.log(
      `📈 Total trades: ${this.trades.filter((t) => t.type === 'SELL').length}`,
    );

    return {
      config: this.config,
      trades: this.trades,
      summary: this.calculateSummary(),
      chartData: this.generateChartData(),
      executionTime,
      indicators: this.indicators,
    };
  }

  private checkEntrySignal(index: number): boolean {
    const { type, templateId, conditions } = this.config.strategy;

    if (type === 'template') {
      switch (templateId) {
        case 'ma_cross':
          return this.checkMACrossEntry(index);
        case 'bb_bounce':
          return this.checkBBBounceEntry(index);
        case 'rsi_oversold':
          return this.checkRSIOversoldEntry(index);
        case 'macd_cross':
          return this.checkMACDCrossEntry(index);
        case 'ema_trend':
          return this.checkEMATrendEntry(index);
      }
    }

    return !!conditions?.length && this.evaluateConditions(conditions, index);
  }

  private calculateRequiredIndicators(): void {
    const closes = this.candles.map((c) => c.close);

    for (const condition of this.config.strategy.conditions ?? []) {
      this.calculateIndicator(
        condition.indicator1,
        condition.indicator1Params,
        closes,
      );
      if (typeof condition.indicator2 === 'string') {
        this.calculateIndicator(
          condition.indicator2,
          condition.indicator2Params,
          closes,
        );
      }
      const period = condition.indicator2Params?.[0];
      if (this.comparesVolumes(condition) && period) {
        const volumes = this.candles.map((c) => c.volume);
        this.indicators.set(
          `Volume_SMA_${period}`,
          this.calculateSMA(volumes, period),
        );
      }
    }

    console.log('📊 Indicators:', Array.from(this.indicators.keys()));
  }

  /** "Volume above SMA" means the average volume, not the average price. */
  private comparesVolumes(condition: StrategyCondition): boolean {
    return condition.indicator1 === 'Volume' && condition.indicator2 === 'SMA';
  }

  private calculateIndicator(
    indicator: IndicatorType,
    params: number[] | undefined,
    closes: number[],
  ): void {
    const period = params?.[0];

    switch (indicator) {
      case 'SMA':
        if (period) {
          this.indicators.set(`SMA_${period}`, this.calculateSMA(closes, period));
        }
        break;
      case 'EMA':
        if (period) {
          this.indicators.set(`EMA_${period}`, this.calculateEMA(closes, period));
        }
        break;
      case 'RSI':
        if (period) {
          this.indicators.set(`RSI_${period}`, this.calculateRSI(closes, period));
        }
        break;
      case 'MACD':
      case 'MACD_Signal': {
        const { macd, signal } = this.calculateMACD(closes);
        this.indicators.set('MACD', macd);
        this.indicators.set('MACD_Signal', signal);
        break;
      }
      case 'BB_Upper':
      case 'BB_Middle':
      case 'BB_Lower':
        if (period) {
          const bands = this.calculateBollingerBands(closes, period, 2);
          this.indicators.set(`BB_Upper_${period}`, bands.upper);
          this.indicators.set(`BB_Middle_${period}`, bands.middle);
          this.indicators.set(`BB_Lower_${period}`, bands.lower);
        }
        break;
    }
  }

  private checkEntry(index: number, candle: CandleData): void {
    if (!this.checkEntrySignal(index)) return;

    const { type, name } = this.config.strategy;
    this.enterPosition(
      index,
      candle,
      type === 'template' ? `${name} Signal` : 'Custom strategy conditions met',
    );
  }

  private checkStrategyExitSignal(index: number): boolean {
    if (!this.currentPosition || index < 1) return false;

    const { type, templateId, conditions } = this.config.strategy;

    if (type === 'template') {
      switch (templateId) {
        case 'ma_cross':
          return this.checkMACrossExit(index);
        case 'bb_bounce':
          return this.checkBBBounceExit(index);
        case 'rsi_oversold':
          return this.checkRSIOversoldExit(index);
        case 'macd_cross':
          return this.checkMACDCrossExit(index);
        case 'ema_trend':
          return this.checkEMATrendExit(index);
      }
    }

    return !!conditions?.length && this.evaluateExitConditions(conditions, index);
  }

  private checkExitIntrabar(index: number, candle: CandleData): void {
    if (!this.currentPosition || index < 1) return;

    const entryPrice = this.currentPosition.price;
    const pnlAtHigh = ((candle.high - entryPrice) / entryPrice) * 100;
    const pnlAtLow = ((candle.low - entryPrice) / entryPrice) * 100;

    const slHit = pnlAtLow <= -this.config.stopLoss;
    const tpHit = pnlAtHigh >= this.config.takeProfit;

    if (slHit && tpHit) {
      const slPrice = entryPrice * (1 - this.config.stopLoss / 100);
      const tpPrice = entryPrice * (1 + this.config.takeProfit / 100);

      if (candle.close < candle.open) {
        this.exitPositionAtPrice(index, candle, slPrice, 'stop_loss');
        return;
      } else {
        this.exitPositionAtPrice(index, candle, tpPrice, 'take_profit');
        return;
      }
    }

    if (slHit) {
      const slPrice = entryPrice * (1 - this.config.stopLoss / 100);
      this.exitPositionAtPrice(index, candle, slPrice, 'stop_loss');
      return;
    }

    if (tpHit) {
      const tpPrice = entryPrice * (1 + this.config.takeProfit / 100);
      this.exitPositionAtPrice(index, candle, tpPrice, 'take_profit');
      return;
    }
  }

  private checkMACrossEntry(index: number): boolean {
    const params = this.config.strategy.conditions?.[0];
    const fastPeriod = params?.indicator1Params?.[0] || 10;
    const slowPeriod = params?.indicator2Params?.[0] || 30;

    const smaFast = this.indicators.get(`SMA_${fastPeriod}`);
    const smaSlow = this.indicators.get(`SMA_${slowPeriod}`);

    if (!smaFast || !smaSlow || index < 1) return false;

    const prevFast = smaFast[index - 1];
    const currFast = smaFast[index];
    const prevSlow = smaSlow[index - 1];
    const currSlow = smaSlow[index];

    if (
      isNaN(prevFast) ||
      isNaN(currFast) ||
      isNaN(prevSlow) ||
      isNaN(currSlow)
    ) {
      return false;
    }

    return prevFast <= prevSlow && currFast > currSlow;
  }

  private checkBBBounceEntry(index: number): boolean {
    const price = this.candles[index].close;
    const bbLower = this.indicators.get('BB_Lower_20');

    if (!bbLower || index < 1) return false;

    const prevPrice = this.candles[index - 1].close;
    const prevBBLower = bbLower[index - 1];
    const currBBLower = bbLower[index];

    if (isNaN(prevBBLower) || isNaN(currBBLower)) return false;

    return prevPrice >= prevBBLower && price < currBBLower;
  }

  private checkRSIOversoldEntry(index: number): boolean {
    const rsi = this.indicators.get('RSI_14');
    if (!rsi || index < 1) return false;

    const currRSI = rsi[index];
    const prevRSI = rsi[index - 1];

    if (isNaN(currRSI) || isNaN(prevRSI)) return false;

    return prevRSI >= 30 && currRSI < 30;
  }

  private checkMACDCrossEntry(index: number): boolean {
    const macd = this.indicators.get('MACD');
    const signal = this.indicators.get('MACD_Signal');

    if (!macd || !signal || index < 1) return false;

    const prevMACD = macd[index - 1];
    const currMACD = macd[index];
    const prevSignal = signal[index - 1];
    const currSignal = signal[index];

    if (
      isNaN(prevMACD) ||
      isNaN(currMACD) ||
      isNaN(prevSignal) ||
      isNaN(currSignal)
    ) {
      return false;
    }

    return prevMACD <= prevSignal && currMACD > currSignal;
  }

  private checkEMATrendEntry(index: number): boolean {
    const price = this.candles[index].close;
    const ema50 = this.indicators.get('EMA_50');
    const ema200 = this.indicators.get('EMA_200');

    if (!ema50 || !ema200) return false;

    const currEMA50 = ema50[index];
    const currEMA200 = ema200[index];
    const prevEMA50 = ema50[index - 1];

    if (isNaN(currEMA50) || isNaN(currEMA200) || isNaN(prevEMA50)) return false;

    const inUptrend = price > currEMA50 && currEMA50 > currEMA200;
    const prevPrice = this.candles[index - 1]?.close;
    const priceCrossedUp =
      prevPrice !== undefined && prevPrice <= prevEMA50 && price > currEMA50;

    return inUptrend && priceCrossedUp;
  }

  private checkMACrossExit(index: number): boolean {
    const params = this.config.strategy.conditions?.[0];
    const fastPeriod = params?.indicator1Params?.[0] || 10;
    const slowPeriod = params?.indicator2Params?.[0] || 30;

    const smaFast = this.indicators.get(`SMA_${fastPeriod}`);
    const smaSlow = this.indicators.get(`SMA_${slowPeriod}`);

    if (!smaFast || !smaSlow || index < 1) return false;

    const prevFast = smaFast[index - 1];
    const currFast = smaFast[index];
    const prevSlow = smaSlow[index - 1];
    const currSlow = smaSlow[index];

    if (
      isNaN(prevFast) ||
      isNaN(currFast) ||
      isNaN(prevSlow) ||
      isNaN(currSlow)
    ) {
      return false;
    }

    return prevFast >= prevSlow && currFast < currSlow;
  }

  private checkBBBounceExit(index: number): boolean {
    const price = this.candles[index].close;
    const bbUpper = this.indicators.get('BB_Upper_20');

    if (!bbUpper || index < 1) return false;

    const prevPrice = this.candles[index - 1].close;
    const prevBBUpper = bbUpper[index - 1];
    const currBBUpper = bbUpper[index];

    if (isNaN(prevBBUpper) || isNaN(currBBUpper)) return false;

    return prevPrice <= prevBBUpper && price > currBBUpper;
  }

  private checkRSIOversoldExit(index: number): boolean {
    const rsi = this.indicators.get('RSI_14');
    if (!rsi || index < 1) return false;

    const currRSI = rsi[index];
    const prevRSI = rsi[index - 1];

    if (isNaN(currRSI) || isNaN(prevRSI)) return false;

    return prevRSI <= 70 && currRSI > 70;
  }

  private checkMACDCrossExit(index: number): boolean {
    const macd = this.indicators.get('MACD');
    const signal = this.indicators.get('MACD_Signal');

    if (!macd || !signal || index < 1) return false;

    const prevMACD = macd[index - 1];
    const currMACD = macd[index];
    const prevSignal = signal[index - 1];
    const currSignal = signal[index];

    if (
      isNaN(prevMACD) ||
      isNaN(currMACD) ||
      isNaN(prevSignal) ||
      isNaN(currSignal)
    ) {
      return false;
    }

    return prevMACD >= prevSignal && currMACD < currSignal;
  }

  private checkEMATrendExit(index: number): boolean {
    const price = this.candles[index].close;
    const ema50 = this.indicators.get('EMA_50');

    if (!ema50 || index < 1) return false;

    const currEMA50 = ema50[index];
    const prevPrice = this.candles[index - 1]?.close;
    const prevEMA50 = ema50[index - 1];

    if (isNaN(currEMA50) || isNaN(prevEMA50) || prevPrice === undefined) {
      return false;
    }

    return prevPrice >= prevEMA50 && price < currEMA50;
  }

  private enterPosition(
    index: number,
    candle: CandleData,
    reason: string,
  ): void {
    const amountToInvest = this.config.advancedOptions.splitCapital
      ? this.equity / (this.config.advancedOptions.splitParts ?? 2)
      : this.equity * 0.95;

    const trade: BacktestTrade = {
      id: `trade_${Date.now()}_${index}`,
      type: 'BUY',
      timestamp: candle.time,
      price: candle.close,
      amount: amountToInvest,
      reason,
    };

    this.trades.push(trade);
    this.currentPosition = trade;
    this.equity -= amountToInvest;

    console.log(`✅ BUY at ${candle.close.toFixed(2)} - ${reason}`);
  }

  private exitPosition(
    index: number,
    candle: CandleData,
    exitReason: string,
  ): void {
    this.exitPositionAtPrice(index, candle, candle.close, exitReason);
  }

  private exitPositionAtPrice(
    index: number,
    candle: CandleData,
    exitPrice: number,
    exitReason: string,
  ): void {
    if (!this.currentPosition) return;

    const entryPrice = this.currentPosition.price;
    const pnl =
      (exitPrice - entryPrice) * (this.currentPosition.amount / entryPrice);
    const pnlPercent = ((exitPrice - entryPrice) / entryPrice) * 100;

    const sellTrade: BacktestTrade = {
      id: `trade_${Date.now()}_${index}`,
      type: 'SELL',
      timestamp: candle.time,
      price: exitPrice,
      amount: this.currentPosition.amount + pnl,
      reason: this.currentPosition.reason,
      pnl,
      pnlPercent,
      exitReason,
    };

    this.trades.push(sellTrade);
    this.equity += this.currentPosition.amount + pnl;
    this.currentPosition = null;

    console.log(
      `❌ SELL at ${exitPrice.toFixed(2)} (${exitReason}) | P&L: ${pnl > 0 ? '+' : ''}${pnl.toFixed(2)} (${pnlPercent > 0 ? '+' : ''}${pnlPercent.toFixed(2)}%)`,
    );
  }

  private evaluateConditions(
    conditions: StrategyCondition[],
    index: number,
  ): boolean {
    if (index < 50) return false;

    let result = true;

    for (let i = 0; i < conditions.length; i++) {
      const condition = conditions[i];
      const conditionMet = this.evaluateCondition(condition, index);

      if (i === 0) {
        result = conditionMet;
      } else {
        const logic = conditions[i - 1].logic || 'AND';
        result =
          logic === 'AND' ? result && conditionMet : result || conditionMet;
      }
    }

    return result;
  }

  private evaluateExitConditions(
    conditions: StrategyCondition[],
    index: number,
  ): boolean {
    if (index < 50) return false;

    let result = true;

    for (let i = 0; i < conditions.length; i++) {
      const condition = conditions[i];
      const exitCondition = this.invertConditionForExit(condition);
      const conditionMet = this.evaluateCondition(exitCondition, index);

      if (i === 0) {
        result = conditionMet;
      } else {
        const logic = conditions[i - 1].logic || 'AND';
        result =
          logic === 'AND' ? result && conditionMet : result || conditionMet;
      }
    }

    return result;
  }

  private invertConditionForExit(
    condition: StrategyCondition,
  ): StrategyCondition {
    const exitAction = this.getOppositeAction(condition.action);
    return { ...condition, action: exitAction };
  }

  private getOppositeAction(action: string): any {
    switch (action) {
      case 'cross_above':
        return 'cross_below';
      case 'cross_below':
        return 'cross_above';
      case 'above':
        return 'below';
      case 'below':
        return 'above';
      default:
        return action;
    }
  }

  private evaluateCondition(
    condition: StrategyCondition,
    index: number,
  ): boolean {
    const first = (at: number) =>
      this.getIndicatorValue(condition.indicator1, condition.indicator1Params, at);
    const second = (at: number) =>
      typeof condition.indicator2 === 'number'
        ? condition.indicator2
        : this.getIndicatorValue(
            this.comparesVolumes(condition) ? 'Volume_SMA' : condition.indicator2,
            condition.indicator2Params,
            at,
          );

    const val1 = first(index);
    const val2 = second(index);
    const prevVal1 = first(index - 1);
    const prevVal2 = second(index - 1);

    if (isNaN(val1) || isNaN(val2) || isNaN(prevVal1) || isNaN(prevVal2)) {
      return false;
    }

    let result = false;

    switch (condition.action) {
      case 'cross_above':
        result = prevVal1 <= prevVal2 && val1 > val2;
        break;
      case 'cross_below':
        result = prevVal1 >= prevVal2 && val1 < val2;
        break;
      case 'above':
        result = val1 > val2;
        break;
      case 'below':
        result = val1 < val2;
        break;
      case 'equals':
        result = Math.abs(val1 - val2) < 0.0001;
        break;
      default:
        result = false;
    }

    return result;
  }

  private getIndicatorName(indicator: string, params?: number[]): string {
    if (params && params.length > 0) {
      return `${indicator}(${params[0]})`;
    }
    return indicator;
  }

  private getIndicatorValue(
    indicator: string,
    params: number[] | undefined,
    index: number,
  ): number {
    if (indicator === 'Price') {
      return this.candles[index].close;
    }

    if (indicator === 'Volume') {
      return this.candles[index].volume;
    }

    if (indicator === 'Value' && params && params.length > 0) {
      return params[0];
    }

    const key =
      params && params.length > 0 ? `${indicator}_${params[0]}` : indicator;
    const values = this.indicators.get(key);
    return values ? values[index] : NaN;
  }

  private calculateSummary(): BacktestSummary {
    const sellTrades = this.trades.filter((t) => t.type === 'SELL');
    const wins = sellTrades.filter((t) => (t.pnl ?? 0) > 0);
    const losses = sellTrades.filter((t) => (t.pnl ?? 0) <= 0);

    const totalPnL = sellTrades.reduce((sum, t) => sum + (t.pnl ?? 0), 0);
    const totalPnLPercent =
      ((this.equity - this.config.capital) / this.config.capital) * 100;

    const avgWin =
      wins.length > 0
        ? wins.reduce((sum, t) => sum + (t.pnl ?? 0), 0) / wins.length
        : 0;
    const avgLoss =
      losses.length > 0
        ? Math.abs(
            losses.reduce((sum, t) => sum + (t.pnl ?? 0), 0) / losses.length,
          )
        : 0;

    const grossProfit = wins.reduce((sum, t) => sum + (t.pnl ?? 0), 0);
    const grossLoss = Math.abs(
      losses.reduce((sum, t) => sum + (t.pnl ?? 0), 0),
    );
    const profitFactor = grossLoss > 0 ? grossProfit / grossLoss : 0;

    const bestTrade = sellTrades.reduce(
      (best, t) => ((t.pnl ?? 0) > (best.pnl ?? 0) ? t : best),
      sellTrades[0] || { pnl: 0, pnlPercent: 0, timestamp: 0 },
    );

    const worstTrade = sellTrades.reduce(
      (worst, t) => ((t.pnl ?? 0) < (worst.pnl ?? 0) ? t : worst),
      sellTrades[0] || { pnl: 0, pnlPercent: 0, timestamp: 0 },
    );

    return {
      totalTrades: sellTrades.length,
      winningTrades: wins.length,
      losingTrades: losses.length,
      winRate:
        sellTrades.length > 0 ? (wins.length / sellTrades.length) * 100 : 0,
      totalPnL,
      totalPnLPercent,
      avgWin,
      avgLoss,
      maxDrawdown: this.calculateMaxDrawdown(),
      profitFactor,
      bestTrade: {
        pnl: bestTrade.pnl ?? 0,
        pnlPercent: bestTrade.pnlPercent ?? 0,
        date: new Date(bestTrade.timestamp).toISOString(),
      },
      worstTrade: {
        pnl: worstTrade.pnl ?? 0,
        pnlPercent: worstTrade.pnlPercent ?? 0,
        date: new Date(worstTrade.timestamp).toISOString(),
      },
    };
  }

  private calculateMaxDrawdown(): number {
    let peak = this.config.capital;
    let maxDrawdown = 0;
    let equity = this.config.capital;

    this.trades.forEach((trade) => {
      if (trade.type === 'SELL' && trade.pnl) {
        equity += trade.pnl;

        if (equity > peak) {
          peak = equity;
        }

        const drawdown = ((peak - equity) / peak) * 100;
        if (drawdown > maxDrawdown) {
          maxDrawdown = drawdown;
        }
      }
    });

    return maxDrawdown;
  }

  private generateChartData(): BacktestChartData {
    const buySignals: SignalMarker[] = [];
    const sellSignals: SignalMarker[] = [];
    const equityCurve: EquityPoint[] = [];

    let equity = this.config.capital;
    let peak = equity;

    const findCandleAtTimestamp = (timestamp: number): CandleData | null => {
      let closestCandle: CandleData | null = null;
      let minDiff = Infinity;

      for (const candle of this.candles) {
        const diff = Math.abs(candle.time - timestamp);
        if (diff < minDiff) {
          minDiff = diff;
          closestCandle = candle;
        }
      }

      return closestCandle;
    };

    this.trades.forEach((trade) => {
      const candle = findCandleAtTimestamp(trade.timestamp);

      if (trade.type === 'BUY') {
        buySignals.push({
          timestamp: trade.timestamp,
          price: trade.price,
          type: 'BUY',
          reason: trade.reason,
          candleLow: candle ? candle.low : trade.price * 0.99,
          candleHigh: candle ? candle.high : trade.price * 1.01,
          tradeId: trade.id,
        });
      } else if (trade.type === 'SELL') {
        sellSignals.push({
          timestamp: trade.timestamp,
          price: trade.price,
          type: 'SELL',
          reason: trade.exitReason || 'exit',
          candleLow: candle ? candle.low : trade.price * 0.99,
          candleHigh: candle ? candle.high : trade.price * 1.01,
          tradeId: trade.id,
        });

        if (trade.pnl) {
          equity += trade.pnl;
          if (equity > peak) peak = equity;

          const drawdown = ((peak - equity) / peak) * 100;

          equityCurve.push({
            timestamp: trade.timestamp,
            equity,
            drawdown,
          });
        }
      }
    });

    return {
      candles: this.candles,
      buySignals,
      sellSignals,
      equityCurve,
    };
  }

  // Technical Indicators
  private calculateSMA(data: number[], period: number): number[] {
    const result: number[] = [];
    for (let i = 0; i < data.length; i++) {
      if (i < period - 1) {
        result.push(NaN);
      } else {
        const sum = data
          .slice(i - period + 1, i + 1)
          .reduce((a, b) => a + b, 0);
        result.push(sum / period);
      }
    }
    return result;
  }

  private calculateEMA(data: number[], period: number): number[] {
    const result: number[] = [];
    const multiplier = 2 / (period + 1);

    let sma = 0;
    for (let i = 0; i < period; i++) {
      sma += data[i];
    }
    sma = sma / period;

    for (let i = 0; i < data.length; i++) {
      if (i < period - 1) {
        result.push(NaN);
      } else if (i === period - 1) {
        result.push(sma);
      } else {
        const ema = (data[i] - result[i - 1]) * multiplier + result[i - 1];
        result.push(ema);
      }
    }
    return result;
  }

  private calculateRSI(data: number[], period: number): number[] {
    const result: number[] = [];
    const gains: number[] = [];
    const losses: number[] = [];

    for (let i = 1; i < data.length; i++) {
      const change = data[i] - data[i - 1];
      gains.push(change > 0 ? change : 0);
      losses.push(change < 0 ? Math.abs(change) : 0);
    }

    for (let i = 0; i < data.length; i++) {
      if (i < period) {
        result.push(NaN);
      } else {
        const avgGain =
          gains.slice(i - period, i).reduce((a, b) => a + b, 0) / period;
        const avgLoss =
          losses.slice(i - period, i).reduce((a, b) => a + b, 0) / period;

        if (avgLoss === 0) {
          result.push(100);
        } else {
          const rs = avgGain / avgLoss;
          result.push(100 - 100 / (1 + rs));
        }
      }
    }
    return result;
  }

  private calculateMACD(data: number[]): {
    macd: number[];
    signal: number[];
    histogram: number[];
  } {
    const ema12 = this.calculateEMA(data, 12);
    const ema26 = this.calculateEMA(data, 26);
    const macd = ema12.map((val, i) => val - ema26[i]);

    const validMacd = macd.map((v) => (isNaN(v) ? 0 : v));
    const signal = this.calculateEMA(validMacd, 9);
    const histogram = macd.map((val, i) => val - (signal[i] || 0));

    return { macd, signal, histogram };
  }

  private calculateBollingerBands(
    data: number[],
    period: number,
    stdDev: number,
  ): { upper: number[]; middle: number[]; lower: number[] } {
    const middle = this.calculateSMA(data, period);
    const upper: number[] = [];
    const lower: number[] = [];

    for (let i = 0; i < data.length; i++) {
      if (i < period - 1) {
        upper.push(NaN);
        lower.push(NaN);
      } else {
        const slice = data.slice(i - period + 1, i + 1);
        const mean = middle[i];
        const variance =
          slice.reduce((sum, val) => sum + Math.pow(val - mean, 2), 0) / period;
        const sd = Math.sqrt(variance);

        upper.push(mean + stdDev * sd);
        lower.push(mean - stdDev * sd);
      }
    }
    return { upper, middle, lower };
  }
}
