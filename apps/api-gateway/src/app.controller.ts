import { Controller, Get } from '@nestjs/common';
import { Public } from '@tradex/auth-shared';

@Controller()
export class AppController {
  @Public()
  @Get('health')
  health() {
    return {
      status: 'ok',
      service: 'api-gateway',
      timestamp: new Date().toISOString(),
    };
  }
}
