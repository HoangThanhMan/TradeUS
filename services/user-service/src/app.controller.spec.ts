import { Test, TestingModule } from '@nestjs/testing';
import { AppController } from './app.controller';

describe('AppController', () => {
  let appController: AppController;

  beforeEach(async () => {
    const app: TestingModule = await Test.createTestingModule({
      controllers: [AppController],
    }).compile();

    appController = app.get<AppController>(AppController);
  });

  describe('health', () => {
    it('reports ok with the service name and an ISO timestamp', () => {
      const body = appController.health();
      expect(body.status).toBe('ok');
      expect(body.service).toBe('user-service');
      expect(new Date(body.timestamp).toISOString()).toBe(body.timestamp);
    });
  });
});
