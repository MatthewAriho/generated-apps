#!/bin/bash
# Letters PWA — deploy locally on the NAS
set -e

PORT=8400
APP_DIR="$(cd "$(dirname "$0")" && pwd)"

echo "=== Letters PWA Deploy ==="

echo "[1/3] Stopping existing container..."
cd "$APP_DIR"
sudo docker compose down 2>/dev/null || true

echo "[2/3] Starting container..."
sudo docker compose up -d

echo "[3/3] Setting up tailscale funnel (strips /letters prefix)..."
sudo tailscale funnel --bg --set-path /letters http://127.0.0.1:$PORT 2>/dev/null || \
  echo "   (tailscale funnel may already be configured)"

echo ""
echo "Waiting for server to start..."
for i in $(seq 1 30); do
  # health check hits the container directly — UNPREFIXED
  if curl -sf http://127.0.0.1:$PORT/api/health > /dev/null 2>&1; then
    echo ""
    echo "=== DEPLOYED ==="
    echo "Local:    http://localhost:$PORT"
    echo "App:      https://supersecretnas/letters/"
    echo "Control:  https://supersecretnas/letters/admin"
    echo ""
    exit 0
  fi
  printf "."
  sleep 2
done

echo ""
echo "Server didn't respond in 60s. Check with:"
echo "  docker compose -f $APP_DIR/docker-compose.yml logs"
exit 1
