#!/usr/bin/env bash
set -euo pipefail

BASE_DIR="/home/azureuser/capabilities/agent-framework/services/nse-insights-service"

sudo cp "$BASE_DIR/nse-insights.service" /etc/systemd/system/nse-insights.service
sudo cp "$BASE_DIR/nse-insights-failure@.service" /etc/systemd/system/nse-insights-failure@.service
sudo systemctl daemon-reload
sudo systemctl enable --now nse-insights.service
sudo systemctl status nse-insights.service --no-pager -l
