import { Module } from '@nestjs/common';
import { HealthController } from './health.controller';
import { SentimentGatewayModule } from '../gateway/sentiment-gateway.module';
import { AlertGatewayModule } from '../gateway/alert-gateway.module';
import { PriceGatewayModule } from '../gateway/price-gateway.module';

@Module({
  // RabbitMQService comes from the global RabbitMQModule; the consumers and
  // the historical-data cache are exported by their gateway modules.
  imports: [SentimentGatewayModule, AlertGatewayModule, PriceGatewayModule],
  controllers: [HealthController],
})
export class HealthModule {}
