#!/bin/bash
# Launch a built Cossacks .app long enough to catch an immediate crash.
# Does not measure FPS and does not click the menu.
#
#   bash tools/smoke_launch.sh "/path/to/Cossacks.app"
set -euo pipefail

APP="${1:-}"
if [ -z "$APP" ] || [ ! -d "$APP" ]; then
  echo "usage: bash tools/smoke_launch.sh /path/to/App.app" >&2
  exit 2
fi

BIN=$(find "$APP/Contents/MacOS" -type f -perm +111 | head -1)
if [ -z "$BIN" ]; then
  echo "no executable in $APP/Contents/MacOS" >&2
  exit 2
fi

xattr -dr com.apple.quarantine "$APP" 2>/dev/null || true

LOG=$(mktemp)
"$BIN" >"$LOG" 2>&1 &
PID=$!
sleep 8

fail=0
if ! kill -0 "$PID" 2>/dev/null; then
  echo "FAIL: process exited during startup"
  fail=1
fi
if grep -E -i 'abort|fatal|SIGSEGV|uncaught|GPU process isn.t usable' "$LOG"; then
  echo "FAIL: crash signature in log"
  fail=1
fi

kill "$PID" 2>/dev/null || true
sleep 1
kill -9 "$PID" 2>/dev/null || true
pkill -f "$(basename "$BIN")" 2>/dev/null || true

if [ "$fail" -eq 0 ]; then
  echo "OK: $APP stayed up"
  rm -f "$LOG"
  exit 0
fi
echo "---- log ----"
cat "$LOG"
rm -f "$LOG"
exit 1
