#!/usr/bin/env bash
set -euo pipefail

AGENT_DIR="/home/azureuser/capabilities/agent-framework/agents/nse-technical-analyst"
LOG_DIR="$AGENT_DIR/logs"
mkdir -p "$LOG_DIR"
LOG_FILE="$LOG_DIR/daily-$(date +%Y%m%d).log"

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

cd "$AGENT_DIR"

if [ ! -d "$AGENT_DIR/venv" ]; then
  python3 -m venv venv
fi

source "$AGENT_DIR/venv/bin/activate"

# Install/refresh dependencies from requirements.txt when needed.
pip install -r "$AGENT_DIR/requirements.txt" >/dev/null 2>&1 || true

echo "[$(date -Iseconds)] Starting nse-technical-analyst run" | tee -a "$LOG_FILE"
python3 "$AGENT_DIR/technical_analyst.py" 2>&1 | tee -a "$LOG_FILE"
EXIT_CODE=${PIPESTATUS[0]}
echo "[$(date -Iseconds)] Finished nse-technical-analyst run with exit code $EXIT_CODE" | tee -a "$LOG_FILE"
exit $EXIT_CODE
