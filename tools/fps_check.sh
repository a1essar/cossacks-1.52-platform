#!/bin/bash
# Launch a built Cossacks .app, open the menu, and fail unless FlipPages stays at 60 fps or above.
# Does not click into a match. Needs a visible macOS session: a hidden window backs the frame
# yield off to ~100ms and the reading would be false.
#
# The .app must be able to open a remote-debugging port. Passing --remote-debugging-port does
# that. COS_FPS_CHECK=1 also asks main.js (after the next Electron dist) to skip the language
# screen and go fullscreen. An older .app still reaches the menu through the debugger, in
# whatever window the app opened. The menu is the English one: this tree has data/en only.
#
# Launch a clone, not the path you passed. An unsigned app with a quarantine mark is what
# Gatekeeper calls damaged and deletes; the clone is ad-hoc signed and thrown away afterwards.
#
#   bash tools/fps_check.sh "/path/to/Cossacks.app"
set -euo pipefail

APP="${1:-}"
APP="${APP%/}"
if [ -z "$APP" ] || [ ! -d "$APP" ]; then
  echo "usage: bash tools/fps_check.sh /path/to/App.app" >&2
  exit 2
fi

if [ -z "$(find "$APP/Contents/MacOS" -type f -perm +111 | head -1)" ]; then
  echo "no executable in $APP/Contents/MacOS" >&2
  exit 2
fi

PORT="${COS_FPS_PORT:-9229}"
DIR=$(cd "$(dirname "$0")" && pwd)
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
# -X drops quarantine and provenance. Gatekeeper deletes an unsigned app that still has them,
# and codesign then fails with EPERM. -c (clone) cannot be combined with -X.
cp -R -X "$APP" "$STAGE/$NAME"
codesign --force --deep --sign - "$STAGE/$NAME" >/dev/null
BIN=$(find "$STAGE/$NAME/Contents/MacOS" -type f -perm +111 | head -1)

LOG=$(mktemp)
COS_FPS_CHECK=1 COS_FPS_PORT="$PORT" "$BIN" \
  --remote-debugging-port="$PORT" --remote-allow-origins='*' >"$LOG" 2>&1 &
PID=$!

set +e
python3 "$DIR/fps_cdp.py" --port "$PORT" --pid "$PID" --log "$LOG"
rc=$?
app_rc=""
state=$(ps -o stat= -p "$PID" 2>/dev/null | tr -d '[:space:]' || true)
if [ -z "$state" ] || [ "${state#Z}" != "$state" ]; then
  wait "$PID"
  app_rc=$?
fi
set -e

if [ "$rc" -ne 0 ]; then
  if [ -n "$app_rc" ]; then
    echo "app exit status: $app_rc"
  fi
  echo "---- log ----"
  cat "$LOG"
fi
exit "$rc"
