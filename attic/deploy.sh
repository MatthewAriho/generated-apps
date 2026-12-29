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

APP=attic
# In the registry in CLAUDE.md. No two apps may share one.
PORT=8330
# Tailscale only: this one is never put on Funnel, which anyone can reach.
HTTPS=8443
# Your data and settings, outside the code: any copy or branch of the repo uses them.
DATA_DIR="${ATTIC_DATA_DIR:-$HOME/.attic}"
LOG="$DATA_DIR/server.log"
# The server puts this in sw.js as it sends it, so phones drop older saved files.
# Writing it into the file here left a change that stopped the next git pull.
BUILD="$(date +%s)"

# Not in Docker: the DS224+ is slow to build an image, so this runs uvicorn directly.
# Only the file tools are (tools/start.sh), because the NAS doesn't have them.

echo "=== Deploying $APP ==="

# Who may open it: the account this NAS is signed in to Tailscale with.
OWNER=$(tailscale status --json 2>/dev/null | python3 -c '
import json, sys
try: s = json.load(sys.stdin)
except ValueError: s = {}
me = s.get("Self") or {}
print("" if me.get("Tags") else ((s.get("User") or {}).get(str(me.get("UserID"))) or {}).get("LoginName", ""))')
if [ -z "$OWNER" ]; then
  echo "ERROR: couldn't tell whose NAS this is, so Attic would let nobody in."
  echo "   Check that 'tailscale status' works. A NAS signed in with a tag instead of your account won't do."
  exit 1
fi

# True if port 8443 is open to the internet.
public() {
  sudo tailscale serve status --json 2>/dev/null | python3 -c '
import json, sys
try: s = json.load(sys.stdin)
except ValueError: s = {}
sys.exit(not any(on and at.endswith(":" + sys.argv[1]) for at, on in (s.get("AllowFunnel") or {}).items()))' "$HTTPS"
}
stop_if_public() {
  if public; then
    echo "ERROR: port $HTTPS is open to the internet through Funnel. Attic can move and delete your files, so it won't use it."
    echo "   Close it with: sudo tailscale funnel --https=$HTTPS off"
    exit 1
  fi
}
stop_if_public

mkdir -p "$DATA_DIR"
# Attic runs as you, so it can't save to files an earlier deploy with sudo left to root.
if [ -n "$(sudo find "$DATA_DIR" ! -user "$(id -u)" 2>/dev/null | head -1)" ]; then
  echo "   Taking back $DATA_DIR, which belonged to someone else"
  sudo chown -R "$(id -u):$(id -g)" "$DATA_DIR"
fi

chmod 700 "$DATA_DIR"  # the keys to your Google accounts are in here

# Part of the address Tailscale uses inside the NAS, so nothing else on it can pretend to be you.
KEY_FILE="$DATA_DIR/key"
if [ ! -s "$KEY_FILE" ]; then
  (umask 077; python3 -c 'import secrets; print(secrets.token_hex(24))' > "$KEY_FILE")
fi
KEY=$(cat "$KEY_FILE")

# Where files go. ATTIC_ARCHIVE_DIR=/somewhere ./deploy.sh changes it, once.
if [ -n "${ATTIC_ARCHIVE_DIR:-}" ]; then
  echo "$ATTIC_ARCHIVE_DIR" > "$DATA_DIR/archive-dir"
fi
ARCHIVE=$(cat "$DATA_DIR/archive-dir" 2>/dev/null || echo /volume1/Attic)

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
ATTIC_DATA_DIR="$DATA_DIR" ATTIC_BUILD="$BUILD" ATTIC_ARCHIVE_DIR="$ARCHIVE" ATTIC_KEY="$KEY" ATTIC_OWNER="$OWNER" \
  nohup python3 -m uvicorn main:app --host 127.0.0.1 --port "$PORT" --no-access-log > "$LOG" 2>&1 < /dev/null &
APP_PID=$!
echo "$APP started (PID $APP_PID)"

# Only your own devices, through Tailscale (it takes /attic off, and we add the key)
sudo tailscale serve --bg --https=$HTTPS --set-path /$APP "http://127.0.0.1:$PORT/$KEY" > /dev/null
stop_if_public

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
        echo "https://$(tailscale status --json | python3 -c 'import sys,json; print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))'):$HTTPS/$APP/"
        echo "It opens only on devices signed in to Tailscale as $OWNER."
        if [ ! -d "$ARCHIVE" ]; then
          echo "There's no $ARCHIVE yet. In DSM: Control Panel, Shared Folder, Create, and name it Attic."
        elif [ ! -w "$ARCHIVE" ]; then
          echo "You ($(id -un)) can't write in $ARCHIVE. In DSM: Control Panel, Shared Folder, Attic, Edit, Permissions."
        fi
        # In Docker, unlike Attic itself. Attic works without them, so trouble here isn't a failed deploy.
        if ! bash tools/start.sh "$DATA_DIR"; then
          echo "Attic is live, but its Tools tab won't work until this is put right. Then run ./deploy.sh again."
        fi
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
