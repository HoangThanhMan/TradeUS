import { ConfigService } from '@nestjs/config';
import { Server } from 'socket.io';
import { AlertGateway } from './alert.gateway';
import {
  AlertConsumerService,
  AlertEvent,
} from '../rabbitmq/alert-consumer.service';

describe('AlertGateway', () => {
  // The namespace has no login: whatever is emitted here is public.
  it('tells clients that an email went out, but not to whom', () => {
    let deliver: (event: AlertEvent) => void = () => undefined;
    const consumer = {
      onAlert: (handler: typeof deliver) => {
        deliver = handler;
        return () => undefined;
      },
    } as unknown as AlertConsumerService;
    const emit = jest.fn();
    const server = { to: () => ({ emit }) } as unknown as Server;
    const gateway = new AlertGateway(new ConfigService({}), consumer);
    gateway.server = server;
    gateway.afterInit(server);

    deliver({
      event: 'alert.email.status',
      routingKey: 'alert.email.status',
      data: {
        type: 'email_status',
        to: 'someone@example.com',
        subject: '[TradeUS] BTCUSDT',
        status: 'sent',
      },
      timestamp: '2026-12-25T10:00:00Z',
      source: 'email-service',
      receivedAt: 0,
    });

    const [event, payload] = emit.mock.calls[0] as [string, { data: object }];
    expect(event).toBe('alert:email_status');
    expect(payload.data).toEqual({
      type: 'email_status',
      subject: '[TradeUS] BTCUSDT',
      status: 'sent',
    });
    expect(JSON.stringify(payload)).not.toContain('someone@example.com');
  });
});
