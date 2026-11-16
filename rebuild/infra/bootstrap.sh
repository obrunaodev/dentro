#!/bin/sh
set -eu
# Official entrypoint sources this file as postgres; never echo secret values.
case "$POSTGRES_DB:$APP_ROLE" in
  dentro_vps:dentro_vps_app|dentro_iaia:dentro_iaia_app) ;;
  *) echo 'Invalid database identity' >&2; exit 1 ;;
esac
app_password=$(cat "${APP_PASSWORD_FILE:-/run/secrets/app_password}")
case "$app_password" in
  ''|*[!a-f0-9]*) echo 'Invalid application secret' >&2; exit 1 ;;
esac
[ "${#app_password}" -eq 64 ] || exit 1
export B11_APP_PASSWORD="$app_password"
psql --username postgres --dbname "$POSTGRES_DB" --set ON_ERROR_STOP=1 \
  --set app_role="$APP_ROLE" \
  --set database="$POSTGRES_DB" <<'SQL'
\set app_password `printf '%s' "$B11_APP_PASSWORD"`
CREATE ROLE :"app_role" LOGIN PASSWORD :'app_password' NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
REVOKE ALL ON DATABASE :"database" FROM PUBLIC;
GRANT CONNECT ON DATABASE :"database" TO :"app_role";
REVOKE ALL ON DATABASE postgres FROM PUBLIC;
REVOKE ALL ON DATABASE template1 FROM PUBLIC;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE, CREATE ON SCHEMA public TO :"app_role";
SQL
unset app_password B11_APP_PASSWORD
