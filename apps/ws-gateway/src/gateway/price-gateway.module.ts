import { Module } from '@nestjs/common';
import { PriceGateway } from './price.gateway';
import { RabbitMQModule } from '../rabbitmq/rabbitmq.module';
import { BinanceHistoricalService } from '../services/binance-historical.service';

@Module({
  // PriceConsumerService comes from RabbitMQModule. Do not list it in
  // `providers` here: that creates a second instance, a second consumer on the
  // same queue, and RabbitMQ then hands half the price updates to the copy that
  // has no handlers (see price-gateway.module.spec.ts).
  imports: [RabbitMQModule],
  providers: [PriceGateway, BinanceHistoricalService],
  exports: [PriceGateway, BinanceHistoricalService],
})
export class PriceGatewayModule {}
