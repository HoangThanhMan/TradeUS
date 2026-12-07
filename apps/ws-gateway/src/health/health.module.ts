import { Module } from '@nestjs/common';
import { HealthController } from './health.controller';
import { SentimentGatewayModule } from '../gateway/sentiment-gateway.module';
import { AlertGatewayModule } from '../gateway/alert-gateway.module';

@Module({
  // RabbitMQService comes from the global RabbitMQModule; the sentiment and
  // alert consumers are exported by their gateway modules.
  imports: [SentimentGatewayModule, AlertGatewayModule],
  controllers: [HealthController],
})
export class HealthModule {}
