#!/bin/bash
set -e
PORT=3095
APP_DIR="$(cd "$(dirname "$0")" && pwd)"
echo "=== LiftLog Deploy ==="

# Docker on Synology will NOT create a missing bind-mount source; it aborts the
# whole `up` with "Bind mount failed". Create them first.
echo "[1/4] Ensuring data directories..."
DATA_DIR="${DATA_PATH:-$APP_DIR/data}"
case "$DATA_DIR" in ./*) DATA_DIR="$APP_DIR/${DATA_DIR#./}";; esac
mkdir -p "$DATA_DIR" "$DATA_DIR/media"

echo "[2/4] Stopping existing containers..."
cd "$APP_DIR"
sudo docker compose down --remove-orphans 2>/dev/null || true

echo "[3/4] Building and starting..."
sudo docker compose up -d --build --remove-orphans

echo "[4/4] Tailscale funnel..."
sudo tailscale funnel --bg --set-path /liftlog http://127.0.0.1:$PORT 2>/dev/null || \
  echo "   (funnel may already be configured)"

echo ""
echo "Waiting for server..."
for i in $(seq 1 30); do
  if curl -sf "http://127.0.0.1:$PORT/api/health" > /dev/null 2>&1; then
    echo ""
    echo "=== DEPLOYED ==="
    echo "Local:   http://localhost:$PORT/"
    echo "Tailnet: https://supersecretnas.tailc3a431.ts.net/liftlog/"
    exit 0
  fi
  printf "."
  sleep 2
done
echo ""
echo "Didn't respond in 60s. Check: sudo docker compose -f $APP_DIR/docker-compose.yml logs"
exit 1
