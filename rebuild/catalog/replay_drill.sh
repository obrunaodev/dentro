#!/bin/sh
# Append one revision and prove durable response-loss replay on the retained local candidate.
set -eu
: "${VPS_APP_PASSWORD_FILE:?required}"
: "${IAIA_APP_PASSWORD_FILE:?required}"
: "${TRANSFER_TOKEN_FILE:?required}"
: "${1:?pass a new evidence directory}"
mkdir "$1"
report=$(cd "$1" && pwd)
root=$(cd "$(dirname "$0")/../.." && pwd)
cd "$root"
sender() {
  docker compose -f rebuild/catalog/compose.yaml run -T --rm --no-deps \
    -v "$root/rebuild/catalog:/opt/catalog/rebuild/catalog:ro" publisher python -B -m rebuild.catalog.replay "$@"
}
receiver_snapshot() {
  docker exec -i dentro-rebuild-b21-local-api-1 python - snapshot --side vps < rebuild/catalog/replay.py
}
sender snapshot --side iaia > "$report/before-iaia.json"
receiver_snapshot > "$report/before-vps.json"
sender prepare > "$report/prepared.json"
sender lose > "$report/lost.json"
sender snapshot --side iaia > "$report/lost-iaia.json"
receiver_snapshot > "$report/lost-vps.json"
sender unauthorized > "$report/unauthorized.json"
receiver_snapshot > "$report/unauthorized-vps.json"
# Fresh process and signing time; the immutable envelope stays in the durable outbox.
sleep 2
sender retry > "$report/retried.json"
sender snapshot --side iaia > "$report/retried-iaia.json"
receiver_snapshot > "$report/retried-vps.json"
python3 rebuild/catalog/verify_replay.py "$report"
