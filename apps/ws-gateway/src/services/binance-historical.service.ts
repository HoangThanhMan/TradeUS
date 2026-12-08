// apps/ws-gateway/src/services/binance-historical.service.ts

import { Injectable, Logger } from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import axios from 'axios';

export interface CandleData {
  time: number;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  quoteVolume: number;
}

export interface HistoricalCacheStats {
  /** Requests actually sent to Binance REST. */
  restCalls: number;
  /** Served from a cached snapshot that was still fresh. */
  cacheHits: number;
  /** Joined a Binance request that was already in flight for the same key. */
  coalesced: number;
  /** Binance requests that failed or returned no candles (never cached). */
  failures: number;
  entries: number;
  ttlMs: number;
  maxEntries: number;
}

interface CacheEntry {
  candles: CandleData[];
  expiresAt: number;
}

const INTERVAL_UNIT_MS: Record<string, number> = {
  s: 1_000,
  m: 60_000,
  h: 3_600_000,
  d: 86_400_000,
  w: 7 * 86_400_000,
  M: 30 * 86_400_000,
};

/**
 * Historical candles from Binance REST, shared across subscribers.
 *
 * Every Socket.IO subscribe asks for the same few snapshots (symbol x interval),
 * so without sharing, N clients cost N x symbols REST calls and a burst of
 * subscribes runs into Binance's per-IP rate limit. Two layers:
 *
 * - In-flight coalescing ("singleflight"): concurrent requests for one key
 *   share a single Binance call.
 * - A short TTL cache. The TTL is capped at one candle of the interval, so a
 *   snapshot is never missing a fully closed candle; the newest, still-open
 *   candle may be up to one TTL old, and the realtime stream updates it.
 *
 * Failures and empty responses are not cached. The cache holds at most
 * `maxEntries` snapshots (symbols come from clients), evicting the oldest.
 *
 * Returned arrays are shared between callers and must be treated as read-only.
 */
@Injectable()
export class BinanceHistoricalService {
  private readonly logger = new Logger(BinanceHistoricalService.name);
  private readonly baseUrl = 'https://api.binance.com/api/v3';
  private readonly ttlMs: number;
  private readonly maxEntries: number;
  private readonly cache = new Map<string, CacheEntry>();
  private readonly inflight = new Map<string, Promise<CandleData[]>>();
  private readonly stats = {
    restCalls: 0,
    cacheHits: 0,
    coalesced: 0,
    failures: 0,
  };

  constructor(configService: ConfigService) {
    this.ttlMs = configService.get<number>('historical.cacheTtlMs', 30_000);
    this.maxEntries = configService.get<number>(
      'historical.cacheMaxEntries',
      200,
    );
  }

  async getHistoricalKlines(
    symbol: string,
    interval: string,
    limit: number = 500,
  ): Promise<CandleData[]> {
    const normalizedSymbol = symbol.toUpperCase();
    const binanceInterval = this.convertInterval(interval);
    const cappedLimit = Math.min(limit, 1000); // Binance max is 1000
    const key = `${normalizedSymbol}:${binanceInterval}:${cappedLimit}`;

    const cached = this.cache.get(key);
    if (cached && cached.expiresAt > Date.now()) {
      this.stats.cacheHits++;
      return cached.candles;
    }

    const pending = this.inflight.get(key);
    if (pending) {
      this.stats.coalesced++;
      return pending;
    }

    const request = this.fetchKlines(
      normalizedSymbol,
      binanceInterval,
      cappedLimit,
    )
      .then((candles) => {
        if (candles.length > 0) {
          this.store(key, candles, binanceInterval);
        } else {
          this.stats.failures++;
        }
        return candles;
      })
      .finally(() => this.inflight.delete(key));

    this.inflight.set(key, request);
    return request;
  }

  getStats(): HistoricalCacheStats {
    return {
      ...this.stats,
      entries: this.cache.size,
      ttlMs: this.ttlMs,
      maxEntries: this.maxEntries,
    };
  }

  private store(key: string, candles: CandleData[], interval: string): void {
    const ttl = Math.min(this.ttlMs, this.intervalToMs(interval));
    // Re-inserting moves the key to the end, so iteration order is oldest first.
    this.cache.delete(key);
    this.cache.set(key, { candles, expiresAt: Date.now() + ttl });

    while (this.cache.size > this.maxEntries) {
      const oldest = this.cache.keys().next().value as string;
      this.cache.delete(oldest);
    }
  }

  private intervalToMs(interval: string): number {
    const match = /^(\d+)([smhdwM])$/.exec(interval);
    return match ? Number(match[1]) * INTERVAL_UNIT_MS[match[2]] : this.ttlMs;
  }

  /** One Binance REST call. Never throws: errors are logged and yield []. */
  private async fetchKlines(
    symbol: string,
    interval: string,
    limit: number,
  ): Promise<CandleData[]> {
    this.stats.restCalls++;
    try {
      this.logger.log(
        `Fetching historical data for ${symbol} ${interval} (limit: ${limit})`,
      );

      const response = await axios.get(`${this.baseUrl}/klines`, {
        params: { symbol, interval, limit },
        timeout: 10000, // 10s timeout
      });

      if (!response.data || !Array.isArray(response.data)) {
        this.logger.error('Invalid response from Binance API');
        return [];
      }

      const candles: CandleData[] = response.data.map((kline: any) => ({
        time: kline[0], // Open time
        open: parseFloat(kline[1]),
        high: parseFloat(kline[2]),
        low: parseFloat(kline[3]),
        close: parseFloat(kline[4]),
        volume: parseFloat(kline[5]),
        quoteVolume: parseFloat(kline[7]),
      }));

      this.logger.log(
        `✅ Fetched ${candles.length} candles for ${symbol} ${interval}`,
      );

      return candles;
    } catch (error) {
      this.logger.error(
        `Failed to fetch historical data for ${symbol} ${interval}`,
        error,
      );
      return [];
    }
  }

  /**
   * Convert internal interval format to Binance API format
   * Internal: 1s, 1m, 5m, 15m, 1h, 4h, 1d
   * Binance: 1s, 1m, 5m, 15m, 1h, 4h, 1d
   */
  private convertInterval(interval: string): string {
    const validIntervals = [
      '1s',
      '1m',
      '3m',
      '5m',
      '15m',
      '30m',
      '1h',
      '2h',
      '4h',
      '6h',
      '8h',
      '12h',
      '1d',
      '3d',
      '1w',
      '1M',
    ];

    // '1M' (month) and '1m' (minute) differ only by case.
    if (validIntervals.includes(interval)) {
      return interval;
    }
    const normalized = interval.toLowerCase();
    if (validIntervals.includes(normalized)) {
      return normalized;
    }

    // Fallback to 1m if invalid
    this.logger.warn(`Invalid interval ${interval}, using 1m as fallback`);
    return '1m';
  }

  /**
   * Get recommended limit based on interval
   */
  getRecommendedLimit(interval: string): number {
    switch (interval) {
      case '1s':
        return 500; // 2 minutes
      case '1m':
        return 500; // 4 hours
      case '5m':
        return 500; // 1 day
      case '15m':
        return 500; // ~5 days
      case '1h':
        return 500; // ~20 days
      case '4h':
        return 500; // ~80 days
      case '1d':
        return 500; // ~1.5 years
      default:
        return 500;
    }
  }
}
