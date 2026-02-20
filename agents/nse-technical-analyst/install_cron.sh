#!/usr/bin/env bash
set -euo pipefail

JOB_CMD='/home/azureuser/capabilities/agent-framework/agents/nse-technical-analyst/run_technical_analyst.sh'
JOB_UTC="5 3 * * * $JOB_CMD"

TMP_FILE=$(mktemp)
trap 'rm -f "$TMP_FILE"' EXIT

crontab -l 2>/dev/null > "$TMP_FILE" || true

grep -vF "$JOB_CMD" "$TMP_FILE" > "${TMP_FILE}.clean" || true
mv "${TMP_FILE}.clean" "$TMP_FILE"
printf '%s\n' "$JOB_UTC" >> "$TMP_FILE"

crontab "$TMP_FILE"
echo "Installed technical analyst cron (UTC): $JOB_UTC"
