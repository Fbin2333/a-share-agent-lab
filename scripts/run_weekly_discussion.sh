#!/bin/zsh
set -euo pipefail

ROOT="<local-wyckoff-quant-path>"
LOG_DIR="$ROOT/runtime/logs"
STAMP_FILE="$ROOT/runtime/logs/.last_discussion_date"

mkdir -p "$LOG_DIR"
cd "$ROOT"
export PYTHONUNBUFFERED=1

ENV_FILE="${WYCKOFF_ENV_FILE:-$HOME/.config/wyckoff-quant/env}"
if [[ -f "$ENV_FILE" ]]; then
  set -a
  source "$ENV_FILE"
  set +a
fi

CURRENT_DATE="$(date '+%F')"

# Idempotency guard: skip if already ran today
if [[ -f "$STAMP_FILE" ]] && [[ "$(<"$STAMP_FILE")" == "$CURRENT_DATE" ]]; then
  echo "[weekly-discussion] skip: already ran for $CURRENT_DATE"
  exit 0
fi

echo "[weekly-discussion] start: running agent discussion for $CURRENT_DATE"
"$ROOT/.venv/bin/python" "$ROOT/scripts/run_discussion.py"
print -r -- "$CURRENT_DATE" > "$STAMP_FILE"
echo "[weekly-discussion] done: discussion complete for $CURRENT_DATE"
