#!/bin/zsh
set -euo pipefail

ROOT="<local-wyckoff-quant-path>"
LOG_DIR="$ROOT/runtime/logs"
STATE_ROOT="$ROOT/runtime/selection_agents"
MARKET_CACHE_DIR="$ROOT/runtime/market_cache"
PREFETCH_STAMP_FILE="$MARKET_CACHE_DIR/.last_prefetch_date"
TDX_CACHE_DIR="$MARKET_CACHE_DIR/tdx"
TDX_UPDATE_STAMP_FILE="$TDX_CACHE_DIR/.last_update"
DAILY_SCREENER_CACHE_DIR="$ROOT/runtime/reports/daily_screener"
DAILY_SCREENER_PRECOMPUTE_STAMP_FILE="$DAILY_SCREENER_CACHE_DIR/.last_precompute_date"

mkdir -p "$LOG_DIR" "$STATE_ROOT" "$MARKET_CACHE_DIR" "$DAILY_SCREENER_CACHE_DIR"

cd "$ROOT"
export PYTHONUNBUFFERED=1

if ! "$ROOT/.venv/bin/python" - <<'PY'
from datetime import datetime

from wyckoff_quant.core.time_utils import a_share_market_guard_reason, is_a_share_trade_day

now = datetime.now().astimezone()
if not is_a_share_trade_day(now):
    print(f"[main-selection-auto] skip: {a_share_market_guard_reason(now)}")
    raise SystemExit(1)
PY
then
  exit 0
fi

"$ROOT/.venv/bin/python" \
  "$ROOT/wyckoff_quant/scripts/main_selection.py" \
  --state-root "$STATE_ROOT" \
  --payload '{"action":"run_auto","enable_bridge":true}' \
  --format json

"$ROOT/.venv/bin/python" \
  "$ROOT/wyckoff_quant/scripts/group_intel_sentinel.py" \
  --state-root "$STATE_ROOT" \
  --payload '{"action":"run_auto"}' \
  --format json

CURRENT_DATE="$(date '+%F')"
CURRENT_HHMM="$(date '+%H%M')"
REFLECTION_FILE="$STATE_ROOT/public/$CURRENT_DATE/reflection.json"
LAST_PREFETCH_DATE=""
LAST_TDX_UPDATE_DATE=""
LAST_DAILY_SCREENER_PRECOMPUTE_DATE=""

if [[ -f "$PREFETCH_STAMP_FILE" ]]; then
  LAST_PREFETCH_DATE="$(<"$PREFETCH_STAMP_FILE")"
fi

if [[ -f "$TDX_UPDATE_STAMP_FILE" ]]; then
  LAST_TDX_UPDATE_DATE="$(<"$TDX_UPDATE_STAMP_FILE")"
fi

if [[ -f "$DAILY_SCREENER_PRECOMPUTE_STAMP_FILE" ]]; then
  LAST_DAILY_SCREENER_PRECOMPUTE_DATE="$(<"$DAILY_SCREENER_PRECOMPUTE_STAMP_FILE")"
fi

if [[ "$CURRENT_HHMM" -lt 1700 ]]; then
  echo "[daily-screener] skip: before 17:00 window ($CURRENT_HHMM)"
else
  if [[ "$LAST_TDX_UPDATE_DATE" == "$CURRENT_DATE" ]]; then
    echo "[daily-screener] skip download: TDX already updated for $CURRENT_DATE"
  else
    echo "[daily-screener] start: refreshing TDX daily cache for $CURRENT_DATE"
    "$ROOT/.venv/bin/python" "$ROOT/scripts/download_tdx_daily.py"
  fi

  if [[ "$LAST_DAILY_SCREENER_PRECOMPUTE_DATE" == "$CURRENT_DATE" ]]; then
    echo "[daily-screener] skip precompute: full cache already built for $CURRENT_DATE"
  else
    echo "[daily-screener] start: precomputing full screener cache for $CURRENT_DATE"
    if "$ROOT/.venv/bin/python" \
      "$ROOT/wyckoff_quant/scripts/daily_screener.py" \
      --force \
      --write-cache \
      --require-complete
    then
      print -r -- "$CURRENT_DATE" > "$DAILY_SCREENER_PRECOMPUTE_STAMP_FILE"
      echo "[daily-screener] done: full cache ready for $CURRENT_DATE"
    else
      echo "[daily-screener] failed: full cache not ready for $CURRENT_DATE, will retry later"
    fi
  fi
fi

if [[ "$CURRENT_HHMM" -lt 2000 ]]; then
  echo "[prefetch] skip: before 20:00 window ($CURRENT_HHMM)"
elif [[ ! -f "$REFLECTION_FILE" ]]; then
  echo "[prefetch] skip: reflection result not ready for $CURRENT_DATE"
elif [[ "$LAST_PREFETCH_DATE" == "$CURRENT_DATE" ]]; then
  echo "[prefetch] skip: already ran for $CURRENT_DATE"
else
  echo "[prefetch] start: running market prefetch for $CURRENT_DATE"
  "$ROOT/.venv/bin/python" "$ROOT/scripts/prefetch_market_data.py"
  print -r -- "$CURRENT_DATE" > "$PREFETCH_STAMP_FILE"
  echo "[prefetch] done: stamp updated to $CURRENT_DATE"
fi
