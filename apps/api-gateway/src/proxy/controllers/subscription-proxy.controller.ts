import {
  Controller,
  Get,
  Post,
  Delete,
  Param,
  Body,
  Query,
  UseGuards,
  ForbiddenException,
} from '@nestjs/common';
import { ProxyService, ServiceName } from '../proxy.service';
import { CurrentUser, JwtAuthGuard, Roles } from '@tradeus/auth-shared';
import { UserRole } from '@tradeus/shared-types';
import type { IJwtPayload } from '@tradeus/shared-types';

/**
 * The user the token belongs to. An id in the request proves nothing, so it may only
 * repeat that one.
 */
function ownId(user: IJwtPayload, requested?: string): string {
  if (requested && requested !== user.userId) {
    throw new ForbiddenException('These subscriptions belong to another user');
  }
  return user.userId;
}

/**
 * Proxy controller for Symbol Subscription Service
 * Routes: /subscriptions/*
 */
@Controller('subscriptions')
@UseGuards(JwtAuthGuard)
export class SubscriptionProxyController {
  constructor(private readonly proxyService: ProxyService) {}

  @Post()
  async subscribe(
    @CurrentUser() user: IJwtPayload,
    @Body() body: { user_id?: string; symbol: string },
  ) {
    return this.proxyService.forward(ServiceName.SUBSCRIPTION, {
      method: 'POST',
      path: '/api/subscriptions/',
      data: { user_id: ownId(user, body.user_id), symbol: body.symbol },
    });
  }

  @Delete()
  async unsubscribe(
    @CurrentUser() user: IJwtPayload,
    @Query('user_id') userId: string,
    @Query('symbol') symbol: string,
  ) {
    return this.proxyService.forward(ServiceName.SUBSCRIPTION, {
      method: 'DELETE',
      path: '/api/subscriptions/',
      query: { user_id: ownId(user, userId), symbol },
    });
  }

  @Get('user/:userId')
  async getUserSubscriptions(
    @CurrentUser() user: IJwtPayload,
    @Param('userId') userId: string,
  ) {
    return this.proxyService.forward(ServiceName.SUBSCRIPTION, {
      method: 'GET',
      path: `/api/subscriptions/user/${ownId(user, userId)}`,
    });
  }

  @Get('symbol/:symbol/subscribers')
  @Roles(UserRole.ADMIN)
  async getSymbolSubscribers(@Param('symbol') symbol: string) {
    return this.proxyService.forward(ServiceName.SUBSCRIPTION, {
      method: 'GET',
      path: `/api/subscriptions/symbol/${encodeURIComponent(symbol)}/subscribers`,
    });
  }

  @Get('check')
  async checkSubscription(
    @CurrentUser() user: IJwtPayload,
    @Query('user_id') userId: string,
    @Query('symbol') symbol: string,
  ) {
    return this.proxyService.forward(ServiceName.SUBSCRIPTION, {
      method: 'GET',
      path: '/api/subscriptions/check',
      query: { user_id: ownId(user, userId), symbol },
    });
  }
}
