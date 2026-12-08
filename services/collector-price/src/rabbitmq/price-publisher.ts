import { AmqpPublisher, AmqpConfig, AmqpLogger } from '@tradeus/amqp-client';
import { PriceMessage } from '@tradeus/shared-types';
import config from '../config';
import logger from '../logger';

/**
 * Logger adapter to use the existing logger with AmqpLogger interface
 */
const amqpLogger: AmqpLogger = {
  info: (obj, msg) => logger.info(obj, msg),
  warn: (obj, msg) => logger.warn(obj, msg),
  error: (obj, msg) => logger.error(obj, msg),
  debug: (obj, msg) => logger.debug(obj, msg),
};

/**
 * PricePublisher handles publishing price messages to RabbitMQ
 */
export class PricePublisher {
  private publisher: AmqpPublisher;
  private routingKeyPrefix: string;

  constructor() {
    const amqpConfig: AmqpConfig = {
      url: config.rabbitmq.url,
      exchange: config.rabbitmq.exchange,
      exchangeType: config.rabbitmq.exchangeType as 'topic' | 'direct' | 'fanout' | 'headers',
      reconnect: {
        ...config.amqpReconnect,
        // Without a broker every price is dropped; exit and let the container
        // restart policy take over instead of running on as a silent no-op.
        onGiveUp: (attempts) => {
          logger.error({ attempts }, 'RabbitMQ unreachable, exiting so the container restarts');
          process.exit(1);
        },
      },
    };

    this.publisher = new AmqpPublisher(amqpConfig, amqpLogger);
    this.routingKeyPrefix = config.rabbitmq.routingKeyPrefix;
  }

  /**
   * Connect to RabbitMQ
   */
  async connect(): Promise<void> {
    await this.publisher.connect();
  }

  /** Publish a price message
   * @param message - PriceMessage to publish
   * @returns true if published successfully, false otherwise
   */
  async publish(message: PriceMessage): Promise<boolean> {
    const routingKey = `${this.routingKeyPrefix}.${message.symbol.toLowerCase()}`;
    return this.publisher.publish(routingKey, message);
  }

  /**
   * Close the publisher connection
   */
  async close(): Promise<void> {
    await this.publisher.close();
  }

  /** Check if the publisher is connected
   * @returns true if connected, false otherwise
   */
  isConnected(): boolean {
    return this.publisher.isConnected();
  }
}

// Export singleton instance for backward compatibility
export const pricePublisher = new PricePublisher();

// Also export the class as default
export default PricePublisher;
