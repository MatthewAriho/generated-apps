#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

APP=tally
# 8300 is ClearSpend's port (its Docker container holds it). Tally MUST NOT reuse
# it: a pkill can't free a Docker-held port, so Tally would fail to bind, and the
# health check below would get a 200 from ClearSpend and funnel /tally to the
# wrong app. Keep this unique per app.
PORT=8310
DATA_DIR="${TALLY_DATA_DIR:-$HOME/.tally}"

# No Plaid proxy, no second server, no secrets, no OAuth callback. Tally's only
# external dependency is read-only IMAP access to the user's own inbox, which is
# configured in-app (Settings) and stored in the DB — nothing to inject here.
#
# Docker is skipped on purpose: the DS224+ Celeron is too slow to build the
# image in reasonable time, so we run uvicorn directly (same as Kindling).

echo "=== Deploying $APP ==="

# Stop any previous instance on this port
pkill -f "uvicorn main:app.*--port=$PORT" 2>/dev/null || true
sleep 1

mkdir -p "$DATA_DIR"

# Stamp the service-worker cache name with this deploy's timestamp so clients
# drop every older cache on activate (prevents stale app.js after a redeploy).
sed -i "s/const BUILD_ID = \"[^\"]*\";/const BUILD_ID = \"$(date +%s)\";/" static/sw.js

# Ensure deps are present in whatever Python is active (this venv ran ClearSpend
# via Docker, so it has no fastapi/uvicorn until now).
echo "Ensuring dependencies..."
python3 -m pip install -q -r requirements.txt

echo "Starting uvicorn on port $PORT (data: $DATA_DIR)..."
TALLY_DATA_DIR="$DATA_DIR" nohup python3 -m uvicorn main:app \
  --host 0.0.0.0 --port "$PORT" > /tmp/$APP.log 2>&1 &
APP_PID=$!
echo "$APP started (PID $APP_PID)"

# Expose under /tally (Funnel strips the prefix before forwarding)
sudo tailscale funnel --bg --set-path /$APP http://127.0.0.1:$PORT

echo "Waiting for health..."
for i in $(seq 1 60); do
  BODY=$(curl -sf "http://127.0.0.1:$PORT/api/health" 2>/dev/null || true)
  if [ -n "$BODY" ]; then
    # Verify it's OUR app answering, not some other service that grabbed the
    # port. A bare 200 is not enough — that's exactly how /tally ended up
    # serving ClearSpend when both defaulted to 8300.
    case "$BODY" in
      *'"app":"'$APP'"'*)
        echo "=== $APP is live ==="
        echo "https://$(tailscale status --json | python3 -c 'import sys,json; print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))')/$APP/"
        exit 0 ;;
      *)
        echo "ERROR: port $PORT answered, but it is NOT $APP:"
        echo "   $BODY"
        echo "   Another service owns port $PORT. Change PORT in this script or stop it."
        exit 1 ;;
    esac
  fi
  sleep 1
done

echo "ERROR: health check timed out — see /tmp/$APP.log"
exit 1
