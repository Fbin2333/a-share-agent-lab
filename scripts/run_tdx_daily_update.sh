#!/bin/zsh
set -euo pipefail

ROOT="<local-wyckoff-quant-path>"
LOG_DIR="$ROOT/runtime/logs"
TDX_CACHE_DIR="$ROOT/runtime/market_cache/tdx"
STAMP_FILE="$TDX_CACHE_DIR/.last_update"

mkdir -p "$LOG_DIR" "$TDX_CACHE_DIR"
cd "$ROOT"
export PYTHONUNBUFFERED=1

CURRENT_DATE="$(date '+%F')"

if [[ -f "$STAMP_FILE" ]] && [[ "$(<"$STAMP_FILE")" == "$CURRENT_DATE" ]]; then
  echo "[tdx-daily] skip: already updated for $CURRENT_DATE"
  exit 0
fi

echo "[tdx-daily] start: downloading TDX daily data for $CURRENT_DATE"
"$ROOT/.venv/bin/python" "$ROOT/scripts/download_tdx_daily.py"
echo "[tdx-daily] done: TDX data updated for $CURRENT_DATE"
