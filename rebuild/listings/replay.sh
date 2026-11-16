#!/bin/sh
set -eu
root=$(CDPATH='' cd -- "$(dirname "$0")/../.." && pwd)
docker run --rm --pull never --platform linux/amd64 \
 --network dentro-rebuild-b11-review20261116b-iaia_database \
 --read-only --cap-drop ALL --security-opt no-new-privileges:true \
 --memory 192m --cpus 0.5 --pids-limit 64 --tmpfs /tmp:size=8m \
 --mount "type=bind,src=$root,dst=/repo,readonly" \
 --mount type=bind,src=/tmp/dentro-b11-review20261116-2/iaia/app_password,dst=/run/secrets/app_password,readonly \
 -e 'DATABASE_DSN=host=dentro-rebuild-b11-review20261116b-iaia-db-1 port=5432 dbname=dentro_iaia user=dentro_iaia_app' \
 -e DATABASE_PASSWORD_FILE=/run/secrets/app_password -e PYTHONDONTWRITEBYTECODE=1 \
 --workdir /repo --entrypoint python \
 sha256:088ccd1c558b4c72e255a3e8b548255f71a4561ab9207cabc29ec827821dd9d8 \
 -m rebuild.listings.runner rebuild/listings/fixtures/inputs.json \
 --source c31-cli-fixture --listing three-pages --replay-directory rebuild/listings/fixtures "$@"
