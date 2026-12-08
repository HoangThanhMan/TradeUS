import { Controller, Get, ServiceUnavailableException } from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import { RabbitMQService } from '../rabbitmq/rabbitmq.service';
import { SentimentConsumerService } from '../rabbitmq/sentiment-consumer.service';
import { AlertConsumerService } from '../rabbitmq/alert-consumer.service';
import { BinanceHistoricalService } from '../services/binance-historical.service';

@Controller('health')
export class HealthController {
  private readonly instanceId: string;
  private readonly startedAt: number;

  constructor(
    private readonly configService: ConfigService,
    private readonly prices: RabbitMQService,
    private readonly sentiment: SentimentConsumerService,
    private readonly alerts: AlertConsumerService,
    private readonly historical: BinanceHistoricalService,
  ) {
    this.instanceId = this.configService.get<string>(
      'instanceId',
      'ws-gateway-1',
    );
    this.startedAt = Date.now();
  }

  /** State of each RabbitMQ consumer this gateway depends on. */
  private broker() {
    return {
      prices: this.prices.getBrokerState(),
      sentiment: this.sentiment.getBrokerState(),
      alerts: this.alerts.getBrokerState(),
    };
  }

  /** Liveness: the process is up. Reports broker state but never fails on it. */
  @Get()
  health() {
    return {
      status: 'ok',
      instanceId: this.instanceId,
      uptime: Date.now() - this.startedAt,
      rabbitmq: this.broker(),
      // Binance REST calls vs. snapshots served from cache or a shared request.
      historical: this.historical.getStats(),
      timestamp: Date.now(),
    };
  }

  /**
   * Readiness: 503 unless every consumer is connected. A gateway that lost the
   * broker still accepts Socket.IO clients but has nothing to send them, so it
   * must not report itself ready.
   */
  @Get('ready')
  ready() {
    const rabbitmq = this.broker();
    const body = {
      instanceId: this.instanceId,
      rabbitmq,
      timestamp: Date.now(),
    };

    if (Object.values(rabbitmq).some((state) => state !== 'connected')) {
      throw new ServiceUnavailableException({ status: 'not_ready', ...body });
    }
    return { status: 'ready', ...body };
  }

  @Get('live')
  live() {
    return {
      status: 'live',
      instanceId: this.instanceId,
      timestamp: Date.now(),
    };
  }
}
