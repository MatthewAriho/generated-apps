#!/bin/bash
set -e
PORT=3080
APP_DIR="$(cd "$(dirname "$0")" && pwd)"
echo "=== Bookworm Deploy ==="

# Create bind-mount host directories up front. Docker on Synology does NOT
# auto-create a missing bind-mount source; it aborts the whole `up` with
# "Bind mount failed: '<path>' does not exist". This bit us when the readarr
# volume was replaced by data/bookshelf/config.
echo "[0/4] Ensuring data directories exist..."
DATA_DIR="${DATA_PATH:-$APP_DIR/data}"
case "$DATA_DIR" in ./*) DATA_DIR="$APP_DIR/${DATA_DIR#./}";; esac
for d in bookshelf/config books covers db; do
  mkdir -p "$DATA_DIR/$d"
done
mkdir -p "${BACKUP_PATH:-$APP_DIR/backups}"
# linuxserver-style images run as PUID:PGID and need to own their config dir.
sudo chown -R "${PUID:-1000}:${PGID:-1000}" "$DATA_DIR/bookshelf" 2>/dev/null || true

echo "[1/4] Building frontend..."
cd "$APP_DIR/frontend"
if command -v npm &>/dev/null; then
  # Fix ownership — Docker/Claude may create files as root
  sudo chown -R "$(whoami)" "$APP_DIR/frontend" "$APP_DIR/nginx" 2>/dev/null || true
  npm install
  # Bump the service-worker cache version every deploy. A changed sw.js is what
  # makes the browser detect a new SW; the in-app `controllerchange` handler
  # then auto-reloads clients to the fresh bundle. Epoch seconds => unique and
  # monotonically increasing. The `^const CACHE_NAME` anchor targets only that
  # one line.
  SW_FILE="$APP_DIR/frontend/public/sw.js"
  NEW_SW_VER="bookworm-$(date +%s)"
  sed -i "s/^const CACHE_NAME = \".*\";/const CACHE_NAME = \"$NEW_SW_VER\";/" "$SW_FILE"
  echo "   SW cache version -> $NEW_SW_VER"
  npm run build
  echo "   Frontend built to nginx/dist/"
else
  echo "   npm not found, using existing dist/"
fi

echo "[2/4] Stopping existing containers..."
cd "$APP_DIR"
# --remove-orphans is required: when a service is removed from this compose file
# (e.g. readarr -> bookshelf), its container is NOT stopped by a plain `down`.
# It keeps running and holds the host port, so the replacement fails to bind
# with "port is already allocated".
sudo docker compose down --remove-orphans 2>/dev/null || true

echo "[3/4] Building and starting containers..."
sudo docker compose up -d --build --remove-orphans

echo "[4/4] Setting up tailscale funnel..."
sudo tailscale funnel --bg --set-path /bookworm http://127.0.0.1:$PORT 2>/dev/null || \
  echo "   (tailscale funnel may already be configured)"

echo ""
echo "Waiting for server to start..."
for i in $(seq 1 30); do
  if curl -sf http://127.0.0.1:$PORT/api/health 2>/dev/null | grep -Eq '"app": ?"bookworm"'; then
    echo ""
    echo "=== DEPLOYED ==="
    echo "Local:    http://localhost:$PORT/bookworm/"
    echo "Tailnet:  https://supersecretnas.tailc3a431.ts.net/bookworm/"
    exit 0
  fi
  printf "."
  sleep 2
done
echo ""
echo "Server didn't respond in 60s. Check logs:"
echo "  sudo docker compose -f $APP_DIR/docker-compose.yml logs"
exit 1
