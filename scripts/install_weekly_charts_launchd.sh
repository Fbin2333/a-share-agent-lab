#!/bin/zsh
set -euo pipefail

ROOT="<local-wyckoff-quant-path>"
LABEL="ai.playground.wyckoff.weekly-charts-report"
SRC_PLIST="$ROOT/scripts/launchd/$LABEL.plist"
DST_DIR="$HOME/Library/LaunchAgents"
DST_PLIST="$DST_DIR/$LABEL.plist"
UID_VALUE="$(id -u)"

mkdir -p "$DST_DIR" "$ROOT/runtime/logs" "$ROOT/runtime/reports/charts/weekly"
cp "$SRC_PLIST" "$DST_PLIST"

launchctl bootout "gui/$UID_VALUE/$LABEL" >/dev/null 2>&1 || true
launchctl bootstrap "gui/$UID_VALUE" "$DST_PLIST"
launchctl kickstart -k "gui/$UID_VALUE/$LABEL"

echo "Installed and started: $LABEL"
echo "Plist: $DST_PLIST"
