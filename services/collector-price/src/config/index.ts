import dotenv from 'dotenv';

dotenv.config();

export interface Config {
  nodeEnv: string;
  logLevel: string;
  binance: {
    wsUrl: string;
    symbols: string[];
    streamType: string;
  };
  rabbitmq: {
    url: string;
    exchange: string;
    exchangeType: string;
    routingKeyPrefix: string;
  };
  reconnect: {
    intervalMs: number;
    maxAttempts: number;
  };
  // RabbitMQ publisher only; `reconnect` above drives the Binance clients.
  amqpReconnect: {
    intervalMs: number;
    maxIntervalMs: number;
    maxAttempts: number;
  };
  // Touched after successful publishes; read by the Docker HEALTHCHECK.
  heartbeatFile: string;
}

export const config: Config = {
  nodeEnv: process.env.NODE_ENV || 'development',
  logLevel: process.env.LOG_LEVEL || 'info',
  binance: {
    wsUrl: process.env.BINANCE_WS_URL || 'wss://fstream.binance.com/stream',
    symbols: (process.env.BINANCE_SYMBOLS || 'btcusdt,ethusdt,bnbusdt,solusdt,bchusdt,avaxusdt,aptusdt,icpusdt,egldusdt,ltcusdt,atomusdt,linkusdt,dotusdt,nearusdt,ftmusdt,axsusdt,suiusdt,uniusdt,sandusdt,apeusdt,chzusdt,blzusdt,oneusdt,osmosdusdt,stiusdt,minaustdt,maticusdt,trxusdt,dogeusdt,xrpusdt,adausdt').split(',').map(s => s.trim().toLowerCase()),
    streamType: process.env.BINANCE_STREAM_TYPE || 'miniTicker',
  },
  rabbitmq: {
    url: process.env.RABBITMQ_URL || 'amqp://guest:guest@localhost:5672',
    exchange: process.env.RABBITMQ_EXCHANGE || 'tradex.prices',
    exchangeType: process.env.RABBITMQ_EXCHANGE_TYPE || 'topic',
    routingKeyPrefix: process.env.RABBITMQ_ROUTING_KEY_PREFIX || 'price',
  },
  reconnect: {
    intervalMs: parseInt(process.env.RECONNECT_INTERVAL_MS || '5000', 10),
    maxAttempts: parseInt(process.env.MAX_RECONNECT_ATTEMPTS || '10', 10),
  },
  amqpReconnect: {
    intervalMs: parseInt(process.env.AMQP_RECONNECT_INTERVAL_MS || '1000', 10),
    maxIntervalMs: parseInt(process.env.AMQP_RECONNECT_MAX_INTERVAL_MS || '10000', 10),
    maxAttempts: parseInt(process.env.AMQP_RECONNECT_MAX_ATTEMPTS || '30', 10),
  },
  heartbeatFile: process.env.HEARTBEAT_FILE || '/tmp/collector-heartbeat',
};

export default config;
