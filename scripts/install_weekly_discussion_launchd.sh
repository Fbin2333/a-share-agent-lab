#!/bin/zsh
set -euo pipefail

ROOT="<local-wyckoff-quant-path>"
LABEL="ai.playground.wyckoff.weekly-agent-discussion"
SRC_PLIST="$ROOT/scripts/launchd/$LABEL.plist"
DST_DIR="$HOME/Library/LaunchAgents"
DST_PLIST="$DST_DIR/$LABEL.plist"
UID_VALUE="$(id -u)"
RUN_NOW=1

if [[ "${1:-}" == "--no-kickstart" ]]; then
  RUN_NOW=0
fi

mkdir -p "$DST_DIR" "$ROOT/runtime/logs" "$ROOT/runtime/shared_notebook" "$HOME/.config/wyckoff-quant"
cp "$SRC_PLIST" "$DST_PLIST"

launchctl bootout "gui/$UID_VALUE/$LABEL" >/dev/null 2>&1 || true
launchctl bootstrap "gui/$UID_VALUE" "$DST_PLIST"
if [[ "$RUN_NOW" == "1" ]]; then
  launchctl kickstart -k "gui/$UID_VALUE/$LABEL"
fi

if [[ "$RUN_NOW" == "1" ]]; then
  echo "Installed and started: $LABEL"
else
  echo "Installed: $LABEL"
fi
echo "Plist: $DST_PLIST"
echo "Env file: $HOME/.config/wyckoff-quant/env"
