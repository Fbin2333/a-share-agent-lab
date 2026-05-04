#!/usr/bin/env bash

set -euo pipefail

ai_name="${1:-}"
task_slug="${2:-}"

if [[ -z "$ai_name" || -z "$task_slug" ]]; then
  echo "Usage: ./scripts/start_ai_branch.sh <codex|claude|openclaw> <task-slug>"
  exit 1
fi

case "$ai_name" in
  codex|claude|openclaw)
    ;;
  *)
    echo "Unsupported ai name: $ai_name"
    echo "Use one of: codex, claude, openclaw"
    exit 1
    ;;
esac

current_branch="$(git rev-parse --abbrev-ref HEAD)"

if [[ "$current_branch" != "main" && "$current_branch" != "master" ]]; then
  echo "Current branch is $current_branch, not main/master."
  echo "Switch back to the stable branch first if you want a fresh task branch."
  exit 1
fi

if [[ -n "$(git status --porcelain)" ]]; then
  echo "Working tree is not clean."
  echo "Commit, stash, or discard current changes before opening a new task branch."
  exit 1
fi

target_branch="${ai_name}/${task_slug}"

git switch -c "$target_branch"
echo "Switched to $target_branch"
