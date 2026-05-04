#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

if [[ -z "${WYCKOFF_DASHBOARD_USERS:-}" ]]; then
  : "${WYCKOFF_DASHBOARD_USER:?Set WYCKOFF_DASHBOARD_USER or WYCKOFF_DASHBOARD_USERS before starting the console}"
  : "${WYCKOFF_DASHBOARD_PASSWORD:?Set WYCKOFF_DASHBOARD_PASSWORD or WYCKOFF_DASHBOARD_USERS before starting the console}"
fi

STATE_PATH="${WYCKOFF_DASHBOARD_STATE_PATH:-runtime/continuous_paper_trading/state.json}"
RUNTIME_ROOT="${WYCKOFF_DASHBOARD_RUNTIME_ROOT:-runtime/selection_agents}"
HOST="${WYCKOFF_DASHBOARD_HOST:-127.0.0.1}"
PORT="${WYCKOFF_DASHBOARD_PORT:-8765}"

exec .venv/bin/python wyckoff_quant/scripts/main_selection_dashboard.py \
  --serve \
  --host "$HOST" \
  --port "$PORT" \
  --runtime-root "$RUNTIME_ROOT" \
  --state-path "$STATE_PATH" \
  --activity-cache-mode build \
  --position-scope main \
  --auth
