import amqp, { Channel, ChannelModel } from 'amqplib';
import {
  AmqpConfig,
  AmqpLogger,
  ConnectionState,
  defaultLogger,
} from './types';

const DEFAULT_MAX_INTERVAL_MS = 30_000;

/**
 * Base AMQP Connection Manager
 * Handles connection lifecycle, reconnection, and channel management
 *
 * Reconnection keeps retrying with exponential backoff and jitter until it
 * succeeds or `reconnect.maxAttempts` consecutive attempts have failed, then
 * calls `reconnect.onGiveUp`. After a successful reconnect, `onReconnect()`
 * restores state (subscriptions); if that fails the new connection is dropped
 * and the retry loop continues, so a half-restored client never counts as
 * connected.
 */
export class AmqpConnection {
  protected connection: ChannelModel | null = null;
  protected channel: Channel | null = null;
  protected state: ConnectionState = 'disconnected';
  protected reconnectAttempts = 0;
  protected readonly config: AmqpConfig;
  protected readonly logger: AmqpLogger;
  private reconnectTimer: NodeJS.Timeout | null = null;

  constructor(config: AmqpConfig, logger?: AmqpLogger) {
    this.config = config;
    this.logger = logger || defaultLogger;
  }

  /**
   * Connect to RabbitMQ and set up the exchange
   */
  async connect(): Promise<void> {
    if (this.state !== 'disconnected') {
      return;
    }

    this.state = 'connecting';

    try {
      await this.open();
      this.reconnectAttempts = 0;
    } catch (error) {
      this.state = 'disconnected';
      this.logger.error({ error }, 'Failed to connect to RabbitMQ');
      throw error;
    }
  }

  /**
   * Open a connection and channel, declare the exchange, and watch both for
   * unexpected closure. Leaves state untouched on failure.
   */
  private async open(): Promise<void> {
    const maskedUrl = this.config.url.replace(/:[^:@]+@/, ':***@');
    this.logger.info({ url: maskedUrl }, 'Connecting to RabbitMQ...');

    const connection = await amqp.connect(this.config.url);

    try {
      // amqplib emits 'error' and then 'close' for the same failure. Only
      // 'close' drives reconnection; 'error' is logged so it is not unhandled.
      connection.on('error', (err) => {
        this.logger.error({ err }, 'RabbitMQ connection error');
      });
      connection.on('close', () =>
        this.onUnexpectedClose(connection, 'connection'),
      );

      const channel = await connection.createChannel();

      // A channel-level error (e.g. PRECONDITION_FAILED on assertQueue) closes
      // only the channel. Without this the connection would stay open while
      // nothing is consumed or published any more.
      channel.on('error', (err) => {
        this.logger.error({ err }, 'RabbitMQ channel error');
      });
      channel.on('close', () => this.onUnexpectedClose(connection, 'channel'));

      await channel.assertExchange(
        this.config.exchange,
        this.config.exchangeType,
        {
          durable: true,
        },
      );

      // close() may have run while we were awaiting; don't resurrect.
      if (this.state === 'disconnected') {
        throw new Error('Connection closed while connecting');
      }

      this.connection = connection;
      this.channel = channel;
      this.state = 'connected';

      this.logger.info(
        { exchange: this.config.exchange, type: this.config.exchangeType },
        'RabbitMQ connected and exchange declared',
      );
    } catch (error) {
      // Don't leak a half-open connection when channel setup fails.
      await connection.close().catch(() => undefined);
      throw error;
    }
  }

  /**
   * Close handler for both the connection and its channel. Ignores events from
   * a connection that is no longer current and from intentional closes.
   */
  private onUnexpectedClose(
    source: ChannelModel,
    what: 'connection' | 'channel',
  ): void {
    if (source !== this.connection || this.state !== 'connected') {
      return;
    }
    this.logger.warn({ what }, `RabbitMQ ${what} closed unexpectedly`);
    this.handleDisconnect();
  }

  /**
   * Handle disconnection and start the reconnection loop
   */
  protected handleDisconnect(): void {
    const stale = this.connection;
    this.channel = null;
    this.connection = null;
    this.state = 'reconnecting';

    this.scheduleReconnect();

    // If only the channel died, the connection is still open: close it so it
    // is not leaked. Fire-and-forget, never awaited: when the broker is
    // shutting down the channel closes first and close() on the dying
    // connection can hang, which used to stall the retry loop forever.
    if (stale) {
      stale.close().catch(() => undefined);
    }
  }

  private scheduleReconnect(): void {
    if (this.state !== 'reconnecting') {
      return;
    }

    const { maxAttempts } = this.config.reconnect;
    if (this.reconnectAttempts >= maxAttempts) {
      this.state = 'disconnected';
      this.logger.error(
        { attempts: this.reconnectAttempts },
        'Max reconnection attempts reached for RabbitMQ, giving up',
      );
      this.config.reconnect.onGiveUp?.(this.reconnectAttempts);
      return;
    }

    this.reconnectAttempts++;
    const delayMs = this.backoffDelay(this.reconnectAttempts);
    this.logger.info(
      { attempt: this.reconnectAttempts, maxAttempts, delayMs },
      'Scheduling reconnection to RabbitMQ...',
    );

    this.reconnectTimer = setTimeout(() => {
      this.reconnectTimer = null;
      void this.attemptReconnect();
    }, delayMs);
  }

  private async attemptReconnect(): Promise<void> {
    if (this.state !== 'reconnecting') {
      return; // close() was called while we were waiting
    }

    try {
      await this.open();
    } catch (err) {
      this.logger.error(
        { err, attempt: this.reconnectAttempts },
        'Reconnection attempt failed',
      );
      this.scheduleReconnect();
      return;
    }

    try {
      await this.onReconnect();
      this.reconnectAttempts = 0;
      this.logger.info({}, 'RabbitMQ reconnected');
    } catch (err) {
      // The attempt counter is not reset here, so a broker that accepts
      // connections but rejects every resubscribe still ends in onGiveUp.
      this.logger.error(
        { err },
        'Failed to restore state after reconnect, retrying',
      );
      // If the connection dropped while restoring, its close handler has
      // already started the next attempt.
      if (this.getState() === 'connected') {
        this.handleDisconnect();
      }
    }
  }

  /**
   * Exponential backoff with "equal jitter": half the delay is fixed, half is
   * random, so replicas that lost the broker together do not retry in lockstep.
   */
  protected backoffDelay(attempt: number): number {
    const base = this.config.reconnect.intervalMs;
    const cap = this.config.reconnect.maxIntervalMs ?? DEFAULT_MAX_INTERVAL_MS;
    const exp = Math.min(cap, base * 2 ** (attempt - 1));
    return Math.round(exp / 2 + Math.random() * (exp / 2));
  }

  /**
   * Hook called after successful reconnection
   * Override in subclasses to restore subscriptions, etc. Throwing makes the
   * reconnect count as failed and schedules another attempt.
   */
  protected async onReconnect(): Promise<void> {
    // Override in subclasses
  }

  /**
   * Close the connection gracefully
   */
  async close(): Promise<void> {
    this.state = 'disconnected';

    if (this.reconnectTimer) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }

    const { channel, connection } = this;
    this.channel = null;
    this.connection = null;

    try {
      if (channel) {
        await channel.close();
      }
      if (connection) {
        await connection.close();
      }
      this.logger.info({}, 'RabbitMQ connection closed gracefully');
    } catch (error) {
      this.logger.error({ error }, 'Error closing RabbitMQ connection');
    }
  }

  /**
   * Check if connected
   */
  isConnected(): boolean {
    return this.state === 'connected' && this.channel !== null;
  }

  /**
   * Get current connection state
   */
  getState(): ConnectionState {
    return this.state;
  }

  /**
   * Get the channel (for advanced usage)
   */
  getChannel(): Channel | null {
    return this.channel;
  }
}
