export interface ImpactEvent {
  symbol: string;
  source: string;
  title: string;
  category: string;
  link: string;
  sentiment: string;
  sentiment_score: number;
  key_metrics?: string[];
}

export interface ImpactSummary {
  symbol: string;
  positive: number;
  negative: number;
  neutral: number;
  net_score: number;
  overall_sentiment: string;
  categories: string[];
  events: ImpactEvent[];
}

export interface TechnicalSummary {
  [key: string]: unknown;
  close?: number;
  high_2y?: number;
  low_2y?: number;
  range_position_pct?: number;
  month_return_pct?: number;
  rsi14?: number;
  msi25?: number;
  mfi14?: number;
  stoch_k14?: number;
  sma20?: number;
  sma50?: number;
  ema20?: number;
  ema50?: number;
  macd?: number;
  macd_signal?: number;
  macd_hist?: number;
  atr14?: number;
  pattern_ids?: string[];
  pattern_scores?: Record<string, number>;
  closest_pattern_id?: string;
  closest_pattern_score?: number;
  closest_pattern_score_meaning?: string;
  closest_pattern_context?: string;
  action_call?: string;
  action_confidence_pct?: number;
  decision_score?: number;
  decision_components?: Record<string, number>;
  decision_reasoning?: string[];
  chart_path?: string;
}

export interface ReportData {
  generated_at_utc?: string;
  digest_run?: string;
  impacted_symbols?: number;
  analyzed_symbols?: string[];
  fo_symbol_count?: number;
  pattern_repo?: Record<string, { id: string; name: string; bias: string; description: string }>;
  impacts?: Record<string, ImpactSummary>;
  technicals?: Record<string, TechnicalSummary>;
}
