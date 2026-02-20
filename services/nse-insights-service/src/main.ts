import 'reflect-metadata';
import { NestFactory } from '@nestjs/core';
import { AppModule } from './app.module';

async function bootstrap() {
  const app = await NestFactory.create(AppModule, { cors: true });
  const port = Number(process.env.PORT || 8088);
  await app.listen(port, '0.0.0.0');
  console.log(`nse-insights-service listening on :${port}`);
}

bootstrap();
