# NSE Technical Analyst Capabilities

## Pipeline
1. Ingest latest output from `nse-news-digest` (`headlines.json`, `nse_items.json`).
2. Estimate stock impact sentiment from catalyst text.
3. Fetch NSE F&O universe and compute impacted ∩ F&O intersection.
4. Download OHLC data:
- 5-minute candles for 1 month
- Daily candles for 2 years
5. Compute metrics:
- 2Y high/low range
- range position
- SMA20/SMA50
- EMA20/EMA50
- RSI14
- MSI25
- MFI14
- MACD (line/signal/hist)
- ATR14
- Stochastic %K14
- 1M return
6. Render charts per symbol:
- 1M 5m candlestick
- daily context candlestick + EMA overlays
- dedicated pattern diagnostics panel (wedge trendlines + hammer markers)
7. Evaluate technical patterns from `patterns/workable_patterns.json`, including closest-pattern scoring:
- hammer/inverted/double hammer
- dead cat bounce
- bullish/bearish engulfing
- falling/rising wedge
8. Generate explicit action call per symbol (`Buy` / `Sell` / `Hold` / `Watch`) with confidence, decision score, and component breakdown.
9. Generate and send PDF to Telegram.

## Runtime Scripts
- `technical_analyst.py`
- `run_technical_analyst.sh`
- `install_cron.sh`

## Dependencies
Managed via `requirements.txt` in this folder.

## Schedule
- Suggested: `03:05 UTC` daily (after `nse-news-digest` at `02:30 UTC`)
