#!/usr/bin/env bash
set -euo pipefail

SERVICE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SERVICE_DIR"

/usr/bin/npm install
/usr/bin/npm --prefix web install
/usr/bin/npm --prefix web run build
/usr/bin/npm run build
