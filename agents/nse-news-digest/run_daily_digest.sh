#!/usr/bin/env bash
set -euo pipefail

AGENT_DIR="/home/azureuser/capabilities/agent-framework/agents/nse-news-digest"
LOG_DIR="$AGENT_DIR/logs"
mkdir -p "$LOG_DIR"
LOG_FILE="$LOG_DIR/daily-$(date +%Y%m%d).log"

# Load user env for cron shells.
if [ -f /home/azureuser/.profile ]; then
  set +u
  source /home/azureuser/.profile 2>/dev/null || true
  set -u
fi
if [ -f /home/azureuser/.bashrc ]; then
  set +u
  source /home/azureuser/.bashrc 2>/dev/null || true
  set -u
fi

PYTHON_BIN="/home/azureuser/capabilities/agent-framework/agents/seerly-reporter/venv/bin/python3"
SCRIPT="$AGENT_DIR/daily_digest.py"

if [ ! -x "$PYTHON_BIN" ]; then
  echo "[$(date -Iseconds)] ERROR: Missing python runtime at $PYTHON_BIN" | tee -a "$LOG_FILE"
  exit 1
fi

if [ ! -f "$SCRIPT" ]; then
  echo "[$(date -Iseconds)] ERROR: Missing script $SCRIPT" | tee -a "$LOG_FILE"
  exit 1
fi

echo "[$(date -Iseconds)] Starting nse-news-digest run" | tee -a "$LOG_FILE"

# Headed Chromium in virtual display (required by anti-bot guarded sites).
xvfb-run -a -s "-screen 0 1920x1080x24" "$PYTHON_BIN" "$SCRIPT" 2>&1 | tee -a "$LOG_FILE"

EXIT_CODE=${PIPESTATUS[0]}
echo "[$(date -Iseconds)] Finished nse-news-digest run with exit code $EXIT_CODE" | tee -a "$LOG_FILE"
exit $EXIT_CODE
