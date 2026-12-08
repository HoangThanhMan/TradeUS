import { Test } from '@nestjs/testing';
import { ConfigModule } from '@nestjs/config';
import configuration from '../config/configuration';
import { RabbitMQModule } from '../rabbitmq/rabbitmq.module';
import { PriceConsumerService } from '../rabbitmq/price-consumer.service';
import { PriceGatewayModule } from './price-gateway.module';
import { PriceGateway } from './price.gateway';

describe('PriceGatewayModule wiring', () => {
  // PriceGatewayModule used to re-declare PriceConsumerService, so Nest built a
  // second instance. Both subscribed to the gateway's price queue; RabbitMQ
  // round-robined between them and the one with no handlers dropped half the
  // price updates. compile() does not run onModuleInit, so no broker is needed.
  it('has exactly one PriceConsumerService, and it is the one PriceGateway uses', async () => {
    const moduleRef = await Test.createTestingModule({
      imports: [
        ConfigModule.forRoot({ isGlobal: true, load: [configuration] }),
        RabbitMQModule,
        PriceGatewayModule,
      ],
    }).compile();

    const consumers = moduleRef.get(PriceConsumerService, {
      strict: false,
      each: true,
    });
    expect(consumers).toHaveLength(1);

    const gateway = moduleRef.get(PriceGateway, { strict: false });
    expect(
      (gateway as unknown as { priceConsumerService: unknown })
        .priceConsumerService,
    ).toBe(consumers[0]);

    await moduleRef.close();
  });
});
