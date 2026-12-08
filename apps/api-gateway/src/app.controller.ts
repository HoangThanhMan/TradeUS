import { Controller, Get } from '@nestjs/common';
import { Public } from '@tradeus/auth-shared';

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
