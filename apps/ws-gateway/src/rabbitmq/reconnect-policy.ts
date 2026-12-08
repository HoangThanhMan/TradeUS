import { Logger } from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import { AmqpConfig } from '@tradeus/amqp-client';

/**
 * Reconnect settings shared by every RabbitMQ consumer in the gateway.
 *
 * The client retries with exponential backoff (intervalMs doubling up to
 * maxIntervalMs). If the broker stays unreachable for maxAttempts consecutive
 * attempts, the process exits: a gateway that cannot consume would otherwise
 * keep its Socket.IO clients connected while sending them nothing, and the
 * container's restart policy is a cleaner recovery than a half-alive process.
 */
export function reconnectPolicy(
  configService: ConfigService,
  logger: Logger,
  label: string,
): AmqpConfig['reconnect'] {
  return {
    maxAttempts: configService.get<number>('reconnect.maxAttempts', 30),
    intervalMs: configService.get<number>('reconnect.intervalMs', 1000),
    maxIntervalMs: configService.get<number>('reconnect.maxIntervalMs', 10000),
    onGiveUp: (attempts) => {
      logger.error(
        `${label}: RabbitMQ unreachable after ${attempts} attempts, exiting so the container restarts`,
      );
      process.exit(1);
    },
  };
}
