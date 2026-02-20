#!/usr/bin/env bash
set -euo pipefail

JOB_CMD='/home/azureuser/capabilities/agent-framework/agents/nse-news-digest/run_daily_digest.sh'
JOB_UTC="30 2 * * * $JOB_CMD"

TMP_FILE=$(mktemp)
trap 'rm -f "$TMP_FILE"' EXIT

# Existing crontab (if any)
crontab -l 2>/dev/null > "$TMP_FILE" || true

# Remove prior variants for this job (IST-anchored or previous UTC entries).
grep -vF "$JOB_CMD" "$TMP_FILE" | grep -vF "CRON_TZ=Asia/Kolkata" > "${TMP_FILE}.clean" || true
mv "${TMP_FILE}.clean" "$TMP_FILE"

# Install canonical UTC schedule: 02:30 UTC == 08:00 IST.
printf '%s\n' "$JOB_UTC" >> "$TMP_FILE"

crontab "$TMP_FILE"
echo "Installed daily cron (UTC): $JOB_UTC"
