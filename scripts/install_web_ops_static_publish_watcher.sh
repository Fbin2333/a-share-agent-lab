#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LABEL="${WYCKOFF_WEB_STATIC_WATCHER_LABEL:-ai.playground.wyckoff.webops-static-publisher}"
PLIST="$HOME/Library/LaunchAgents/${LABEL}.plist"
STATE_PATH="${WYCKOFF_WEB_STATIC_STATE_PATH:-$ROOT_DIR/runtime/continuous_paper_trading/state.json}"
REMOTE_HOST="${WYCKOFF_WEB_STATIC_REMOTE_HOST:-203.0.113.10}"
REMOTE_USER="${WYCKOFF_WEB_STATIC_REMOTE_USER:-root}"
REMOTE_ROOT="${WYCKOFF_WEB_STATIC_REMOTE_ROOT:-/var/www/wyckoff-quant-console}"
SSH_KEY="${WYCKOFF_WEB_STATIC_SSH_KEY:-$HOME/.ssh/id_ed25519_github}"
SSH_PORT="${WYCKOFF_WEB_STATIC_SSH_PORT:-22}"
OUT_LOG="$ROOT_DIR/runtime/web_ops_console/static_publish.launchd.out.log"
ERR_LOG="$ROOT_DIR/runtime/web_ops_console/static_publish.launchd.err.log"

mkdir -p "$HOME/Library/LaunchAgents" "$ROOT_DIR/runtime/web_ops_console" "$(dirname "$STATE_PATH")"

cat > "$PLIST" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
  "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>${LABEL}</string>
  <key>ProgramArguments</key>
  <array>
    <string>${ROOT_DIR}/scripts/publish_web_ops_static_bundle.sh</string>
    <string>--only-if-order-changed</string>
    <string>--remote-host</string>
    <string>${REMOTE_HOST}</string>
    <string>--remote-user</string>
    <string>${REMOTE_USER}</string>
    <string>--remote-root</string>
    <string>${REMOTE_ROOT}</string>
    <string>--ssh-key</string>
    <string>${SSH_KEY}</string>
    <string>--ssh-port</string>
    <string>${SSH_PORT}</string>
  </array>
  <key>WatchPaths</key>
  <array>
    <string>${STATE_PATH}</string>
  </array>
  <key>RunAtLoad</key>
  <true/>
  <key>StandardOutPath</key>
  <string>${OUT_LOG}</string>
  <key>StandardErrorPath</key>
  <string>${ERR_LOG}</string>
</dict>
</plist>
PLIST

launchctl bootout "gui/$(id -u)" "$PLIST" >/dev/null 2>&1 || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
launchctl kickstart -k "gui/$(id -u)/${LABEL}" >/dev/null 2>&1 || true

printf 'installed=%s\nplist=%s\nwatch_path=%s\n' "$LABEL" "$PLIST" "$STATE_PATH"
