#!/usr/bin/env bash
# Starts the tools box: ./run.sh IMAGE FOLDER [more docker options]
# No network, nothing of yours but the two folders it's handed, and not as root.
# Files come from anywhere, so a bad one must not be able to reach anything else.
set -euo pipefail
IMAGE="$1"; WORK="$2"; shift 2
CHIP=()
if [ -e /dev/dri/renderD128 ]; then
  CHIP=(--device /dev/dri:/dev/dri --group-add "$(stat -c %g /dev/dri/renderD128)")
fi
# Half the memory, so one big file can't slow the whole NAS down.
MEM=$(awk '/^MemTotal/ {m = int($2 / 2048); print (m < 900 ? 900 : m > 3000 ? 3000 : m)}' /proc/meminfo)
mkdir -p "$WORK/files" "$WORK/jobs"
exec docker run -d --name "${BOX_NAME:-attic-tools}" --restart unless-stopped --network none --read-only --cap-drop ALL \
  --security-opt no-new-privileges --memory "${MEM}m" --user "${BOX_USER:-$(id -u):$(id -g)}" --tmpfs /tmp \
  "${CHIP[@]}" -v "$WORK/files:/files:ro" -v "$WORK/jobs:/jobs" -e BUILD="${BOX_BUILD:-}" "$@" "$IMAGE"
