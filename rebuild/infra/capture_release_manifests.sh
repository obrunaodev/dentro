#!/bin/sh
# Read-only: record which code each running Dentro container actually runs, so a redeploy from a tag can be
# compared with it file by file (rebuild/infra/match_releases.py). Changes nothing on the host.
#
# For every running container whose name starts with "dentro" it prints its mounts and the NAMES of its
# environment variables (never their values). For every directory or file mounted at or inside /opt/dentro
# it prints one line per code file: the git blob id (`git hash-object`) and the path relative to the tree.
#
# Usage on the host:  sh capture_release_manifests.sh > dentro-releases-$(date +%Y%m%d).txt
set -u
command -v git >/dev/null || { echo "git is required for git hash-object" >&2; exit 1; }

echo "## host"
hostname; date -u +%FT%TZ

echo "## containers: mounts and environment variable names"
for c in $(docker ps -q --filter name=dentro); do
  # Only the part before "=" of each variable is printed, inside the template, so no value leaves it.
  docker inspect -f '{{.Name}}	image={{.Image}}	mounts={{range .Mounts}}{{.Source}}->{{.Destination}}:{{if .RW}}rw{{else}}ro{{end}} {{end}}	env={{range .Config.Env}}{{index (split . "=") 0}} {{end}}' "$c"
done | sort

echo "## code under /opt/dentro, per mounted source"
for c in $(docker ps -q --filter name=dentro); do
  docker inspect -f '{{range .Mounts}}{{.Source}}	{{.Destination}}{{"\n"}}{{end}}' "$c"
done | awk -F '\t' '$2 == "/opt/dentro" || index($2, "/opt/dentro/") == 1' | sort -u |
while IFS="$(printf '\t')" read -r source destination; do
  echo "### source=$source destination=$destination"
  if [ -d "$source" ]; then
    # Code only: the trees also hold evidence and work files.
    list=$(mktemp)
    (cd "$source" && find rebuild tools migrations -type f \
        \( -name '*.py' -o -name '*.json' -o -name '*.sql' -o -name '*.sh' -o -name '*.yaml' -o -name '*.yml' -o -name '*.txt' \) \
        -not -path '*/__pycache__/*' 2>/dev/null | sort > "$list"
     # One git process for the whole tree; it prints the ids in the order of the paths it reads.
     git hash-object --stdin-paths < "$list" | paste - "$list")
    rm -f "$list"
  elif [ -f "$source" ]; then
    printf '%s\t%s\n' "$(git hash-object "$source")" "${destination#/opt/dentro/}"
  else
    echo "missing"
  fi
done
