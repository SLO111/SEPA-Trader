#!/usr/bin/env bash
# Automatic deploys (cron, every 5 minutes): when GitHub has new commits on main, pull them and rebuild.
# The new image is built while the old server keeps running; the switch waits until no long job runs
# (Regenerate, Ideas lab, the daily batch), so a deploy never cuts one off. A stuck job blocks it at most 3 hours.
set -euo pipefail
cd "$(dirname "$0")"
exec 9>/tmp/vnicorn-update.lock
flock -n 9 || exit 0  # an update is already running (or waiting for a job)
REPO="$(git rev-parse --show-toplevel)"
STAMP=.deployed-rev  # the commit the running server was built from
git -C "$REPO" fetch -q origin main
TARGET="$(git -C "$REPO" rev-parse origin/main)"
if [ "$(cat "$STAMP" 2>/dev/null || true)" = "$TARGET" ] && [ "${1:-}" != "--force" ]; then
  exit 0
fi
echo "$(date -u +%FT%TZ) deploying $(git -C "$REPO" rev-parse --short "$TARGET")"
git -C "$REPO" pull -q --ff-only origin main
sudo docker compose build app

busy() {  # the running server says whether a long job is in progress; no answer = not busy
  sudo docker compose exec -T app python -c "import json, urllib.request; print(json.load(urllib.request.urlopen('http://localhost:8000/api/busy', timeout=10))['busy'])" 2>/dev/null | grep -q True
}
WAIT_MAX=${WAIT_MAX:-10800}
WAIT_STEP=${WAIT_STEP:-30}
waited=0
while busy && [ "$waited" -lt "$WAIT_MAX" ]; do
  [ "$waited" -eq 0 ] && echo "$(date -u +%FT%TZ) a job is running: waiting before restarting"
  sleep "$WAIT_STEP"
  waited=$((waited + WAIT_STEP))
done

sudo docker compose up -d
echo "$TARGET" > "$STAMP"
sudo docker image prune -f >/dev/null 2>&1 || true
echo "$(date -u +%FT%TZ) done"
