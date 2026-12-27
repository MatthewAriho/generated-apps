#!/bin/bash
# CineQueue PWA — deploy locally on the NAS
set -e

# With sudo in front, everything this makes belongs to root, and the next
# git pull or pip stops with "Permission denied".
if [ "$(id -u)" = 0 ] && [ -n "${SUDO_USER:-}" ]; then
  echo "Run this without sudo: ./deploy.sh"
  echo "It asks for your password itself when it needs to."
  exit 1
fi

PORT=8100
APP_DIR="$(cd "$(dirname "$0")" && pwd)"

echo "=== CineQueue PWA Deploy ==="

cd "$APP_DIR"

# Settings and films live in your home folder, not next to the code, so another
# copy or branch of the repo picks up where this one stopped.
PERSON_HOME="$HOME"
if [ -n "${SUDO_USER:-}" ]; then PERSON_HOME="$(eval echo "~$SUDO_USER")"; fi
DATA_DIR="${CINEQUEUE_DATA_DIR:-$PERSON_HOME/.cinequeue}"
mkdir -p "$DATA_DIR"
# Left to root by an earlier deploy with sudo, it would look empty from here, and
# the old settings would be copied over the current ones.
for P in "$APP_DIR" "$DATA_DIR"; do
  if [ ! -O "$P" ]; then sudo chown "$(id -u):$(id -g)" "$P"; fi
done
chmod 700 "$DATA_DIR" 2>/dev/null || true
# Compose reads this file, so its commands work by hand too.
{ grep -v '^CINEQUEUE_DATA_DIR=' .env 2>/dev/null || true; echo "CINEQUEUE_DATA_DIR=$DATA_DIR"; } > new.env
mv new.env .env

# Which copy is running now? Older ones kept their settings in their own folder.
OLD="$(sudo docker ps -aq --filter label=com.docker.compose.service=cinequeue 2>/dev/null | head -1 || true)"
OLD_DIR=""
if [ -n "$OLD" ]; then
  OLD_DIR="$(sudo docker inspect -f '{{range .Mounts}}{{if eq .Destination "/app"}}{{.Source}}{{end}}{{end}}' "$OLD" 2>/dev/null || true)"
fi

# 1. Stop existing container if running
echo "[1/3] Stopping existing container..."
sudo docker compose down 2>/dev/null || true
if [ -n "$OLD" ]; then sudo docker rm -f "$OLD" >/dev/null 2>&1 || true; fi

# Bring the settings over the first time. Nothing already there is replaced, and
# the originals stay where they are.
if [ ! -e "$DATA_DIR/cinequeue.json" ]; then
  for FROM in "$OLD_DIR" "$APP_DIR"; do
    if [ -n "$FROM" ] && [ -e "$FROM/cinequeue.json" ]; then
      echo "   Bringing settings over from $FROM"
      for F in cinequeue.json cinequeue_movies.json cinequeue_downloads.json cinequeue_friends.json \
               cinequeue_decisions.json cinequeue_taste.json cinequeue_posters; do
        if [ -e "$FROM/$F" ] && [ ! -e "$DATA_DIR/$F" ]; then sudo cp -a "$FROM/$F" "$DATA_DIR/$F"; fi
      done
      break
    fi
  done
fi
if [ -e "$DATA_DIR/cinequeue.json" ]; then echo "   Using the settings in $DATA_DIR"
else echo "   No settings yet. Add them in the app; they will be kept in $DATA_DIR"; fi

# 2. Start container
echo "[2/3] Starting container..."
sudo docker compose up -d

# 3. Expose via tailscale funnel with path-based routing
# With network_mode: host the container listens directly on port 8100
echo "[3/3] Setting up tailscale funnel..."
sudo tailscale funnel --bg --set-path /cinequeue http://127.0.0.1:$PORT 2>/dev/null || \
  echo "   (tailscale funnel may already be configured)"

# Wait for server to be ready
echo ""
echo "Waiting for server to start..."
for i in $(seq 1 30); do
  if curl -sf http://127.0.0.1:$PORT/healthz 2>/dev/null | grep -q '"app":"cinequeue"'; then
    echo ""
    echo "=== DEPLOYED ==="
    echo "Local:    http://localhost:$PORT"
    echo "Tailnet:  https://supersecretnas:$PORT"
    echo ""
    echo "Open on your Pixel to install as PWA."
    exit 0
  fi
  printf "."
  sleep 2
done

echo ""
echo "Server didn't respond in 60s. Check with:"
echo "  docker compose -f $APP_DIR/docker-compose.yml logs"
exit 1
