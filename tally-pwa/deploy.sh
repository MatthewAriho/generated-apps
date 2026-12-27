#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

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
BUILD="$(date +%s)"

# No Plaid proxy, no second server, no secrets, no OAuth callback. Tally's only
# external dependency is read-only IMAP access to the user's own inbox, which is
# configured in-app (Settings) and stored in the DB — nothing to inject here.
#
# Docker is skipped on purpose: the DS224+ Celeron is too slow to build the
# image in reasonable time, so we run uvicorn directly (same as Kindling).

echo "=== Deploying $APP ==="

mkdir -p "$DATA_DIR"

# Stamp the service-worker cache name with this deploy's timestamp so clients
# drop every older cache on activate (prevents stale app.js after a redeploy).
sed -i "s/const BUILD_ID = \"[^\"]*\";/const BUILD_ID = \"$BUILD\";/" static/sw.js

# Ensure deps are present in whatever Python is active (this venv ran ClearSpend
# via Docker, so it has no fastapi/uvicorn until now).
echo "Ensuring dependencies..."
python3 -m pip install -q -r requirements.txt

# Stop the running copy, whichever folder it was started from. This used to look
# for "--port=8310" while starting "--port 8310", so the old one never stopped,
# the new one couldn't have the port, and the old one answered the health check.
running() { pgrep -f "uvicorn main:app.*--port[= ]$PORT( |\$)" || true; }
echo "Stopping the previous copy..."
for i in $(seq 1 15); do
  PIDS="$(running)"
  if [ -z "$PIDS" ]; then break; fi
  SIGNAL=TERM; if [ "$i" -gt 8 ]; then SIGNAL=KILL; fi
  # Someone else's (started with sudo, say) needs sudo to stop.
  kill -$SIGNAL $PIDS 2>/dev/null || sudo kill -$SIGNAL $PIDS 2>/dev/null || true
  sleep 1
done
if [ -n "$(running)" ]; then echo "ERROR: the previous copy won't stop: process $(running)"; exit 1; fi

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
