import { ConfigService } from '@nestjs/config';
import { Server, Socket } from 'socket.io';
import { PriceGateway } from './price.gateway';
import { PriceConsumerService } from '../rabbitmq/price-consumer.service';
import { BinanceHistoricalService } from '../services/binance-historical.service';

function makeGateway() {
  const config = new ConfigService({
    instanceId: 'ws-gateway-1',
    stats: { broadcastIntervalMs: 1000 },
  });
  const gateway = new PriceGateway(
    config,
    {} as PriceConsumerService,
    {} as BinanceHistoricalService,
  );
  const server = { emit: jest.fn() };
  gateway.server = server as unknown as Server;
  return { gateway, server };
}

function fakeClient(i: number): Socket {
  return {
    id: `client-${i}`,
    handshake: { address: '127.0.0.1' },
    emit: jest.fn(),
    leave: jest.fn(),
  } as unknown as Socket;
}

const statsCalls = (server: { emit: jest.Mock }) =>
  server.emit.mock.calls.filter(([event]) => event === 'stats');

describe('PriceGateway stats broadcast', () => {
  beforeEach(() => jest.useFakeTimers());
  afterEach(() => jest.useRealTimers());

  // `stats` goes to every client. It used to be sent on every connect and
  // disconnect, so N clients reconnecting at once cost ~N²/2 packets: in the
  // capacity test, going from 4,000 to 8,000 clients pinned the gateway's CPU
  // for 12.6 minutes and 891 connections timed out.
  it('sends one stats broadcast for a burst of connections, with the final count', async () => {
    const { gateway, server } = makeGateway();
    const clients = Array.from({ length: 1000 }, (_, i) => fakeClient(i));

    for (const c of clients) gateway.handleConnection(c);
    expect(statsCalls(server)).toHaveLength(0);

    await jest.advanceTimersByTimeAsync(1000);
    expect(statsCalls(server)).toHaveLength(1);
    expect(statsCalls(server)[0][1]).toMatchObject({ connectedClients: 1000 });

    for (const c of clients.slice(0, 400)) gateway.handleDisconnect(c);
    await jest.advanceTimersByTimeAsync(1000);
    expect(statsCalls(server)).toHaveLength(2);
    expect(statsCalls(server)[1][1]).toMatchObject({ connectedClients: 600 });

    gateway.onModuleDestroy();
  });

  it('does not broadcast after shutdown', async () => {
    const { gateway, server } = makeGateway();
    gateway.handleConnection(fakeClient(1));
    gateway.onModuleDestroy();

    await jest.advanceTimersByTimeAsync(5000);
    expect(statsCalls(server)).toHaveLength(0);
  });
});
