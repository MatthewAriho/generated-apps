#!/usr/bin/env bash
# Puts the tools box in place: ./start.sh DATA_FOLDER   (deploy.sh does this)
# Builds only when what's in the box has changed, and restarts it only when
# something about it has, so an ordinary deploy doesn't stop a video half way.
set -euo pipefail
cd "$(dirname "$0")"
WORK="$1/work"
BOX=attic-tools

sum() { cat "$@" | sha256sum | cut -c1-12; }
IMAGE="$BOX:$(sum Dockerfile requirements.txt worker.py do.py)"
# Which box this is: what's in it, how it's started, and whose folder it works in.
NOW="$({ echo "$IMAGE $WORK $(id -u):$(id -g)"; cat run.sh; } | sum -)"

if ! sudo docker version > /dev/null 2>&1; then
  echo "Docker isn't answering. Check that Container Manager is installed and running in DSM."
  exit 1
fi

# The box runs as you. Folders it would have to make itself would be root's.
mkdir -p "$WORK/files" "$WORK/jobs"

running() { sudo docker inspect -f '{{.State.Running}} {{index .Config.Labels "attic"}}' "$BOX" 2>/dev/null || true; }
if [ "$(running)" = "true $NOW" ]; then
  echo "The file tools haven't changed, so they were left running."
  exit 0
fi

if ! sudo docker image inspect "$IMAGE" > /dev/null 2>&1; then
  if [ -z "$(sudo docker images -q "$BOX" 2>/dev/null)" ]; then
    echo "Building the file tools. The first time downloads about 650 MB and takes a while."
    echo "Attic is up already: only the Tools tab waits for this. They take 2.5 GB on the NAS."
  else
    echo "The file tools changed, so they're being built again..."
  fi
  sudo docker build -t "$IMAGE" .
fi

echo "Starting the file tools..."
sudo docker rm -f "$BOX" > /dev/null 2>&1 || true
rm -f "$WORK/jobs/alive.json"
sudo env BOX_NAME="$BOX" BOX_USER="$(id -u):$(id -g)" BOX_BUILD="$NOW" \
  bash run.sh "$IMAGE" "$WORK" --label "attic=$NOW" > /dev/null

for i in $(seq 1 60); do
  if grep -q "\"build\": *\"$NOW\"" "$WORK/jobs/alive.json" 2>/dev/null; then
    # Only now that the new one works: earlier versions of this image, 2.4 GB each.
    for OLD in $(sudo docker images --format '{{.Repository}}:{{.Tag}}' "$BOX" 2>/dev/null); do
      if [ "$OLD" != "$IMAGE" ]; then sudo docker rmi "$OLD" > /dev/null 2>&1 || true; fi
    done
    echo "The file tools are running."
    exit 0
  fi
  sleep 1
done
echo "The file tools didn't start. The end of their log:"
sudo docker logs --tail 15 "$BOX" 2>&1 || true
exit 1
