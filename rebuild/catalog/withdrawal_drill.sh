#!/bin/sh
# Withdraw the retained fixture, then deliver an immutable older revision as a new event.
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
    -v "$root/rebuild/catalog:/opt/catalog/rebuild/catalog:ro" publisher python -B -m rebuild.catalog.withdrawal "$@"
}
checkpoint() {
  sender snapshot --side iaia > "$report/$1-iaia.json"
  docker compose -f rebuild/catalog/compose.yaml run -T --rm --no-deps \
    -v "$root/rebuild/catalog:/opt/catalog/rebuild/catalog:ro" api python -B -m rebuild.catalog.withdrawal snapshot --side vps > "$report/$1-vps.json"
  curl --fail --silent --show-error --max-time 5 http://127.0.0.1:18123/api/catalog > "$report/$1-api.json"
}
checkpoint before
sender prepare-withdrawal > "$report/withdrawal.json"
sender send > "$report/withdrawal-sent.json"
checkpoint withdrawn
sender prepare-historical > "$report/historical.json"
checkpoint pending
sender send > "$report/historical-sent.json"
checkpoint stale
sender unauthorized > "$report/unauthorized.json"
sender conflict > "$report/conflict.json"
checkpoint rejected
python3 -B rebuild/catalog/verify_withdrawal.py "$report"
