import { Module } from '@nestjs/common';
import { ConfigModule, ConfigService } from '@nestjs/config';
import { MongooseModule } from '@nestjs/mongoose';
import { AppController } from './app.controller';
import { UsersModule } from './users/users.module';
import { AdminModule } from './admin/admin.module';
import { AuthSharedModule } from '@tradeus/auth-shared';
import { validateEnv } from './config/env.validation';

@Module({
  imports: [
    ConfigModule.forRoot({
      isGlobal: true,
      envFilePath: ['.env.local', '.env'],
      validate: validateEnv,
    }),
    MongooseModule.forRootAsync({
      imports: [ConfigModule],
      useFactory: async (configService: ConfigService) => ({
        uri:
          configService.get<string>('MONGODB_URI') ||
          'mongodb://localhost:27017/tradex',
      }),
      inject: [ConfigService],
    }),
    AuthSharedModule.forRoot({
      // Read after ConfigModule.forRoot above has loaded .env and run
      // validateEnv, so the value is present here.
      jwtSecret: process.env.JWT_SECRET as string,
      jwtAccessExpiry: process.env.JWT_ACCESS_EXPIRY || '15m',
      jwtRefreshExpiry: process.env.JWT_REFRESH_EXPIRY || '7d',
    }),
    UsersModule,
    AdminModule,
  ],
  controllers: [AppController],
})
export class AppModule {}
