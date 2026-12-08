import { EventEmitter } from 'events';
import amqp from 'amqplib';
import { AmqpConsumer } from '../src/consumer';
import { AmqpConfig, AmqpLogger } from '../src/types';

jest.mock('amqplib', () => ({
  __esModule: true,
  default: { connect: jest.fn() },
}));
const connectMock = amqp.connect as unknown as jest.Mock;

const silent: AmqpLogger = {
  info: jest.fn(),
  warn: jest.fn(),
  error: jest.fn(),
  debug: jest.fn(),
};

class FakeChannel extends EventEmitter {
  assertExchange = jest.fn().mockResolvedValue({});
  prefetch = jest.fn().mockResolvedValue(undefined);
  assertQueue = jest.fn().mockResolvedValue({});
  bindQueue = jest.fn().mockResolvedValue({});
  consume = jest.fn().mockResolvedValue({ consumerTag: 'ctag' });
  cancel = jest.fn().mockResolvedValue({});
  ack = jest.fn();
  nack = jest.fn();
  close = jest.fn().mockImplementation(async () => {
    this.emit('close');
  });
}

class FakeConnection extends EventEmitter {
  channel = new FakeChannel();
  createChannel = jest.fn().mockImplementation(async () => this.channel);
  close = jest.fn().mockImplementation(async () => {
    this.channel.emit('close');
    this.emit('close');
  });
  /** Simulate the broker going away: channel and connection both close. */
  drop(): void {
    this.channel.emit('close');
    this.emit('close');
  }
}

const brokerDown = () => Promise.reject(new Error('ECONNREFUSED'));

function makeConsumer(
  reconnect: Partial<AmqpConfig['reconnect']> = {},
): AmqpConsumer {
  return new AmqpConsumer(
    {
      url: 'amqp://guest:guest@localhost',
      exchange: 'tradex.prices',
      exchangeType: 'topic',
      reconnect: { maxAttempts: 10, intervalMs: 1000, ...reconnect },
    },
    silent,
  );
}

// The options price-consumer.service.ts subscribes with.
const PRICE_OPTIONS = {
  durable: false,
  autoDelete: true,
  exclusive: false,
  prefetch: 100,
  noAck: true,
};

beforeEach(() => {
  jest.useFakeTimers();
  jest.spyOn(Math, 'random').mockReturnValue(1); // jitter off: delay = full exponential step
  connectMock.mockReset();
});

afterEach(() => {
  jest.useRealTimers();
  jest.restoreAllMocks();
});

describe('AmqpConsumer reconnection', () => {
  it('keeps retrying while the broker is down and restores the subscription with its original options', async () => {
    const first = new FakeConnection();
    const second = new FakeConnection();
    connectMock
      .mockResolvedValueOnce(first)
      .mockImplementationOnce(brokerDown)
      .mockImplementationOnce(brokerDown)
      .mockImplementationOnce(brokerDown)
      .mockResolvedValueOnce(second);

    const consumer = makeConsumer();
    await consumer.connect();
    await consumer.subscribe(
      'ws-gateway.ws-gateway-1',
      ['price.#'],
      jest.fn(),
      PRICE_OPTIONS,
    );

    first.drop();
    await jest.advanceTimersByTimeAsync(1000 + 2000 + 4000 + 8000);

    // Before the fix the client stopped after the first failed attempt.
    expect(connectMock).toHaveBeenCalledTimes(5);
    expect(consumer.isConnected()).toBe(true);

    // Before the fix the resubscribe fell back to durable/non-auto-delete.
    expect(second.channel.assertQueue).toHaveBeenCalledWith(
      'ws-gateway.ws-gateway-1',
      {
        durable: false,
        autoDelete: true,
        exclusive: false,
      },
    );
    expect(second.channel.prefetch).toHaveBeenCalledWith(100);
    expect(second.channel.bindQueue).toHaveBeenCalledWith(
      'ws-gateway.ws-gateway-1',
      'tradex.prices',
      'price.#',
    );
    expect(second.channel.consume).toHaveBeenCalledWith(
      'ws-gateway.ws-gateway-1',
      expect.any(Function),
      {
        noAck: true,
      },
    );

    await consumer.close();
  });

  it('still reconnects when closing the stale connection never settles', async () => {
    // During a broker shutdown the channel closes first, and close() on the
    // connection that is going down with it can hang. Found against a real
    // RabbitMQ: awaiting it meant the retry was never scheduled.
    const first = new FakeConnection();
    first.close.mockImplementation(() => new Promise(() => undefined));
    const second = new FakeConnection();
    connectMock.mockResolvedValueOnce(first).mockResolvedValueOnce(second);

    const consumer = makeConsumer();
    await consumer.connect();
    await consumer.subscribe('q', ['price.#'], jest.fn(), PRICE_OPTIONS);

    first.channel.emit('close');
    await jest.advanceTimersByTimeAsync(1000);

    expect(connectMock).toHaveBeenCalledTimes(2);
    expect(consumer.isConnected()).toBe(true);

    await consumer.close();
  });

  it('backs off exponentially up to maxIntervalMs', async () => {
    const first = new FakeConnection();
    connectMock.mockResolvedValueOnce(first).mockImplementation(brokerDown);

    const consumer = makeConsumer({
      maxAttempts: 6,
      intervalMs: 1000,
      maxIntervalMs: 5000,
    });
    await consumer.connect();
    first.drop();

    const expected = [1000, 2000, 4000, 5000, 5000, 5000];
    for (const [i, delay] of expected.entries()) {
      await jest.advanceTimersByTimeAsync(delay - 1);
      expect(connectMock).toHaveBeenCalledTimes(1 + i); // not yet
      await jest.advanceTimersByTimeAsync(1);
      expect(connectMock).toHaveBeenCalledTimes(2 + i);
    }

    await consumer.close();
  });

  it('gives up after maxAttempts and calls onGiveUp exactly once', async () => {
    const first = new FakeConnection();
    connectMock.mockResolvedValueOnce(first).mockImplementation(brokerDown);
    const onGiveUp = jest.fn();

    const consumer = makeConsumer({
      maxAttempts: 3,
      intervalMs: 100,
      onGiveUp,
    });
    await consumer.connect();
    first.drop();
    await jest.advanceTimersByTimeAsync(60_000);

    expect(connectMock).toHaveBeenCalledTimes(1 + 3);
    expect(onGiveUp).toHaveBeenCalledTimes(1);
    expect(onGiveUp).toHaveBeenCalledWith(3);
    expect(consumer.getState()).toBe('disconnected');
  });

  it('reconnects when only the channel closes', async () => {
    const first = new FakeConnection();
    const second = new FakeConnection();
    connectMock.mockResolvedValueOnce(first).mockResolvedValueOnce(second);

    const consumer = makeConsumer();
    await consumer.connect();
    await consumer.subscribe('q', ['price.#'], jest.fn(), PRICE_OPTIONS);

    first.channel.emit('close'); // e.g. PRECONDITION_FAILED; the connection itself stays up
    await jest.advanceTimersByTimeAsync(1000);

    expect(first.close).toHaveBeenCalled(); // stale connection is not leaked
    expect(connectMock).toHaveBeenCalledTimes(2);
    expect(second.channel.consume).toHaveBeenCalledTimes(1);
    expect(consumer.isConnected()).toBe(true);

    await consumer.close();
  });

  it('retries the whole reconnect when restoring a subscription fails', async () => {
    const first = new FakeConnection();
    const second = new FakeConnection();
    const third = new FakeConnection();
    second.channel.assertQueue.mockRejectedValueOnce(
      new Error('PRECONDITION_FAILED'),
    );
    connectMock
      .mockResolvedValueOnce(first)
      .mockResolvedValueOnce(second)
      .mockResolvedValueOnce(third);

    const consumer = makeConsumer();
    await consumer.connect();
    await consumer.subscribe('q', ['price.#'], jest.fn(), PRICE_OPTIONS);

    first.drop();
    await jest.advanceTimersByTimeAsync(1000); // attempt 1: connects, resubscribe fails
    expect(second.close).toHaveBeenCalled();
    expect(consumer.isConnected()).toBe(false);

    await jest.advanceTimersByTimeAsync(2000); // attempt 2: backoff was not reset
    expect(third.channel.consume).toHaveBeenCalledTimes(1);
    expect(consumer.isConnected()).toBe(true);

    await consumer.close();
  });

  it('does not reconnect after close()', async () => {
    const first = new FakeConnection();
    connectMock.mockResolvedValueOnce(first).mockImplementation(brokerDown);

    const consumer = makeConsumer();
    await consumer.connect();
    first.drop();
    await consumer.close(); // during the backoff wait
    await jest.advanceTimersByTimeAsync(60_000);

    expect(connectMock).toHaveBeenCalledTimes(1);
    expect(consumer.getState()).toBe('disconnected');
  });

  it('does not reconnect on an intentional close', async () => {
    const first = new FakeConnection();
    connectMock.mockResolvedValueOnce(first);

    const consumer = makeConsumer();
    await consumer.connect();
    await consumer.close();
    await jest.advanceTimersByTimeAsync(60_000);

    expect(connectMock).toHaveBeenCalledTimes(1);
  });
});

describe('AmqpConsumer subscribe', () => {
  it('rejects a second subscribe to the same queue instead of adding a competing consumer', async () => {
    // Two consumers on one queue split its messages round-robin, and the
    // subscription map can only restore one of them after a reconnect.
    const conn = new FakeConnection();
    connectMock.mockResolvedValueOnce(conn);

    const consumer = makeConsumer();
    await consumer.connect();
    await consumer.subscribe(
      'ws-gateway.ws-gateway-1',
      ['price.#'],
      jest.fn(),
      PRICE_OPTIONS,
    );

    await expect(
      consumer.subscribe(
        'ws-gateway.ws-gateway-1',
        ['price.#'],
        jest.fn(),
        PRICE_OPTIONS,
      ),
    ).rejects.toThrow(/already subscribed/i);
    expect(conn.channel.consume).toHaveBeenCalledTimes(1);

    await consumer.close();
  });
});
