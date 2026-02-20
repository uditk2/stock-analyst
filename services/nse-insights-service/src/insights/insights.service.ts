import { Injectable, NotFoundException } from '@nestjs/common';
import * as fs from 'fs';
import { basename, join } from 'path';
import { ImpactSummary, ReportData, TechnicalSummary } from './insights.types';

const DEFAULT_RUNS_DIR =
  '/home/azureuser/capabilities/agent-framework/agents/nse-technical-analyst/runs';

interface LoadedReport {
  runId: string;
  runDir: string;
  data: ReportData;
}

@Injectable()
export class InsightsService {
  private readonly runsDir = process.env.RUNS_DIR || DEFAULT_RUNS_DIR;

  health() {
    return {
      ok: true,
      service: 'nse-insights-service',
      runsDir: this.runsDir,
      nowUtc: new Date().toISOString(),
    };
  }

  getLatestRun() {
    const report = this.loadReport();
    return {
      runId: report.runId,
      generatedAtUtc: report.data.generated_at_utc || null,
      digestRun: report.data.digest_run || null,
      impactedSymbols: report.data.impacted_symbols || 0,
      analyzedSymbols: report.data.analyzed_symbols || [],
    };
  }

  getImpactingToday(search?: string) {
    const report = this.loadReport();
    const q = (search || '').trim().toUpperCase();
    const symbols = (report.data.analyzed_symbols || []).filter((s) => (q ? s.includes(q) : true));

    const rows = symbols.map((symbol) => {
      const impact = report.data.impacts?.[symbol];
      const technical = report.data.technicals?.[symbol] || {};
      const closestId = String(technical.closest_pattern_id || '');
      const closest = report.data.pattern_repo?.[closestId];
      return {
        symbol,
        overallSentiment: impact?.overall_sentiment || 'Neutral',
        netScore: impact?.net_score || 0,
        positive: impact?.positive || 0,
        negative: impact?.negative || 0,
        neutral: impact?.neutral || 0,
        rangePositionPct: this.num(technical.range_position_pct),
        monthReturnPct: this.num(technical.month_return_pct),
        actionCall: String(technical.action_call || 'Hold'),
        actionConfidencePct: this.num(technical.action_confidence_pct),
        decisionScore: this.num(technical.decision_score),
        closestPatternId: closestId || null,
        closestPatternName: closest?.name || null,
        closestPatternBias: closest?.bias || null,
        closestPatternScore: this.num(technical.closest_pattern_score),
      };
    });

    return {
      runId: report.runId,
      generatedAtUtc: report.data.generated_at_utc || null,
      count: rows.length,
      symbols: rows,
    };
  }

  listStocks(search?: string) {
    return this.getImpactingToday(search);
  }

  getStock(symbolRaw: string, runId?: string) {
    const report = this.loadReport(runId);
    const symbol = symbolRaw.toUpperCase();

    const impact = report.data.impacts?.[symbol];
    const technical = report.data.technicals?.[symbol];
    if (!impact && !technical) {
      throw new NotFoundException(`Stock ${symbol} not found in run ${report.runId}`);
    }

    const t = (technical || {}) as TechnicalSummary;
    const closestId = String(t.closest_pattern_id || '');
    const closest = report.data.pattern_repo?.[closestId] || null;
    const patternIds = Array.isArray(t.pattern_ids) ? t.pattern_ids : [];
    const scores = (t.pattern_scores || {}) as Record<string, number>;
    const triggeredPatterns = patternIds.map((id) => {
      const p = report.data.pattern_repo?.[id];
      return {
        id,
        name: p?.name || id,
        bias: p?.bias || 'neutral',
        description: p?.description || '',
        score: this.num(scores[id]),
      };
    });

    const reasoning = this.buildReasoning(impact, t, closest?.name || closestId, closest?.bias || 'neutral');

    return {
      runId: report.runId,
      symbol,
      impact: impact || null,
      technical: t,
      indicators: {
        close: this.num(t.close),
        high2Y: this.num(t.high_2y),
        low2Y: this.num(t.low_2y),
        rangePositionPct: this.num(t.range_position_pct),
        monthReturnPct: this.num(t.month_return_pct),
        sma20: this.num(t.sma20),
        sma50: this.num(t.sma50),
        ema20: this.num(t.ema20),
        ema50: this.num(t.ema50),
        rsi14: this.num(t.rsi14),
        msi25: this.num(t.msi25),
        mfi14: this.num(t.mfi14),
        stochK14: this.num(t.stoch_k14),
        macd: this.num(t.macd),
        macdSignal: this.num(t.macd_signal),
        macdHist: this.num(t.macd_hist),
        atr14: this.num(t.atr14),
      },
      news: impact?.events || [],
      patterns: {
        triggered: triggeredPatterns,
        closest: closest
          ? {
              id: closestId,
              name: closest.name,
              bias: closest.bias,
              description: closest.description,
              score: this.num(t.closest_pattern_score),
              scoreMeaning: String(t.closest_pattern_score_meaning || ''),
              context: String(t.closest_pattern_context || ''),
            }
          : {
              id: closestId || null,
              name: closestId || 'N/A',
              bias: 'neutral',
              description: '',
              score: this.num(t.closest_pattern_score),
              scoreMeaning: String(t.closest_pattern_score_meaning || ''),
              context: String(t.closest_pattern_context || ''),
            },
      },
      decision: {
        actionCall: String(t.action_call || 'Hold'),
        confidencePct: this.num(t.action_confidence_pct),
        decisionScore: this.num(t.decision_score),
        components: t.decision_components || {},
      },
      reasoning,
      chartUrl: `/api/stocks/${symbol}/chart?runId=${encodeURIComponent(report.runId)}`,
    };
  }

  getStockNews(symbolRaw: string, runId?: string) {
    const stock = this.getStock(symbolRaw, runId);
    return {
      runId: stock.runId,
      symbol: stock.symbol,
      count: stock.news.length,
      news: stock.news,
    };
  }

  getChartPath(symbolRaw: string, runId?: string): string {
    const report = this.loadReport(runId);
    const symbol = symbolRaw.toUpperCase();
    const t = report.data.technicals?.[symbol] as TechnicalSummary | undefined;
    if (!t) {
      throw new NotFoundException(`Stock ${symbol} not found in run ${report.runId}`);
    }

    const chartPathRaw = String(t.chart_path || '');
    const candidateName = chartPathRaw ? basename(chartPathRaw) : `${symbol}.png`;
    const candidatePath = join(report.runDir, 'charts', candidateName);

    if (!fs.existsSync(candidatePath)) {
      const fallback = join(report.runDir, 'charts', `${symbol}.png`);
      if (!fs.existsSync(fallback)) {
        throw new NotFoundException(`Chart not found for ${symbol} in run ${report.runId}`);
      }
      return fallback;
    }
    return candidatePath;
  }

  private loadReport(runId?: string): LoadedReport {
    const selectedRunId = runId || this.findLatestRunId();
    const runDir = join(this.runsDir, selectedRunId);

    if (!fs.existsSync(runDir)) {
      throw new NotFoundException(`Run directory not found: ${selectedRunId}`);
    }

    const reportPath = join(runDir, 'report_data.json');
    if (!fs.existsSync(reportPath)) {
      throw new NotFoundException(
        `Run ${selectedRunId} is missing report_data.json. Re-run nse-technical-analyst to generate service-ready artifacts.`,
      );
    }

    const data = JSON.parse(fs.readFileSync(reportPath, 'utf-8')) as ReportData;
    return { runId: selectedRunId, runDir, data };
  }

  private findLatestRunId(): string {
    if (!fs.existsSync(this.runsDir)) {
      throw new NotFoundException(`Runs directory not found: ${this.runsDir}`);
    }
    const runs = fs
      .readdirSync(this.runsDir)
      .filter((name) => fs.statSync(join(this.runsDir, name)).isDirectory())
      .sort();

    if (runs.length === 0) {
      throw new NotFoundException('No technical analyst runs found');
    }
    return runs[runs.length - 1];
  }

  private buildReasoning(
    impact?: ImpactSummary,
    technical?: TechnicalSummary,
    closestPatternName?: string,
    closestPatternBias?: string,
  ): string[] {
    const decisionReasoning = Array.isArray(technical?.decision_reasoning)
      ? technical?.decision_reasoning.map((x) => String(x))
      : [];
    if (decisionReasoning.length > 0) {
      return decisionReasoning;
    }

    const reasons: string[] = [];
    if (impact) {
      reasons.push(
        `Event sentiment is ${impact.overall_sentiment} with ${impact.positive} positive, ${impact.negative} negative, and ${impact.neutral} neutral catalysts (net ${impact.net_score}).`,
      );
    }

    const rsi = this.num(technical?.rsi14);
    const rangePos = this.num(technical?.range_position_pct);
    const ema20 = this.num(technical?.ema20);
    const ema50 = this.num(technical?.ema50);
    const close = this.num(technical?.close);

    if (rsi !== null) {
      if (rsi >= 70) reasons.push(`RSI14 at ${rsi} suggests overbought conditions and pullback risk.`);
      else if (rsi <= 30) reasons.push(`RSI14 at ${rsi} suggests oversold conditions and rebound potential.`);
      else reasons.push(`RSI14 at ${rsi} is in a neutral momentum zone.`);
    }

    if (rangePos !== null) {
      if (rangePos >= 85) reasons.push(`Price is near top of 2-year range (${rangePos}%), where resistance risk rises.`);
      else if (rangePos <= 15) reasons.push(`Price is near bottom of 2-year range (${rangePos}%), indicating potential support zone.`);
      else reasons.push(`Price sits mid-range (${rangePos}% of 2-year range), with no extreme positioning.`);
    }

    if (close !== null && ema20 !== null && ema50 !== null) {
      if (close > ema20 && ema20 > ema50) {
        reasons.push(`Trend stack is constructive (Close > EMA20 > EMA50).`);
      } else if (close < ema20 && ema20 < ema50) {
        reasons.push(`Trend stack is weak (Close < EMA20 < EMA50).`);
      } else {
        reasons.push(`EMA structure is mixed, indicating transitional trend behavior.`);
      }
    }

    if (closestPatternName) {
      reasons.push(
        `Closest technical pattern is ${closestPatternName} (${closestPatternBias || 'neutral'} bias) with score ${this.num(technical?.closest_pattern_score) ?? 'N/A'}.`,
      );
    }

    const topEvents = (impact?.events || []).slice(0, 2);
    for (const event of topEvents) {
      reasons.push(`Catalyst: ${event.source} - ${event.title} (${event.sentiment}).`);
    }

    return reasons;
  }

  private num(v: unknown): number | null {
    if (typeof v === 'number' && Number.isFinite(v)) {
      return Number(v.toFixed(2));
    }
    return null;
  }
}
