import { Controller, Get, Query, UseGuards } from '@nestjs/common';
import { ProxyService, ServiceName } from '../proxy.service';
import { JwtAuthGuard, Public } from '@tradeus/auth-shared';

/**
 * Proxy controller for Prediction Service APIs
 * Routes: /predictions/*
 * 
 * Flow:
 * Frontend -> API Gateway -> Prediction Service, which gets its prices from
 * collector-price via RabbitMQ
 */

@Controller('predictions')
@UseGuards(JwtAuthGuard)
export class PredictionProxyController {
  constructor(private readonly proxyService: ProxyService) {}

  /**
   * How likely the next candle closes higher than the last one
   * @param symbol Trading pair; the model knows BTCUSDT only
   * @param interval Time interval; the model knows 1h only
   */
  @Get('predict')
  async getPrediction(
    @Query('symbol') symbol?: string,
    @Query('interval') interval?: string,
  ) {
    return this.proxyService.forward(ServiceName.PREDICTION, {
      method: 'GET',
      path: '/predictions/predict',
      query: { symbol, interval },
    });
  }

  /**
   * Get status of price data buffers
   * Shows how much historical data is available for predictions
   */
  @Get('buffer-status')
  async getBufferStatus() {
    return this.proxyService.forward(ServiceName.PREDICTION, {
      method: 'GET',
      path: '/predictions/buffer-status',
    });
  }

  /**
   * Get information about the loaded ML model
   */
  @Get('model-info')
  async getModelInfo() {
    return this.proxyService.forward(ServiceName.PREDICTION, {
      method: 'GET',
      path: '/predictions/model-info',
    });
  }

  /**
   * Get list of symbols with available data for prediction
   */
  @Get('symbols')
  async getAvailableSymbols() {
    return this.proxyService.forward(ServiceName.PREDICTION, {
      method: 'GET',
      path: '/predictions/symbols',
    });
  }

  /**
   * Health check for prediction service
   * Public endpoint - no authentication required
   */
  @Public()
  @Get('health')
  async healthCheck() {
    return this.proxyService.forward(ServiceName.PREDICTION, {
      method: 'GET',
      path: '/health',
    });
  }
}
