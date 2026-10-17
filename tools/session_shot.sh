#!/bin/bash
# Launch a built Cossacks .app, walk Single -> name -> Random map lobby -> Start,
# and once the match is up press F12 and save a screenshot of the in-game menu.
#
# Same Gatekeeper clone as fps_check.sh: an unsigned app with a quarantine mark
# is what Gatekeeper deletes. COS_FPS_CHECK=1 skips the language screen (this
# tree has data/en only) and opens the debugger. The window must stay visible.
# Quit any already running Cossacks first: Electron's single-instance lock
# makes a second launch exit immediately.
#
#   bash tools/session_shot.sh "/path/to/Cossacks.app" [out.png]
set -euo pipefail

APP="${1:-}"
APP="${APP%/}"
if [ -z "$APP" ] || [ ! -d "$APP" ]; then
  echo "usage: bash tools/session_shot.sh /path/to/App.app [out.png]" >&2
  exit 2
fi

if [ -z "$(find "$APP/Contents/MacOS" -type f -perm +111 | head -1)" ]; then
  echo "no executable in $APP/Contents/MacOS" >&2
  exit 2
fi

PORT="${COS_SHOT_PORT:-9230}"
DIR=$(cd "$(dirname "$0")" && pwd)
ROOT=$(cd "$DIR/.." && pwd)
OUT="${2:-$ROOT/build/logs/f12-menu.png}"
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

mkdir -p "$(dirname "$OUT")"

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
python3 "$DIR/session_shot.py" --port "$PORT" --pid "$PID" --log "$LOG" --out "$OUT"
rc=$?
set -e

if [ "$rc" -ne 0 ]; then
  echo "---- log ----"
  cat "$LOG"
fi
exit "$rc"
