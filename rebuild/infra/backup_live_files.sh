#!/bin/sh
# Snapshot every host file and directory mounted into running Dentro containers.
#
# Dentro's archived originals, evidence, policies, MinIO data and even patched code files live
# in temporary directories bind-mounted into the containers. This follows what is actually
# mounted at run time, so a new deploy directory is picked up without editing the script.
#
# Each run writes BACKUP_ROOT/<UTC stamp>/: an rsync copy that hard-links files unchanged since
# the previous complete snapshot (so a daily run stores only what changed), a manifest of which
# container mounts what, and a check that every copied file named by a SHA-256 digest still
# hashes to its name (except in caches named by a key digest, see KEYED). Credential, key,
# socket and model-weight mounts are skipped on purpose.
# It reads the sources only; it never stops, changes or deletes anything there.
#
# Usage on iaia:  sh backup_live_files.sh
set -eu

BACKUP_ROOT=${BACKUP_ROOT:-$HOME/dentro-backups/files}
NAME_FILTER=${NAME_FILTER:-dentro}
STAMP=$(date -u +%Y%m%dT%H%M%SZ)
RUN_DIR="$BACKUP_ROOT/$STAMP"
# Destinations or sources matching this are secrets, sockets or large model weights.
SKIP='/run/secrets|/run/archive-keys|credential|password|token|/keys($|/)|/ipc($|/)|\.gguf$|\.sock$|/scout-credentials'
# Caches whose files are named by the digest of a lookup key (a URL, or a PDF checksum plus page
# and OCR runtime), not of their content, and are rewritten in place. They are listed by name so
# that any other folder of digest-named files that stops matching still fails the check.
KEYED='/\.(edition-screen|dom-es-shared|sp-doe-shared)/'

say() { printf '%s %s\n' "$(date -u +%H:%M:%S)" "$*"; }
fail() { say "FAIL: $*"; exit 1; }

collect_mounts() {
  # container<TAB>source<TAB>destination for every bind mount of a running matching container
  for c in $(docker ps -q --filter "name=$NAME_FILTER"); do
    docker inspect -f '{{$n := .Name}}{{range .Mounts}}{{if eq .Type "bind"}}{{$n}}	{{.Source}}	{{.Destination}}{{println}}{{end}}{{end}}' "$c"
  done | sed '/^$/d; s#^/##' | sort -u
}

previous_snapshot() {
  for dir in $(ls -1d "$BACKUP_ROOT"/2*/ 2>/dev/null | sort -r); do
    [ -f "$dir/COMPLETE" ] && { printf '%s' "${dir%/}"; return 0; }
  done
  return 0
}

verify_digest_names() {
  # Files named by a 64-hex digest are content-addressed; a mismatch means a damaged copy.
  # Hash in batches (one sha256 process per many files), then compare each hash with its name.
  if command -v sha256sum >/dev/null; then hasher="sha256sum"; else hasher="shasum -a 256"; fi
  grep -E '/[0-9a-f]{64}$' "$RUN_DIR/transferred.txt" | grep -Ev "$KEYED" | sed "s#^#$RUN_DIR/files#" | tr '\n' '\0' \
    | xargs -0 -r $hasher > "$RUN_DIR/digests.txt" 2>> "$RUN_DIR/digest-errors.txt" || true
  awk '{ hash = $1; path = substr($0, 67); name = path; sub(/.*\//, "", name); if (hash != name) print path }' \
    "$RUN_DIR/digests.txt" > "$RUN_DIR/digest-mismatch.txt"
  checked=$(wc -l < "$RUN_DIR/digests.txt" | tr -d ' '); bad=$(wc -l < "$RUN_DIR/digest-mismatch.txt" | tr -d ' ')
  unread=$(wc -l < "$RUN_DIR/digest-errors.txt" | tr -d ' ')
  say "content-addressed files checked: $checked, mismatched: $bad, unreadable: $unread"
  [ "$bad" -eq 0 ]
}

main() {
  command -v rsync >/dev/null || fail "rsync is not installed"
  umask 077
  mkdir -p "$RUN_DIR/files"
  collect_mounts > "$RUN_DIR/mounts.tsv"
  grep -Ev "$SKIP" "$RUN_DIR/mounts.tsv" | cut -f2 | sort -u > "$RUN_DIR/sources.txt"
  grep -E "$SKIP" "$RUN_DIR/mounts.tsv" | cut -f2,3 > "$RUN_DIR/skipped.tsv" || true
  [ -s "$RUN_DIR/sources.txt" ] || fail "no mounted sources found for running '$NAME_FILTER' containers"
  say "$(wc -l < "$RUN_DIR/sources.txt" | tr -d ' ') sources from $(cut -f1 "$RUN_DIR/mounts.tsv" | sort -u | wc -l | tr -d ' ') containers; skipped $(wc -l < "$RUN_DIR/skipped.tsv" | tr -d ' ') secret/socket/model mounts"
  previous=$(previous_snapshot)
  link=""; [ -n "$previous" ] && link="--link-dest=$previous/files" && say "unchanged files hard-linked to $(basename "$previous")"
  if [ -z "$previous" ]; then
    # Only the first snapshot copies everything; later ones store changes only.
    need=$(tr '\n' '\0' < "$RUN_DIR/sources.txt" | xargs -0 du -sk 2>/dev/null | awk '{s+=$1} END {print s+0}')
    free=$(df -Pk "$BACKUP_ROOT" | awk 'NR==2 {print $4}')
    say "first snapshot needs about $((need / 1024)) MiB; $((free / 1024)) MiB free"
    [ "$free" -gt $((need + need / 5)) ] || fail "not enough free space for the first snapshot"
  fi
  # Low CPU and disk priority so the copy does not slow the running workers.
  low=""; command -v nice >/dev/null && low="nice -n 15"
  command -v ionice >/dev/null && low="$low ionice -c3"
  status=0
  : > "$RUN_DIR/transferred.raw"; : > "$RUN_DIR/rsync-errors.txt"
  while IFS= read -r source; do
    # -R keeps the full source path under files/, so link-dest finds the previous copy.
    # shellcheck disable=SC2086
    $low rsync -aR --numeric-ids --exclude '.partial-*' ${link:+"$link"} --out-format='/%n' \
      "$source" "$RUN_DIR/files/" >> "$RUN_DIR/transferred.raw" 2>> "$RUN_DIR/rsync-errors.txt" || status=$?
  done < "$RUN_DIR/sources.txt"
  sed 's#//*#/#g; /\/$/d' "$RUN_DIR/transferred.raw" > "$RUN_DIR/transferred.txt"; rm -f "$RUN_DIR/transferred.raw"
  say "files reported by rsync (new, changed, or linked): $(wc -l < "$RUN_DIR/transferred.txt" | tr -d ' ')"
  verify_digest_names || fail "some content-addressed copies do not match their names (see digest-mismatch.txt)"
  du -sh "$RUN_DIR" | sed 's/^/  run size (new data only when hard-linked): /'
  if [ "$status" -ne 0 ]; then
    say "PARTIAL: rsync exit $status; $(wc -l < "$RUN_DIR/rsync-errors.txt" | tr -d ' ') error lines in rsync-errors.txt (often files only root can read)"
    touch "$RUN_DIR/PARTIAL"
    exit 2
  fi
  touch "$RUN_DIR/COMPLETE"
  say "snapshot complete: $RUN_DIR"
}

# The test loads the functions without running a snapshot.
[ "${BACKUP_LIVE_FILES_NO_MAIN:-}" = 1 ] || main
