#!/bin/sh
# Read-only inventory of what runs Dentro on a host: containers, their compose origin and image,
# scheduled jobs, and deployment directories. Changes nothing. Values that look like credentials
# are masked. Usage on the host:  sh iaia_inventory.sh > dentro-inventory-$(date +%Y%m%d).txt
set -u
mask() { sed -E 's/((KEY|TOKEN|SECRET|PASSWORD|PASS|DSN|AUTH)[A-Z_]*[=:][ ]*)[^ "'"'"']+/\1***MASKED***/Ig'; }

echo "## host"
hostname; date -u +%FT%TZ; uname -srm

echo "## containers (all, including stopped)"
docker ps -a --format '{{.Names}}\t{{.State}}\t{{.Status}}\t{{.Image}}' | sort

echo "## compose origin per container"
for c in $(docker ps -aq); do
  docker inspect -f '{{.Name}}	project={{index .Config.Labels "com.docker.compose.project"}}	service={{index .Config.Labels "com.docker.compose.service"}}	dir={{index .Config.Labels "com.docker.compose.project.working_dir"}}	files={{index .Config.Labels "com.docker.compose.project.config_files"}}	image={{.Image}}	restart={{.HostConfig.RestartPolicy.Name}}	restarts={{.RestartCount}}' "$c"
done | sort

echo "## container commands (Dentro only)"
for c in $(docker ps -aq --filter name=dentro); do
  docker inspect -f '{{.Name}}	{{json .Config.Cmd}}	{{json .Config.Entrypoint}}	workdir={{.Config.WorkingDir}}' "$c"
done | mask | sort

echo "## images (Dentro)"
docker images --format '{{.Repository}}:{{.Tag}}\t{{.ID}}\t{{.CreatedAt}}\t{{.Size}}' | grep -i dentro | sort

echo "## crontab of $(id -un)"
crontab -l 2>/dev/null | mask

echo "## systemd user timers"
systemctl --user list-timers --all --no-pager 2>/dev/null | head -40

echo "## Dentro directories under $HOME"
for d in "$HOME"/dentro*; do
  [ -d "$d" ] || continue
  if git -C "$d" rev-parse HEAD >/dev/null 2>&1; then
    rev="git=$(git -C "$d" rev-parse --short HEAD) dirty=$(git -C "$d" status --porcelain 2>/dev/null | wc -l)"
  else
    rev="not-a-git-checkout"
  fi
  printf '%s\t%s\t%s\t%s\n' "$d" "$(du -sh "$d" 2>/dev/null | cut -f1)" "$(stat -c %y "$d" 2>/dev/null | cut -d. -f1)" "$rev"
done

echo "## git remotes"
ls -d "$HOME"/git/*.git 2>/dev/null
for r in "$HOME"/git/*.git; do [ -d "$r" ] && git -C "$r" for-each-ref --format '%(refname:short) %(objectname:short) %(committerdate:iso)' refs/heads | sed "s|^|$r |"; done

echo "## disk"
df -h / "$HOME" 2>/dev/null

echo "## running Dentro containers: published ports, networks, mounts"
for c in $(docker ps -q --filter name=dentro); do
  docker inspect -f '{{.Name}}	ports={{range $p, $b := .NetworkSettings.Ports}}{{$p}}->{{range $b}}{{.HostIp}}:{{.HostPort}}{{end}} {{end}}	networks={{range $n, $_ := .NetworkSettings.Networks}}{{$n}} {{end}}	mounts={{range .Mounts}}{{.Type}}:{{if .Name}}{{.Name}}{{else}}{{.Source}}{{end}}->{{.Destination}} {{end}}' "$c"
done | sort

echo "## Docker volumes (Dentro) with size"
for v in $(docker volume ls -q | grep -i dentro); do
  printf '%s\t%s\n' "$v" "$(du -sh "$(docker volume inspect -f '{{.Mountpoint}}' "$v")" 2>/dev/null | cut -f1)"
done | sort

echo "## worker image contents (image of dentro-dailycatalog-source-recheck-1)"
img=$(docker inspect -f '{{.Image}}' dentro-dailycatalog-source-recheck-1 2>/dev/null)
echo "image=$img tags=$(docker image inspect -f '{{json .RepoTags}}' "$img" 2>/dev/null)"
[ -n "$img" ] && docker run --rm --network none --entrypoint sh "$img" -c \
  'python --version; pip freeze 2>/dev/null; for t in pdftotext tesseract curl; do command -v $t >/dev/null && echo "$t $($t --version 2>&1 | head -1)" || echo "$t absent"; done'

echo "## legacy backup container: recent log lines"
docker logs --tail 25 dentro-database-backup-1 2>&1 | mask

echo "## backup files under $HOME/dentro-backups (newest first)"
ls -lt "$HOME/dentro-backups" 2>/dev/null | head -15
