#!/bin/sh
# Read-only: find which S3 storage Dentro's live services use and how much it holds.
# Prints endpoint/bucket names and credential *file paths* only, never credential contents.
# Usage on iaia:  sh object_storage_probe.sh
set -u
IAIA_DB=dentro-rebuild-b11-autopreview-live-iaia-db-1
VPS_DB=dentro-rebuild-b11-deploy380f9ca-vps-db-1

echo "## S3 settings of running Dentro containers"
for c in $(docker ps -q --filter name=dentro); do
  name=$(docker inspect -f '{{.Name}}' "$c")
  vars=$(docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$c" | grep -E '^S3_[A-Z_]*(ENDPOINT|BUCKET)=' | tr '\n' ' ')
  creds=$(docker inspect -f '{{range .Mounts}}{{if or (eq .Destination "/run/secrets/public_storage") (eq .Destination "/run/secrets/private_storage")}}{{.Source}}->{{.Destination}} {{end}}{{end}}' "$c")
  [ -n "$vars$creds" ] && printf '%s\t%s\t%s\n' "$name" "$vars" "$creds"
done | sort

echo "## storage-like containers"
for c in $(docker ps -aq); do
  docker inspect -f '{{.Name}}	{{.State.Status}}	{{.Config.Image}}	cmd={{json .Config.Cmd}}	networks={{range $n, $_ := .NetworkSettings.Networks}}{{$n}} {{end}}	mounts={{range .Mounts}}{{.Type}}:{{if .Name}}{{.Name}}{{else}}{{.Source}}{{end}}->{{.Destination}} {{end}}' "$c"
done | grep -iE 'seaweed|minio|storage|objects|weed|s3' | grep -v '^/dentro-restorecheck'

echo "## volume sizes of storage containers (read through a throwaway container)"
for c in $(docker ps -q); do
  docker inspect -f '{{.Name}} {{.Config.Image}}' "$c" | grep -qiE 'seaweed|minio|storage|objects' || continue
  for v in $(docker inspect -f '{{range .Mounts}}{{if eq .Type "volume"}}{{.Name}} {{end}}{{end}}' "$c"); do
    size=$(docker run --rm --network none --entrypoint du -v "$v:/v:ro" "$(docker inspect -f '{{.Image}}' "$c")" -sh /v 2>/dev/null | cut -f1)
    printf '%s\t%s\t%s\n' "$(docker inspect -f '{{.Name}}' "$c")" "$v" "${size:-unreadable}"
  done
done

echo "## archived originals recorded by the live crawler database"
docker exec -u postgres "$IAIA_DB" psql -X -At -F ' | ' -d dentro_iaia -c \
  "SELECT storage_bucket, media_type, count(*), pg_size_pretty(sum(byte_count)::bigint), min(verified_at)::date, max(verified_at)::date
   FROM dentro_iaia_public_document_body GROUP BY 1, 2 ORDER BY 1, 2"

echo "## private uploads recorded by the live VPS database"
docker exec -u postgres "$VPS_DB" psql -X -At -F ' | ' -d dentro_vps -c \
  "SELECT count(*), count(content_digest), pg_size_pretty(coalesce(sum(byte_count), 0)::bigint), count(DISTINCT owner_id)
   FROM dentro_app_private_object"
