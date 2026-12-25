import { INestApplication, Type } from '@nestjs/common';
import { APP_GUARD } from '@nestjs/core';
import { Test } from '@nestjs/testing';
import {
  AuthSharedModule,
  JwtAuthGuard,
  JwtService,
  RolesGuard,
} from '@tradeus/auth-shared';
import { UserRole } from '@tradeus/shared-types';
import type { Server } from 'http';
import request from 'supertest';
import { ProxyService, ServiceName } from '../proxy.service';
import { PredictionProxyController } from './prediction-proxy.controller';
import {
  CollectorProxyController,
  SentimentProxyController,
} from './sentiment-proxy.controller';
import { SubscriptionProxyController } from './subscription-proxy.controller';

// The services behind the gateway check nobody, so these rules are the only ones.
describe('who may call what', () => {
  let app: INestApplication<Server>;
  const forward = jest.fn();
  const tokens = {} as Record<UserRole, string>;

  beforeAll(async () => {
    const guard = (useExisting: Type) => ({ provide: APP_GUARD, useExisting });
    const module = await Test.createTestingModule({
      imports: [AuthSharedModule.forRoot({ jwtSecret: 'a-secret-for-tests' })],
      controllers: [
        SentimentProxyController,
        CollectorProxyController,
        PredictionProxyController,
        SubscriptionProxyController,
      ],
      providers: [
        { provide: ProxyService, useValue: { forward } },
        guard(JwtAuthGuard),
        guard(RolesGuard),
      ],
    }).compile();
    app = module.createNestApplication();
    await app.init();

    for (const role of Object.values(UserRole)) {
      tokens[role] = module.get(JwtService).generateAccessToken({
        userId: `${role}-1`,
        email: `${role}@example.com`,
        role,
      });
    }
  });

  beforeEach(() => forward.mockReset().mockResolvedValue({}));
  afterAll(() => app.close());

  const call = (
    role: UserRole,
    method: 'get' | 'post' | 'delete',
    path: string,
    body?: object,
  ) =>
    request(app.getHttpServer())
      [method](path)
      .set('Authorization', `Bearer ${tokens[role]}`)
      .send(body);

  it.each([
    ['post', '/sentiments/analyze'],
    ['post', '/sentiments/batch'],
    ['post', '/collect/reddit'],
    ['post', '/collect/yahoo'],
    ['post', '/collect/all'],
    ['post', '/collect/analyze-pending'],
    ['post', '/predictions/update-sentiment?symbol=BTCUSDT&sentiment=-1'],
    ['get', '/subscriptions/symbol/BTCUSDT/subscribers'],
  ] as const)('keeps %s %s for admins', async (method, path) => {
    await call(UserRole.USER, method, path).expect(403);
    await call(UserRole.VIP, method, path).expect(403);
    expect(forward).not.toHaveBeenCalled();

    const response = await call(UserRole.ADMIN, method, path);

    expect(response.status).toBeLessThan(300);
    expect(forward).toHaveBeenCalledTimes(1);
  });

  it.each([
    '/sentiments',
    '/sentiments/negative/today',
    '/sentiments/symbol/BTCUSDT',
    '/sentiments/symbol/BTCUSDT/average',
    '/predictions/predict?symbol=BTCUSDT',
  ])('lets every user read %s', async (path) => {
    await call(UserRole.USER, 'get', path).expect(200);
  });

  it.each([
    ['post', '/subscriptions', { user_id: 'user-2', symbol: 'BTCUSDT' }],
    ['delete', '/subscriptions?user_id=user-2&symbol=BTCUSDT', undefined],
    ['get', '/subscriptions/check?user_id=user-2&symbol=BTCUSDT', undefined],
    ['get', '/subscriptions/user/user-2', undefined],
  ] as const)('refuses %s %s for somebody else', async (method, path, body) => {
    await call(UserRole.USER, method, path, body).expect(403);
    expect(forward).not.toHaveBeenCalled();
  });

  it.each([
    ['post', '/subscriptions', { user_id: 'user-1', symbol: 'BTCUSDT' }],
    ['delete', '/subscriptions?user_id=user-1&symbol=BTCUSDT', undefined],
    ['get', '/subscriptions/check?user_id=user-1&symbol=BTCUSDT', undefined],
    ['get', '/subscriptions/user/user-1', undefined],
  ] as const)('allows %s %s for oneself', async (method, path, body) => {
    const response = await call(UserRole.USER, method, path, body);

    expect(response.status).toBeLessThan(300);
    expect(JSON.stringify(forward.mock.calls[0])).toContain('user-1');
  });

  it('takes the user from the token when the request names none', async () => {
    await call(UserRole.USER, 'post', '/subscriptions', { symbol: 'BTCUSDT' });

    expect(forward).toHaveBeenCalledWith(
      ServiceName.SUBSCRIPTION,
      expect.objectContaining({
        data: { user_id: 'user-1', symbol: 'BTCUSDT' },
      }),
    );
  });

  it('keeps a symbol inside its path', async () => {
    const path = '/sentiments/symbol/..%2F..%2Fcollect%2Fpending';

    await call(UserRole.USER, 'get', path);

    expect(forward).toHaveBeenCalledWith(
      ServiceName.SENTIMENT,
      expect.objectContaining({ path }),
    );
  });

  it('asks for the collection status where the service offers it', async () => {
    await call(UserRole.ADMIN, 'get', '/collect/stats').expect(200);

    expect(forward).toHaveBeenCalledWith(
      ServiceName.SENTIMENT,
      expect.objectContaining({ path: '/collect/status' }),
    );
  });
});
