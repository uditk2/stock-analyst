import { useEffect, useMemo, useState } from 'react';
import { Search, BarChart3, Newspaper, BrainCircuit, Activity } from 'lucide-react';
import { Button } from './components/ui/button';
import { Input } from './components/ui/input';
import { Card, CardContent, CardHeader, CardTitle } from './components/ui/card';
import { Badge } from './components/ui/badge';
import { Tabs, TabsContent, TabsList, TabsTrigger } from './components/ui/tabs';

type ImpactRow = {
  symbol: string;
  overallSentiment: string;
  netScore: number;
  positive: number;
  negative: number;
  neutral: number;
  rangePositionPct: number | null;
  monthReturnPct: number | null;
  actionCall?: string;
  actionConfidencePct?: number | null;
  decisionScore?: number | null;
  closestPatternName: string | null;
  closestPatternScore: number | null;
};

type ImpactResponse = {
  runId: string;
  generatedAtUtc: string | null;
  count: number;
  symbols: ImpactRow[];
};

type StockDetail = {
  runId: string;
  symbol: string;
  chartUrl: string;
  indicators: Record<string, number | null>;
  impact: {
    overall_sentiment: string;
    net_score: number;
    positive: number;
    negative: number;
    neutral: number;
    events: Array<{ source: string; title: string; sentiment: string; link: string; key_metrics?: string[] }>;
  } | null;
  patterns: {
    closest: { name: string; bias: string; score: number | null; scoreMeaning?: string; context?: string };
    triggered: Array<{ id: string; name: string; bias: string; description: string; score: number | null }>;
  };
  decision?: {
    actionCall?: string;
    confidencePct?: number | null;
    decisionScore?: number | null;
    components?: Record<string, number>;
  };
  reasoning: string[];
};

function sentimentVariant(sentiment: string): 'positive' | 'negative' | 'neutral' {
  const s = sentiment.toLowerCase();
  if (s.includes('pos')) return 'positive';
  if (s.includes('neg')) return 'negative';
  return 'neutral';
}

function formatNum(v: number | null | undefined) {
  return v === null || v === undefined ? 'N/A' : Number(v).toFixed(2);
}

export default function App() {
  const [search, setSearch] = useState('');
  const [impact, setImpact] = useState<ImpactResponse | null>(null);
  const [selected, setSelected] = useState<string>('');
  const [detail, setDetail] = useState<StockDetail | null>(null);
  const [loadingList, setLoadingList] = useState(false);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [error, setError] = useState<string>('');

  const loadList = async (q: string) => {
    setLoadingList(true);
    setError('');
    try {
      const res = await fetch(`/api/impacting-today${q ? `?search=${encodeURIComponent(q)}` : ''}`);
      if (!res.ok) throw new Error(`List API failed (${res.status})`);
      const json = (await res.json()) as ImpactResponse;
      setImpact(json);
      if (!selected || !json.symbols.some((s) => s.symbol === selected)) {
        setSelected(json.symbols[0]?.symbol || '');
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to load impacted stocks');
    } finally {
      setLoadingList(false);
    }
  };

  const loadDetail = async (symbol: string) => {
    if (!symbol) return;
    setLoadingDetail(true);
    setError('');
    try {
      const res = await fetch(`/api/stocks/${encodeURIComponent(symbol)}`);
      if (!res.ok) throw new Error(`Stock API failed (${res.status})`);
      const json = (await res.json()) as StockDetail;
      setDetail(json);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to load stock details');
    } finally {
      setLoadingDetail(false);
    }
  };

  useEffect(() => {
    loadList('');
  }, []);

  useEffect(() => {
    const t = setTimeout(() => {
      loadList(search.trim());
    }, 250);
    return () => clearTimeout(t);
  }, [search]);

  useEffect(() => {
    if (selected) loadDetail(selected);
  }, [selected]);

  const selectedRow = useMemo(() => impact?.symbols.find((s) => s.symbol === selected), [impact, selected]);

  return (
    <div className="container py-8">
      <div className="mb-6 flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-3xl font-bold tracking-tight text-slate-900">Impacting Today</h1>
          <p className="mt-1 text-sm text-slate-600">
            Run: <span className="font-medium">{impact?.runId || 'loading...'}</span>
            {impact?.generatedAtUtc ? ` | ${impact.generatedAtUtc}` : ''}
          </p>
        </div>
        <div className="flex w-full max-w-md items-center gap-2">
          <div className="relative w-full">
            <Search className="pointer-events-none absolute left-3 top-3 h-4 w-4 text-slate-500" />
            <Input
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search stock (e.g., NTPC, SAIL)"
              className="pl-9"
            />
          </div>
          <Button variant="outline" onClick={() => loadList(search.trim())}>Refresh</Button>
        </div>
      </div>

      {error && <p className="mb-4 text-sm text-rose-600">{error}</p>}

      <div className="grid gap-4 lg:grid-cols-[360px,1fr]">
        <Card className="h-[78vh] overflow-hidden">
          <CardHeader>
            <CardTitle>Dynamic Impacted Stocks ({impact?.count ?? 0})</CardTitle>
          </CardHeader>
          <CardContent className="h-[calc(78vh-88px)] space-y-2 overflow-auto pr-2">
            {loadingList && <p className="text-sm text-slate-600">Loading impacted stocks...</p>}
            {!loadingList && impact?.symbols.length === 0 && <p className="text-sm text-slate-600">No symbols found.</p>}
            {impact?.symbols.map((row) => (
              <button
                key={row.symbol}
                onClick={() => setSelected(row.symbol)}
                className={`w-full rounded-lg border p-3 text-left transition ${
                  selected === row.symbol ? 'border-sky-500 bg-sky-50/60' : 'hover:bg-slate-50'
                }`}
              >
                <div className="mb-2 flex items-center justify-between">
                  <p className="text-base font-semibold">{row.symbol}</p>
                  <Badge variant={sentimentVariant(row.overallSentiment)}>{row.overallSentiment}</Badge>
                </div>
                <p className="text-xs font-medium text-slate-800">
                  {row.actionCall || 'Hold'} ({formatNum(row.actionConfidencePct)}%)
                </p>
                <p className="text-xs text-slate-600">Net score: {row.netScore} | 1M: {formatNum(row.monthReturnPct)}%</p>
                <p className="text-xs text-slate-600">
                  Closest pattern: {row.closestPatternName || 'N/A'} ({formatNum(row.closestPatternScore)})
                </p>
              </button>
            ))}
          </CardContent>
        </Card>

        <Card className="h-[78vh] overflow-hidden">
          <CardHeader>
            <CardTitle>
              {selectedRow ? `${selectedRow.symbol} Deep Dive` : 'Select a stock'}
            </CardTitle>
          </CardHeader>
          <CardContent className="h-[calc(78vh-88px)] overflow-auto pr-2">
            {!selected && <p className="text-sm text-slate-600">Pick a stock from the left panel.</p>}
            {loadingDetail && <p className="text-sm text-slate-600">Loading stock details...</p>}

            {detail && !loadingDetail && (
              <Tabs defaultValue="charts" className="w-full">
                <TabsList className="mb-3 grid w-full grid-cols-4">
                  <TabsTrigger value="charts"><BarChart3 className="mr-1 h-4 w-4"/>Charts</TabsTrigger>
                  <TabsTrigger value="indicators"><Activity className="mr-1 h-4 w-4"/>Indicators</TabsTrigger>
                  <TabsTrigger value="news"><Newspaper className="mr-1 h-4 w-4"/>News</TabsTrigger>
                  <TabsTrigger value="reasoning"><BrainCircuit className="mr-1 h-4 w-4"/>Reasoning</TabsTrigger>
                </TabsList>

                <TabsContent value="charts">
                  <div className="rounded-lg border bg-white p-3">
                    <img
                      src={`${detail.chartUrl}&t=${Date.now()}`}
                      alt={`${detail.symbol} chart`}
                      className="w-full rounded-md border"
                    />
                  </div>
                </TabsContent>

                <TabsContent value="indicators">
                  <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-3">
                    {Object.entries(detail.indicators).map(([k, v]) => (
                      <div key={k} className="rounded-md border bg-white p-3">
                        <p className="text-xs uppercase tracking-wide text-slate-500">{k}</p>
                        <p className="mt-1 text-lg font-semibold text-slate-900">{formatNum(v)}</p>
                      </div>
                    ))}
                  </div>
                  <div className="mt-3 rounded-md border bg-white p-3">
                    <p className="text-sm font-medium">Closest Pattern</p>
                    <p className="text-sm text-slate-700">
                      {detail.patterns.closest.name} ({detail.patterns.closest.bias}) | score {formatNum(detail.patterns.closest.score)}
                    </p>
                    {detail.patterns.closest.scoreMeaning && (
                      <p className="mt-1 text-xs text-slate-700">
                        <span className="font-semibold">Score meaning:</span> {detail.patterns.closest.scoreMeaning}
                      </p>
                    )}
                    {detail.patterns.closest.context && (
                      <p className="mt-1 text-xs text-slate-700">
                        <span className="font-semibold">Why it matched:</span> {detail.patterns.closest.context}
                      </p>
                    )}
                  </div>
                  <div className="mt-3 rounded-md border bg-white p-3">
                    <p className="text-sm font-medium">Action Call</p>
                    <p className="text-sm text-slate-700">
                      {(detail.decision?.actionCall || 'Hold')} | confidence {formatNum(detail.decision?.confidencePct)}% | decision score {formatNum(detail.decision?.decisionScore)}
                    </p>
                  </div>
                  <div className="mt-3 rounded-md border bg-white p-3">
                    <p className="text-sm font-medium">Triggered Patterns (score &gt;= 70)</p>
                    {detail.patterns.triggered.length === 0 && (
                      <p className="mt-1 text-xs text-slate-700">No strong trigger in current window.</p>
                    )}
                    {detail.patterns.triggered.map((p) => (
                      <p key={p.id} className="mt-1 text-xs text-slate-700">
                        <span className="font-semibold">{p.name}</span> ({p.bias}) - {formatNum(p.score)}
                      </p>
                    ))}
                  </div>
                </TabsContent>

                <TabsContent value="news">
                  <div className="space-y-2">
                    {(detail.impact?.events || []).map((event, idx) => (
                      <div key={`${event.source}-${idx}`} className="rounded-md border bg-white p-3">
                        <div className="mb-1 flex items-center gap-2">
                          <Badge variant={sentimentVariant(event.sentiment)}>{event.sentiment}</Badge>
                          <span className="text-xs text-slate-500">{event.source}</span>
                        </div>
                        <p className="text-sm text-slate-800">{event.title}</p>
                        {event.link && (
                          <a href={event.link} target="_blank" rel="noreferrer" className="text-xs text-sky-700 hover:underline">
                            Open source
                          </a>
                        )}
                        {event.key_metrics && event.key_metrics.length > 0 && (
                          <p className="mt-2 text-xs text-slate-700">
                            <span className="font-semibold">Doc Metrics:</span> {event.key_metrics.slice(0, 4).join(' | ')}
                          </p>
                        )}
                      </div>
                    ))}
                    {(detail.impact?.events || []).length === 0 && <p className="text-sm text-slate-600">No news events found.</p>}
                  </div>
                </TabsContent>

                <TabsContent value="reasoning">
                  <div className="space-y-2">
                    {detail.decision?.components && (
                      <div className="rounded-md border bg-white p-3 text-sm text-slate-800">
                        <span className="font-semibold">Component Breakdown:</span>{' '}
                        {Object.entries(detail.decision.components)
                          .map(([k, v]) => `${k}=${Number(v).toFixed(2)}`)
                          .join(' | ')}
                      </div>
                    )}
                    {detail.reasoning.map((line, idx) => (
                      <div key={idx} className="rounded-md border bg-white p-3 text-sm text-slate-800">
                        {line}
                      </div>
                    ))}
                  </div>
                </TabsContent>
              </Tabs>
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
