#!/bin/sh
# Runs tools/inlabs_checks.py on iaia (copy it to ~/dentro-inlabs-sample first). Reads the live database and the
# full-edital worker's artifacts; writes only under ~/dentro-inlabs-sample. Changes no container or table.
set -eu
S=$HOME/dentro-inlabs-sample
REL=$HOME/dentro-releases/release-20261129
DB=dentro-rebuild-b11-autopreview-live-iaia-db-1
WORKER=dentro-stabledailyedition-source-full-edital-1
mkdir -p "$S" && chmod 700 "$S"
q() { docker exec -u postgres "$DB" psql -X -At -d dentro_iaia -c "$1"; }
q "SELECT payload::text FROM dentro_iaia_date_range_checkpoint WHERE publication_day='2026-11-25' AND payload->>'adapter'='dou' ORDER BY jsonb_array_length(COALESCE(payload->'publications','[]'::jsonb)) DESC, attempt DESC LIMIT 1" > "$S/listing-2026-11-25.json"
q "SELECT json_build_object('id',candidate_id,'manifest',manifest)::text FROM dentro_iaia_daily_edition_intake WHERE source_kind='dou' AND state='captured'" > "$S/captured.jsonl"
echo "exported: listing $(wc -c < "$S/listing-2026-11-25.json") bytes, captured editais $(wc -l < "$S/captured.jsonl")"
ARTIFACTS=$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/artifacts"}}{{.Source}}{{end}}{{end}}' "$WORKER")
[ -n "$ARTIFACTS" ] || { echo "no /artifacts mount on $WORKER"; exit 1; }
docker run --rm -i --pull never --read-only --tmpfs /tmp:size=256m --user "$(id -u):$(id -g)" --entrypoint python \
  -v "$REL":/opt/dentro:ro -w /opt/dentro -e PYTHONPATH=/opt/dentro -e PYTHONDONTWRITEBYTECODE=1 \
  -v "$S":/work -v "$HOME/dentro-secrets/inlabs":/run/secrets/inlabs:ro -v "$ARTIFACTS":/artifacts:ro \
  dentro-documents:50f11e5 - "$@" < "$S/inlabs_checks.py"
