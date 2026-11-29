#!/bin/sh
# Back up Dentro's live PostgreSQL databases and prove each dump restores.
#
# For each CONTAINER:DATABASE it: takes a custom-format pg_dump (one consistent snapshot) plus
# the role definitions, records SHA-256 checksums, then restores both into a throwaway
# PostgreSQL started from the same image with no network, and compares the restored table list
# with the live one. It reads the live databases only; it stops, changes and deletes nothing.
#
# pg_dump runs in its own short-lived container on the database's network, not inside the
# database container: the live containers are limited to 256 MB and 1 CPU, and a dump sharing
# that limit could get a PostgreSQL process killed. It connects as the application role, which
# owns every table because migrations run as that role. The password file is mounted read-only
# from the path the database container itself uses and is never printed. Role definitions are
# dumped without password hashes; the real passwords stay in the deployment's secret files.
#
# Usage on iaia (defaults to the two live databases found on 2026-11-27):
#   sh backup_live_databases.sh
#   BACKUP_ROOT=/some/dir sh backup_live_databases.sh container:database [...]
set -eu

BACKUP_ROOT=${BACKUP_ROOT:-$HOME/dentro-backups/rebuild}
DEFAULT_TARGETS="dentro-rebuild-b11-deploy380f9ca-vps-db-1:dentro_vps dentro-rebuild-b11-autopreview-live-iaia-db-1:dentro_iaia"
TARGETS=${*:-$DEFAULT_TARGETS}
STAMP=$(date -u +%Y%m%dT%H%M%SZ)
RUN_DIR="$BACKUP_ROOT/$STAMP"
# Room for the compressed dump plus a full on-disk restored copy during the check.
SPACE_FACTOR=3

say() { printf '%s %s\n' "$(date -u +%H:%M:%S)" "$*"; }
fail() { say "FAIL: $*"; exit 1; }
sha256() { if command -v sha256sum >/dev/null; then sha256sum "$@"; else shasum -a 256 "$@"; fi; }
live_psql() { docker exec -u postgres "$1" psql -X -At -v ON_ERROR_STOP=1 -d "$2" -c "$3"; }

check_targets() {
  total=0
  for target in $TARGETS; do
    container=${target%%:*}; database=${target#*:}
    [ "$(docker inspect -f '{{.State.Running}}' "$container" 2>/dev/null)" = true ] || fail "$container is not running"
    size=$(live_psql "$container" "$database" "SELECT pg_database_size(current_database())")
    say "$container/$database: $(( size / 1048576 )) MiB on disk"
    total=$(( total + size ))
  done
  mkdir -p "$BACKUP_ROOT"
  free=$(( $(df -Pk "$BACKUP_ROOT" | awk 'NR==2 {print $4}') * 1024 ))
  [ "$free" -gt $(( total * SPACE_FACTOR )) ] || fail "only $(( free / 1048576 )) MiB free for $(( total / 1048576 )) MiB of databases"
}

client() {
  # Run a PostgreSQL client as the application role in a throwaway container on the database network.
  container=$1; shift
  network=$(docker inspect -f '{{range $n, $_ := .NetworkSettings.Networks}}{{$n}} {{end}}' "$container" | awk '{print $1}')
  secret=$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/run/secrets/app_password"}}{{.Source}}{{end}}{{end}}' "$container")
  role=$(docker exec "$container" printenv APP_ROLE 2>/dev/null || true)
  [ -n "$network" ] && [ -n "$secret" ] && [ -n "$role" ] || fail "cannot find network, app secret or role of $container"
  docker run --rm --network "$network" --memory 1g --cpus 1 -v "$secret:/run/app_password:ro" \
    -e PGHOST="$container" -e PGUSER="$role" --entrypoint sh "$(docker inspect -f '{{.Image}}' "$container")" \
    -c 'PGPASSWORD=$(cat /run/app_password) exec "$@"' sh "$@"
}

dump_one() {
  container=$1; database=$2; prefix="$RUN_DIR/$container"
  say "dumping $container/$database"
  client "$container" pg_dump -d "$database" -Fc -Z 6 > "$prefix.dump.partial"
  mv "$prefix.dump.partial" "$prefix.dump"
  client "$container" pg_dumpall -l "$database" --globals-only --no-role-passwords > "$prefix.globals.sql"
  live_psql "$container" "$database" \
    "SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY 1" > "$prefix.live-tables.txt"
  docker inspect -f '{{.Image}}' "$container" > "$prefix.image"
  (cd "$RUN_DIR" && sha256 "$container.dump" "$container.globals.sql" > "$container.sha256")
}

restore_check() {
  container=$1; database=$2; prefix="$RUN_DIR/$container"; check="dentro-restorecheck-$STAMP-$$"
  image=$(cat "$prefix.image")
  # Restore onto disk, not RAM: this host is shared and a database can be large.
  docker volume create "$check" >/dev/null
  trap 'docker rm -f "$check" >/dev/null 2>&1; docker volume rm "$check" >/dev/null 2>&1 || true' EXIT
  docker run -d --name "$check" --network none -v "$check:/var/lib/postgresql/data" \
    -e POSTGRES_PASSWORD="$(od -An -N16 -tx1 /dev/urandom | tr -d ' \n')" "$image" >/dev/null
  ready=0
  for _ in $(seq 1 60); do
    docker exec "$check" pg_isready -U postgres -h 127.0.0.1 >/dev/null 2>&1 && { ready=1; break; }
    sleep 1
  done
  [ "$ready" = 1 ] || fail "restore-check PostgreSQL did not start"
  # "role postgres already exists" is expected; every other role must be created.
  docker exec -i -u postgres "$check" psql -X -q -d postgres < "$prefix.globals.sql" > /dev/null 2>"$prefix.globals-restore.log" || true
  docker exec -u postgres "$check" createdb "$database"
  docker exec -i -u postgres "$check" pg_restore --exit-on-error -d "$database" < "$prefix.dump" \
    2> "$prefix.restore.log" || fail "pg_restore failed for $container (see $prefix.restore.log)"
  docker exec -u postgres "$check" psql -X -At -d "$database" \
    -c "SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY 1" > "$prefix.restored-tables.txt"
  docker exec -u postgres "$check" psql -X -At -d "$database" -c \
    "SELECT string_agg(format('SELECT %L, count(*) FROM public.%I', tablename, tablename), ' UNION ALL ' ORDER BY tablename) FROM pg_tables WHERE schemaname='public'" \
    | docker exec -i -u postgres "$check" psql -X -At -F ' ' -d "$database" > "$prefix.restored-rows.txt"
  docker rm -f "$check" >/dev/null; docker volume rm "$check" >/dev/null; trap - EXIT
  cmp -s "$prefix.live-tables.txt" "$prefix.restored-tables.txt" || fail "restored tables differ from live for $container"
  say "restore check passed: $(wc -l < "$prefix.restored-tables.txt") tables, $(awk '{s+=$2} END {print s+0}' "$prefix.restored-rows.txt") rows"
}

main() {
  check_targets
  umask 077
  mkdir -p "$RUN_DIR"
  for target in $TARGETS; do
    container=${target%%:*}; database=${target#*:}
    dump_one "$container" "$database"
    restore_check "$container" "$database"
  done
  du -sh "$RUN_DIR"/*.dump | sed 's/^/  /'
  touch "$RUN_DIR/COMPLETE"
  say "backup complete: $RUN_DIR"
}

main
