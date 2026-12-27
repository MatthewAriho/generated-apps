#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

# With sudo in front, everything this makes belongs to root, and the next
# git pull or pip stops with "Permission denied".
if [ "$(id -u)" = 0 ] && [ -n "${SUDO_USER:-}" ]; then
  echo "Run this without sudo: ./deploy.sh"
  echo "It asks for your password itself when it needs to."
  exit 1
fi

APP=stride
# In the registry in CLAUDE.md. No two apps may share one.
PORT=8320
# Your data and settings, outside the code: any copy or branch of the repo uses them.
DATA_DIR="${STRIDE_DATA_DIR:-$HOME/.stride}"
LOG="$DATA_DIR/server.log"
# The server puts this in sw.js as it sends it, so phones drop older saved files.
# Writing it into the file here left a change that stopped the next git pull.
BUILD="$(date +%s)"

# Not in Docker: the DS224+ is slow to build an image, so this runs uvicorn directly.

echo "=== Deploying $APP ==="

mkdir -p "$DATA_DIR"
# Stride runs as you, so it can't save to files an earlier deploy with sudo left to root.
if [ -n "$(sudo find "$DATA_DIR" ! -user "$(id -u)" 2>/dev/null | head -1)" ]; then
  echo "   Taking back $DATA_DIR, which belonged to someone else"
  sudo chown -R "$(id -u):$(id -g)" "$DATA_DIR"
fi

echo "Ensuring dependencies..."
if [ -n "${VIRTUAL_ENV:-}" ] && find "$VIRTUAL_ENV" ! -user "$(id -u)" 2>/dev/null | grep -q .; then
  echo "   Taking back files in $VIRTUAL_ENV that belong to someone else"
  sudo chown -R "$(id -u):$(id -g)" "$VIRTUAL_ENV"
fi
python3 -m pip install -q -r requirements.txt

# Stop the running copy, whichever folder or container it was started from.
echo "Stopping the previous copy..."
sudo "$(command -v python3)" stop_running.py "$PORT"

echo "Starting uvicorn on port $PORT (data: $DATA_DIR)..."
STRIDE_DATA_DIR="$DATA_DIR" STRIDE_BUILD="$BUILD" nohup python3 -m uvicorn main:app \
  --host 0.0.0.0 --port "$PORT" > "$LOG" 2>&1 < /dev/null &
APP_PID=$!
echo "$APP started (PID $APP_PID)"

# Expose under /stride (Funnel strips the prefix before forwarding)
sudo tailscale funnel --bg --set-path /$APP http://127.0.0.1:$PORT

echo "Waiting for health..."
for i in $(seq 1 60); do
  if ! kill -0 "$APP_PID" 2>/dev/null; then
    echo "ERROR: $APP stopped as it was starting. The end of $LOG:"
    tail -n 15 "$LOG"
    exit 1
  fi
  BODY=$(curl -sf "http://127.0.0.1:$PORT/api/health" 2>/dev/null || true)
  if [ -n "$BODY" ]; then
    # Verify it's OUR app answering, not some other service that grabbed the
    # port. A bare 200 is not enough.
    case "$BODY" in
      *'"app":"'$APP'","build":"'$BUILD'"'*)
        echo "=== $APP is live ==="
        echo "https://$(tailscale status --json | python3 -c 'import sys,json; print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))')/$APP/"
        exit 0 ;;
      *)
        echo "ERROR: port $PORT answered, but it is NOT the $APP just started:"
        echo "   $BODY"
        echo "   Another service owns port $PORT. Change PORT in this script or stop it."
        exit 1 ;;
    esac
  fi
  sleep 1
done

echo "ERROR: health check timed out — see $LOG"
exit 1
