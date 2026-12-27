#!/bin/bash
set -e

# With sudo in front, everything this makes belongs to root, and the next
# git pull or pip stops with "Permission denied".
if [ "$(id -u)" = 0 ] && [ -n "${SUDO_USER:-}" ]; then
  echo "Run this without sudo: ./deploy.sh"
  echo "It asks for your password itself when it needs to."
  exit 1
fi
APP_DIR="$(cd "$(dirname "$0")" && pwd)"
echo "=== Bookworm Deploy ==="

# Takes back anything here that an earlier deploy with sudo left to root. The
# search needs sudo too: a folder of root's can't be looked into without it.
take_back() {
  local P
  for P in "$@"; do
    if [ -e "$P" ] || sudo test -e "$P"; then
      if [ -n "$(sudo find "$P" ! -user "$(id -u)" 2>/dev/null | head -1)" ]; then
        echo "   Taking back $P, which belonged to someone else"
        sudo chown -R "$(id -u):$(id -g)" "$P"
      fi
      sudo chmod -R u+rwX "$P"
    fi
  done
}
# The same for a folder whose contents belong to the containers: only itself.
take_back_folder() {
  if [ ! -O "$1" ]; then sudo chown "$(id -u):$(id -g)" "$1"; fi
}
take_back "$APP_DIR/frontend" "$APP_DIR/nginx" "$HOME/.npm"
take_back_folder "$APP_DIR"
cd "$APP_DIR"

# ── Settings and data live outside the code ─────────────────────────────────
# .env here is a link to settings.env in your home folder, and the library is
# kept outside the repo, so another copy or branch carries on where this one
# stopped. The first run moves them there.
PERSON_HOME="$HOME"
if [ -n "${SUDO_USER:-}" ]; then PERSON_HOME="$(eval echo "~$SUDO_USER")"; fi
KEEP="${BOOKWORM_HOME:-$PERSON_HOME/.bookworm}"
SETTINGS="$KEEP/settings.env"
mkdir -p "$KEEP"
take_back_folder "$KEEP"
chmod 700 "$KEEP" 2>/dev/null || true

setting() { sed -n "s/^$1=//p" "$SETTINGS" | tail -1 | tr -d '\r' | sed -e 's/[[:space:]]*$//' -e "s/^[\"']//" -e "s/[\"']$//"; }
set_setting() {
  { grep -v "^$1=" "$SETTINGS" || true; echo "$1=$2"; } > "$SETTINGS.new"
  cat "$SETTINGS.new" > "$SETTINGS"; rm "$SETTINGS.new"
}

# The copy that's running now, which may be another folder than this one.
FROM="$(sudo docker inspect -f '{{index .Config.Labels "com.docker.compose.project.working_dir"}}' bookworm-api 2>/dev/null || true)"
if [ -z "$FROM" ] || [ ! -d "$FROM" ]; then FROM="$APP_DIR"; fi

take_back "$SETTINGS"
if [ ! -e "$SETTINGS" ]; then
  if [ ! -e "$FROM/.env" ] && [ -e .env ]; then FROM="$APP_DIR"; fi
  if [ -e "$FROM/.env" ]; then
    echo "   Bringing settings over from $FROM"
    sudo cat "$FROM/.env" > "$SETTINGS"
  else
    echo "   Starting with the sample settings. Edit $SETTINGS and deploy again."
    cp .env.example "$SETTINGS"
    set_setting SECRET_KEY "$(od -An -tx1 -N32 /dev/urandom | tr -d ' \n')"
  fi
fi
chmod 600 "$SETTINGS" 2>/dev/null || true
if [ -e .env ] && [ ! -L .env ] && ! cmp -s .env "$SETTINGS"; then
  mv .env unused.env
  echo "   This folder had other settings. They're in unused.env; the ones in use are in $SETTINGS"
fi
ln -sfn "$SETTINGS" .env
PORT="$(setting PORT)"; PORT="${PORT:-3080}"
if [ "$(setting SECRET_KEY)" = "change-me-in-production" ]; then
  echo "   WARNING: SECRET_KEY in $SETTINGS is still the public sample, so anyone could sign in as you."
  echo "            Change it to something long and random. You'll need to sign in again once."
fi

# Moves a folder out of the code, if it's in there, and notes where it went.
move_out() {
  local VAR="$1" NAME="$2" NOW
  NOW="$(setting "$VAR")"
  case "${NOW:-./$NAME}" in
    /*) NOW="$NOW" ;;
    *)  NOW="${NOW:-./$NAME}"; NOW="$FROM/${NOW#./}" ;;
  esac
  case "$NOW/" in
    "$FROM"/*|"$APP_DIR"/*) ;;
    *) set_setting "$VAR" "$NOW"; return ;;       # already has a place of its own
  esac
  local TO
  if [ ! -e "$NOW" ]; then set_setting "$VAR" "$KEEP/$NAME"; return; fi
  # Only where it's a rename, not a copy: a library can be huge.
  for TO in "$KEEP/$NAME" "$(dirname "$(dirname "$FROM")")/bookworm-$NAME"; do
    if [ ! -e "$TO" ] && [ "$(stat -c %d "$NOW")" = "$(stat -c %d "$(dirname "$TO")")" ] && sudo mv "$NOW" "$TO"; then
      echo "   Moved $NOW to $TO"
      set_setting "$VAR" "$TO"
      return
    fi
  done
  echo "   WARNING: $NOW is still inside the code folder. Don't delete that folder."
  set_setting "$VAR" "$NOW"
}


echo "[1/4] Building frontend..."
cd "$APP_DIR/frontend"
if command -v npm &>/dev/null; then
  npm install
  npm run build
  # Bump the service-worker cache version every deploy: a changed sw.js is what
  # tells an installed copy to update. Done to the built file, not the one in
  # git, where it left a change that stopped the next git pull.
  sed -i "s/^const CACHE_NAME = \".*\";/const CACHE_NAME = \"bookworm-$(date +%s)\";/" "$APP_DIR/nginx/dist/sw.js"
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
# A copy started from a folder with another name isn't covered by that.
sudo docker rm -f bookworm-api bookworm-web bookshelf rreading-glasses rreading-glasses-db >/dev/null 2>&1 || true

# Now that nothing has the database open.
move_out DATA_PATH data
move_out BACKUP_PATH backups
if [ -n "$(setting DOWNLOADS_PATH)" ]; then move_out DOWNLOADS_PATH downloads; fi

# Create bind-mount host directories up front. Docker on Synology does NOT
# auto-create a missing bind-mount source; it aborts the whole `up` with
# "Bind mount failed: '<path>' does not exist".
DATA_DIR="$(setting DATA_PATH)"
for d in bookshelf/config books covers db; do
  mkdir -p "$DATA_DIR/$d" 2>/dev/null || sudo mkdir -p "$DATA_DIR/$d"
done
for d in "$(setting BACKUP_PATH)" "$(setting DOWNLOADS_PATH)"; do
  if [ -n "$d" ]; then mkdir -p "$d" 2>/dev/null || sudo mkdir -p "$d"; fi
done
# linuxserver-style images run as PUID:PGID and need to own their config dir.
PUID="$(setting PUID)"; PGID="$(setting PGID)"
sudo chown -R "${PUID:-1000}:${PGID:-1000}" "$DATA_DIR/bookshelf" 2>/dev/null || true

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
