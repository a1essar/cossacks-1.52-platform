#!/bin/bash
# Launch a built Cossacks .app, wait until the menu is flipping frames, and record
# a 10s Chrome CPU profile of that renderer. Same Gatekeeper clone as fps_check.sh.
#
#   bash tools/menu_profile.sh "/path/to/Cossacks.app" [out.cpuprofile]
set -euo pipefail

APP="${1:-}"
APP="${APP%/}"
if [ -z "$APP" ] || [ ! -d "$APP" ]; then
  echo "usage: bash tools/menu_profile.sh /path/to/App.app [out.cpuprofile]" >&2
  exit 2
fi

if [ -z "$(find "$APP/Contents/MacOS" -type f -perm +111 | head -1)" ]; then
  echo "no executable in $APP/Contents/MacOS" >&2
  exit 2
fi

PORT="${COS_FPS_PORT:-9229}"
DIR=$(cd "$(dirname "$0")" && pwd)
ROOT=$(cd "$DIR/.." && pwd)
OUT="${2:-$ROOT/build/logs/menu-10s.cpuprofile}"
PID=""
LOG=""
STAGE=""

kill_tree() {
  local sig="$1" p="$2" c
  for c in $(pgrep -P "$p" 2>/dev/null || true); do
    kill_tree "$sig" "$c"
  done
  kill "$sig" "$p" 2>/dev/null || true
}

cleanup() {
  local pid="${PID:-}"
  if [ -n "$pid" ]; then
    kill_tree -TERM "$pid"
    sleep 1
    kill_tree -KILL "$pid"
  fi
  if [ -n "${LOG:-}" ]; then
    rm -f "$LOG"
  fi
  if [ -n "${STAGE:-}" ]; then
    rm -rf "$STAGE"
  fi
}
trap cleanup EXIT

if lsof -nP -iTCP:"$PORT" -sTCP:LISTEN >/dev/null 2>&1; then
  echo "FAIL: port $PORT is already in use" >&2
  exit 1
fi

STAGE=$(mktemp -d)
NAME=$(basename "$APP")
cp -R -X "$APP" "$STAGE/$NAME"
codesign --force --deep --sign - "$STAGE/$NAME" >/dev/null
BIN=$(find "$STAGE/$NAME/Contents/MacOS" -type f -perm +111 | head -1)

LOG=$(mktemp)
COS_FPS_CHECK=1 COS_FPS_PORT="$PORT" "$BIN" \
  --remote-debugging-port="$PORT" --remote-allow-origins='*' >"$LOG" 2>&1 &
PID=$!

set +e
python3 "$DIR/menu_profile.py" --port "$PORT" --pid "$PID" --log "$LOG" --out "$OUT"
rc=$?
set -e

if [ "$rc" -ne 0 ]; then
  echo "---- log ----"
  cat "$LOG"
fi
exit "$rc"
