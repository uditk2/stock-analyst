import { Module } from '@nestjs/common';
import { ServeStaticModule } from '@nestjs/serve-static';
import { join } from 'path';
import { InsightsController } from './insights/insights.controller';
import { InsightsService } from './insights/insights.service';

@Module({
  imports: [
    ServeStaticModule.forRoot({
      rootPath: join(process.cwd(), 'static'),
      exclude: ['/api*', '/health'],
    }),
  ],
  controllers: [InsightsController],
  providers: [InsightsService],
})
export class AppModule {}
