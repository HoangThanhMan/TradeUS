export default () => ({
  port: parseInt(process.env.PORT || '3001', 10),
  instanceId: process.env.INSTANCE_ID || 'ws-gateway-1',
  nodeEnv: process.env.NODE_ENV || 'development',
  
  rabbitmq: {
    url: process.env.RABBITMQ_URL || 'amqp://guest:guest@localhost:5672',
    exchange: process.env.RABBITMQ_EXCHANGE || 'tradex.prices',
    exchangeType: process.env.RABBITMQ_EXCHANGE_TYPE || 'topic',
    queuePrefix: process.env.RABBITMQ_QUEUE_PREFIX || 'ws-gateway',
    // Remove quotes if present in env value and split by comma
    routingPatterns: (process.env.RABBITMQ_ROUTING_PATTERNS || 'price.#')
      .replace(/^["']|["']$/g, '')
      .split(','),
  },

  // Sentiment RabbitMQ configuration
  sentiment: {
    exchange: process.env.SENTIMENT_EXCHANGE || 'sentiment.exchange',
    queuePrefix: process.env.SENTIMENT_QUEUE_PREFIX || 'ws-gateway.sentiment',
    routingPatterns: (process.env.SENTIMENT_ROUTING_PATTERNS || 'sentiment.result.#,sentiment.alert.#,sentiment.batch.#')
      .replace(/^["']|["']$/g, '')
      .split(','),
    // Sentiment service API URL for fetching historical data
    serviceUrl: process.env.SENTIMENT_SERVICE_URL || 'http://localhost:8001',
  },

  // Alert / Email notification RabbitMQ configuration
  alert: {
    exchange: process.env.ALERT_EXCHANGE || 'alert.exchange',
    queuePrefix: process.env.ALERT_QUEUE_PREFIX || 'ws-gateway.alert',
    routingPatterns: (process.env.ALERT_ROUTING_PATTERNS || 'alert.notification.#,alert.email.#')
      .replace(/^["']|["']$/g, '')
      .split(','),
  },
  
  cors: {
    origins: (process.env.CORS_ORIGINS || 'http://localhost:3000').split(','),
  },
  
  // Binance REST snapshot cache shared by all subscribers (see
  // BinanceHistoricalService). The TTL is further capped at one candle.
  historical: {
    cacheTtlMs: parseInt(process.env.HISTORICAL_CACHE_TTL_MS || '30000', 10),
    cacheMaxEntries: parseInt(process.env.HISTORICAL_CACHE_MAX_ENTRIES || '200', 10),
  },

  // `stats` (connected client count) goes to every client; it is sent at most
  // once per interval instead of on every connect and disconnect.
  stats: {
    broadcastIntervalMs: parseInt(process.env.STATS_BROADCAST_INTERVAL_MS || '1000', 10),
  },

  reconnect: {
    maxAttempts: parseInt(process.env.RECONNECT_MAX_ATTEMPTS || '30', 10),
    intervalMs: parseInt(process.env.RECONNECT_INTERVAL_MS || '1000', 10),
    maxIntervalMs: parseInt(process.env.RECONNECT_MAX_INTERVAL_MS || '10000', 10),
  },
});
