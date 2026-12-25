import { HttpException, Logger } from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import { HttpService } from '@nestjs/axios';
import { AxiosError, AxiosResponse } from 'axios';
import { throwError } from 'rxjs';
import { ProxyService, ServiceName } from './proxy.service';

describe('ProxyService error messages', () => {
  beforeEach(() => {
    jest.spyOn(Logger.prototype, 'error').mockImplementation();
  });

  const forwardError = async (status: number, data: unknown) => {
    const error = new AxiosError(
      `Request failed with status code ${status}`,
      'ERR_BAD_REQUEST',
      undefined,
      undefined,
      { status, data } as AxiosResponse,
    );
    const proxy = new ProxyService(
      { request: () => throwError(() => error) } as unknown as HttpService,
      { get: () => 'http://upstream' } as unknown as ConfigService,
    );

    const thrown: unknown = await proxy
      .forward(ServiceName.PREDICTION, { method: 'GET', path: '/x' })
      .catch((e: unknown) => e);
    expect(thrown).toBeInstanceOf(HttpException);
    const exception = thrown as HttpException;
    return {
      status: exception.getStatus(),
      message: (exception.getResponse() as { message: string }).message,
    };
  };

  it('keeps the message of a NestJS service', async () => {
    expect(await forwardError(409, { message: 'Email taken' })).toEqual({
      status: 409,
      message: 'Email taken',
    });
  });

  it('keeps a FastAPI string detail', async () => {
    const detail = 'Model was trained on BTCUSDT 1h only';
    expect(await forwardError(422, { detail })).toEqual({
      status: 422,
      message: detail,
    });
  });

  it('keeps the message inside a FastAPI object detail', async () => {
    const detail = { error: 'Insufficient data', message: 'Need 150 candles' };
    expect(await forwardError(400, { detail })).toEqual({
      status: 400,
      message: 'Need 150 candles',
    });
  });

  it('falls back to the transport message for a validation error list', async () => {
    const result = await forwardError(422, { detail: [{ msg: 'bad' }] });
    expect(result.message).toBe('Request failed with status code 422');
  });
});
