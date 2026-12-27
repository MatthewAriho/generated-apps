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

APP=tally
# 8300 is ClearSpend's port (its Docker container holds it). Tally MUST NOT reuse
# it: a pkill can't free a Docker-held port, so Tally would fail to bind, and the
# health check below would get a 200 from ClearSpend and funnel /tally to the
# wrong app. Keep this unique per app.
PORT=8310
# Your data and settings, outside the code: any copy or branch of the repo uses them.
PERSON_HOME="$HOME"
if [ -n "${SUDO_USER:-}" ] && [ ! -e "$HOME/.tally/tally.db" ]; then PERSON_HOME="$(eval echo "~$SUDO_USER")"; fi
DATA_DIR="${TALLY_DATA_DIR:-$PERSON_HOME/.tally}"
LOG="$DATA_DIR/server.log"
# The server puts this in sw.js as it sends it, so phones drop older saved files.
# Writing it into the file here left a change that stopped the next git pull.
BUILD="$(date +%s)"

# No Plaid proxy, no second server, no secrets, no OAuth callback. Tally's only
# external dependency is read-only IMAP access to the user's own inbox, which is
# configured in-app (Settings) and stored in the DB — nothing to inject here.
#
# Docker is skipped on purpose: the DS224+ Celeron is too slow to build the
# image in reasonable time, so we run uvicorn directly (same as Kindling).

echo "=== Deploying $APP ==="

mkdir -p "$DATA_DIR"
# Tally runs as you, so it can't save to files an earlier deploy with sudo left to root.
if [ -n "$(sudo find "$DATA_DIR" ! -user "$(id -u)" 2>/dev/null | head -1)" ]; then
  echo "   Taking back $DATA_DIR, which belonged to someone else"
  sudo chown -R "$(id -u):$(id -g)" "$DATA_DIR"
fi

# Ensure deps are present in whatever Python is active (this venv ran ClearSpend
# via Docker, so it has no fastapi/uvicorn until now).
echo "Ensuring dependencies..."
if [ -n "${VIRTUAL_ENV:-}" ] && find "$VIRTUAL_ENV" ! -user "$(id -u)" 2>/dev/null | grep -q .; then
  echo "   Taking back files in $VIRTUAL_ENV that belong to someone else"
  sudo chown -R "$(id -u):$(id -g)" "$VIRTUAL_ENV"
fi
python3 -m pip install -q -r requirements.txt

# Stop the running copy, whichever folder or container it was started from.
echo "Stopping the previous copy..."
sudo "$(command -v python3)" stop_running.py "$PORT" "$DATA_DIR"

echo "Starting uvicorn on port $PORT (data: $DATA_DIR)..."
TALLY_DATA_DIR="$DATA_DIR" TALLY_BUILD="$BUILD" nohup python3 -m uvicorn main:app \
  --host 0.0.0.0 --port "$PORT" > "$LOG" 2>&1 < /dev/null &
APP_PID=$!
echo "$APP started (PID $APP_PID)"

# Expose under /tally (Funnel strips the prefix before forwarding)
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
    # port. A bare 200 is not enough — that's exactly how /tally ended up
    # serving ClearSpend when both defaulted to 8300.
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
