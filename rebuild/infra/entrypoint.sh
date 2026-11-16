#!/bin/sh
set -eu
# Compose file secrets can preserve host 0600 ownership; stage the application
# secret before the official image drops root, keeping its runtime copy in RAM.
mkdir -p /run/dentro
chmod 0700 /run/dentro
cat /run/secrets/app_password > /run/dentro/app_password
chmod 0600 /run/dentro/app_password
chown postgres:postgres /run/dentro /run/dentro/app_password
# Desktop bind mounts can report executable access despite a 0644 host mode.
# A RAM-backed copy gives the official entrypoint a reliable sourced script.
cat /bootstrap-source.sh > /docker-entrypoint-initdb.d/10-bootstrap.sh
chmod 0644 /docker-entrypoint-initdb.d/10-bootstrap.sh
chown postgres:postgres /docker-entrypoint-initdb.d /docker-entrypoint-initdb.d/10-bootstrap.sh
export APP_PASSWORD_FILE=/run/dentro/app_password
exec /usr/local/bin/docker-entrypoint.sh "$@"
