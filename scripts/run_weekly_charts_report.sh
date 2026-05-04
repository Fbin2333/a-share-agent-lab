#!/bin/zsh
set -euo pipefail

ROOT="<local-wyckoff-quant-path>"
LOG_DIR="$ROOT/runtime/logs"

mkdir -p "$LOG_DIR"

cd "$ROOT"
export PYTHONUNBUFFERED=1

"$ROOT/.venv/bin/python" \
  "$ROOT/wyckoff_quant/scripts/send_weekly_charts_report.py"
