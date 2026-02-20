# NSE News Digest Agent Capabilities

## What It Does
- Launches headed Chromium (under `xvfb-run`) to reduce anti-bot blocks.
- Discovers/downloads NSE XML announcements feed.
- Scrapes headline links from:
  - TOI Business
  - Economic Times Markets/Business
  - Hindustan Times Business
- Computes keyword/theme-based key insights.
- Generates PDF digest and sends it to Telegram using connector DB credentials.

## Scripts
- Main: `daily_digest.py`
- Runner: `run_daily_digest.sh`
- Cron setup: `install_cron.sh`
- Config (flexible updates): `news_config.json`

## Flexible Updates
- Add/remove sources by editing `news_config.json` -> `news_sources`.
- Reorder report sections by editing `news_config.json` -> `report_sections`.
- Adjust keyword-based insight logic via `news_config.json` -> `themes` and `overlap_keywords`.
- No code changes needed for normal source/topic updates.

## Output Artifacts
Each run creates:
- `runs/<YYYYMMDD_HHMMSS>/run.log`
- `runs/<YYYYMMDD_HHMMSS>/nse_announcements.xml` (if fetched)
- `runs/<YYYYMMDD_HHMMSS>/metadata.json`
- `runs/<YYYYMMDD_HHMMSS>/daily_market_news_digest.pdf`

## Manual Run
```bash
/home/azureuser/capabilities/agent-framework/agents/nse-news-digest/run_daily_digest.sh
```

## Cron Schedule
- Daily at `02:30 UTC` (equivalent to `08:00 IST`)
- Cron line:
```cron
30 2 * * * /home/azureuser/capabilities/agent-framework/agents/nse-news-digest/run_daily_digest.sh
```
