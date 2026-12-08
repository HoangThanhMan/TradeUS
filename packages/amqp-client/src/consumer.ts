import { Channel, ConsumeMessage } from 'amqplib';
import { AmqpConnection } from './connection';
import {
  AmqpConfig,
  AmqpLogger,
  ConsumeOptions,
  MessageHandler,
} from './types';

interface Subscription {
  queue: string;
  patterns: string[];
  handler: MessageHandler;
  // Kept so a resubscribe after reconnect declares the queue exactly as the
  // caller did. Falling back to defaults here turned non-durable auto-delete
  // queues into durable orphans that kept filling after the consumer left.
  options: Required<ConsumeOptions>;
  consumerTag?: string;
}

const DEFAULT_CONSUME_OPTIONS: Required<ConsumeOptions> = {
  durable: true,
  autoDelete: false,
  exclusive: false,
  prefetch: 10,
  noAck: false,
};

/**
 * AMQP Consumer
 * Handles consuming messages from RabbitMQ queues
 */
export class AmqpConsumer extends AmqpConnection {
  private subscriptions: Map<string, Subscription> = new Map();

  constructor(config: AmqpConfig, logger?: AmqpLogger) {
    super(config, logger);
  }

  /**
   * Subscribe to messages matching routing patterns
   * @param queue - Queue name
   * @param patterns - Array of routing key patterns (supports wildcards)
   * @param handler - Message handler callback
   * @param options - Consumer options
   */
  async subscribe<T = unknown>(
    queue: string,
    patterns: string[],
    handler: MessageHandler<T>,
    options: ConsumeOptions = {},
  ): Promise<string> {
    // A second consumer on the same queue would split its messages
    // round-robin, and only one subscription per queue survives a reconnect.
    if (this.subscriptions.has(queue)) {
      throw new Error(`Already subscribed to queue ${queue}`);
    }

    const subscription: Subscription = {
      queue,
      patterns,
      handler: handler as MessageHandler,
      options: { ...DEFAULT_CONSUME_OPTIONS, ...options },
    };

    subscription.consumerTag = await this.consume(subscription);
    this.subscriptions.set(queue, subscription);

    this.logger.info(
      { queue, patterns, consumerTag: subscription.consumerTag },
      'Subscribed to queue',
    );

    return subscription.consumerTag;
  }

  /**
   * Declare, bind and start consuming one subscription on the current channel.
   */
  private async consume(subscription: Subscription): Promise<string> {
    const channel = this.channel;
    if (!channel) {
      throw new Error('Cannot subscribe - not connected');
    }

    const { queue, patterns, handler } = subscription;
    const { durable, autoDelete, exclusive, prefetch, noAck } =
      subscription.options;

    await channel.prefetch(prefetch);
    await channel.assertQueue(queue, { durable, autoDelete, exclusive });

    for (const pattern of patterns) {
      await channel.bindQueue(queue, this.config.exchange, pattern);
      this.logger.info(
        { queue, pattern, exchange: this.config.exchange },
        'Queue bound to exchange',
      );
    }

    const { consumerTag } = await channel.consume(
      queue,
      (msg: ConsumeMessage | null) => this.dispatch(channel, msg, subscription),
      { noAck },
    );

    return consumerTag;
  }

  /**
   * Run the handler and settle the message on the channel it arrived on.
   * Acking on a newer channel after a reconnect would be an unknown delivery
   * tag, which makes RabbitMQ close that channel.
   */
  private async dispatch(
    channel: Channel,
    msg: ConsumeMessage | null,
    { queue, handler, options }: Subscription,
  ): Promise<void> {
    if (!msg) return;
    const ack = !options.noAck && channel === this.channel;

    try {
      const message = JSON.parse(msg.content.toString());
      await handler(message, msg.fields.routingKey, msg);
      if (ack) channel.ack(msg);
    } catch (error) {
      this.logger.error({ error, queue }, 'Error processing message');
      // Reject and don't requeue (send to DLQ if configured)
      if (ack) channel.nack(msg, false, false);
    }
  }

  /**
   * Unsubscribe from a queue
   * @param queue - Queue name to unsubscribe from
   */
  async unsubscribe(queue: string): Promise<void> {
    const subscription = this.subscriptions.get(queue);

    if (!subscription) {
      this.logger.warn({ queue }, 'No subscription found for queue');
      return;
    }

    if (this.channel && subscription.consumerTag) {
      await this.channel.cancel(subscription.consumerTag);
    }

    this.subscriptions.delete(queue);
    this.logger.info({ queue }, 'Unsubscribed from queue');
  }

  /**
   * Restore subscriptions after reconnection, with their original options.
   * Throws if any of them fails, so the base class retries the whole
   * reconnect instead of reporting connected with a missing subscription.
   */
  protected override async onReconnect(): Promise<void> {
    this.logger.info(
      { count: this.subscriptions.size },
      'Restoring subscriptions after reconnect',
    );

    for (const subscription of this.subscriptions.values()) {
      subscription.consumerTag = await this.consume(subscription);
      this.logger.info({ queue: subscription.queue }, 'Subscription restored');
    }
  }

  /**
   * Get all active subscriptions
   */
  getSubscriptions(): string[] {
    return Array.from(this.subscriptions.keys());
  }

  /**
   * Check if subscribed to a queue
   */
  isSubscribed(queue: string): boolean {
    return this.subscriptions.has(queue);
  }

  /**
   * Close connection and clear subscriptions
   */
  override async close(): Promise<void> {
    this.subscriptions.clear();
    await super.close();
  }
}
