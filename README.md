# Stock Analyst

Three-part automation stack for Indian market monitoring.

These are example agents/services that can be installed into a local `agent-framework` runtime.

1. `agents/nse-news-digest`
- Collects NSE announcements + business/geopolitical/commodity headlines.
- Produces daily digest PDF and sends to Telegram.

2. `agents/nse-technical-analyst`
- Ingests digest artifacts, intersects with NSE F&O universe.
- Builds technical analytics (5m + 2y context), pattern detection, action call (`Buy/Sell/Hold/Watch`) with confidence, and detailed reasoning.
- Produces technical report PDF and sends to Telegram.

3. `services/nse-insights-service`
- NestJS API + React (shadcn-style) UI.
- Hosts impacted stocks dashboard with tabs for charts, indicators, news, and reasoning.

## Quick Start

### Install Into `agent-framework` (for `spawn.py`)
```bash
# Default target: ~/capabilities/agent-framework
# Runtime override options: keep | claude | codex
./install.sh --runtime claude
```

How registration works:
- These agents are discovered by `spawn.py` from `<framework-root>/agents/*/agent.json`.
- There is no separate global `claude`/`codex` agent registration command in this project.
- So "install" means copying agent folders into the same `agent-framework` that your `spawn.py` uses.
- If `spawn.py` is missing, installer bootstraps a bundled example framework runtime (`framework/`) into your target root.

Examples:
```bash
# Install with Codex runtime
./install.sh --runtime codex

# Install only agents (skip dashboard service)
./install.sh --runtime claude --skip-service

# Custom framework location
./install.sh --framework-root /path/to/agent-framework --runtime keep
```

Codex runtime note:
- `--runtime codex` sets agent `runtime` to `codex`, model to `gpt-5.3-codex`, and ensures a default Playwright MCP server entry in each installed `agent.json`.

macOS note:
- If you run `./install.sh` on Mac, default target is `~/capabilities/agent-framework`.
- If that path has no framework runtime yet, installer will place bundled `spawn.py` + support files there.
- If you already use another framework location, pass `--framework-root` explicitly.

### A) NSE News Digest
```bash
cd agents/nse-news-digest
python3 -m venv venv
./venv/bin/pip install -r requirements.txt  # if present, else install deps used in script
./run_daily_digest.sh
```

### B) NSE Technical Analyst
```bash
cd agents/nse-technical-analyst
python3 -m venv venv
./venv/bin/pip install -r requirements.txt
./run_technical_analyst.sh
```

### C) Insights Service
```bash
cd services/nse-insights-service
npm install
npm --prefix web install
npm --prefix web run build
npm run build
PORT=8088 RUNS_DIR=/absolute/path/to/agents/nse-technical-analyst/runs npm run start
```

Open: `http://localhost:8088`

## systemd (optional)
- `services/nse-insights-service/nse-insights.service`
- `services/nse-insights-service/nse-insights-failure@.service`
- `services/nse-insights-service/install_systemd.sh`

## Cloudflare Tunnel (optional)
Expose the UI privately/publicly by routing your hostname to `http://127.0.0.1:8088`.
