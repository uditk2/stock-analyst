# NSE News Digest Agent Memory

## Sources
- NSE RSS/announcement XML is fetched via headed browser session due anti-bot controls.
- TOI: `https://timesofindia.indiatimes.com/business`
- Economic Times: `https://economictimes.indiatimes.com/markets`
- Hindustan Times: `https://www.hindustantimes.com/business`

## Delivery
- PDF is sent to Telegram via bot token/chat ID from:
  - `/home/azureuser/connector/conversations/connector.db`

## Runtime Notes
- Use `xvfb-run -a` with `headless=False` Chromium for scheduled runs.
- Keep request pace human-like (delays between navigations).
- If NSE XML URL changes, discovery should happen from `https://www.nseindia.com/rss-feed` first.
- Source/topic configuration is maintained in `news_config.json` for flexible updates without code edits.
