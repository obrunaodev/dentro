#!/bin/sh
set -eu
# Compose file secrets can preserve host 0600 ownership; stage the application
# secret before the official image drops root, keeping its runtime copy in RAM.
mkdir -p /run/dentro
chmod 0700 /run/dentro
cat /run/secrets/app_password > /run/dentro/app_password
chmod 0600 /run/dentro/app_password
chown postgres:postgres /run/dentro /run/dentro/app_password
export APP_PASSWORD_FILE=/run/dentro/app_password
exec /usr/local/bin/docker-entrypoint.sh "$@"
