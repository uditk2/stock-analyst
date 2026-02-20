import {
  Controller,
  Get,
  Param,
  Query,
  Res,
} from '@nestjs/common';
import { Response } from 'express';
import { InsightsService } from './insights.service';

@Controller()
export class InsightsController {
  constructor(private readonly insightsService: InsightsService) {}

  @Get('/health')
  health() {
    return this.insightsService.health();
  }

  @Get('/api/runs/latest')
  latestRun() {
    return this.insightsService.getLatestRun();
  }

  @Get('/api/impacting-today')
  impactingToday(@Query('search') search?: string) {
    return this.insightsService.getImpactingToday(search);
  }

  @Get('/api/stocks')
  listStocks(@Query('search') search?: string) {
    return this.insightsService.listStocks(search);
  }

  @Get('/api/stocks/:symbol')
  stock(@Param('symbol') symbol: string, @Query('runId') runId?: string) {
    return this.insightsService.getStock(symbol, runId);
  }

  @Get('/api/stocks/:symbol/news')
  stockNews(@Param('symbol') symbol: string, @Query('runId') runId?: string) {
    return this.insightsService.getStockNews(symbol, runId);
  }

  @Get('/api/stocks/:symbol/chart')
  stockChart(
    @Param('symbol') symbol: string,
    @Query('runId') runId: string | undefined,
    @Res() res: Response,
  ) {
    const chartPath = this.insightsService.getChartPath(symbol, runId);
    return res.sendFile(chartPath);
  }
}
