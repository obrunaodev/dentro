#!/bin/sh
set -eu
umask 077
mkdir -p /backups
while :; do
    free_kib=$(df -Pk /backups | awk 'NR==2 {print $4}')
    if [ "$free_kib" -lt 20971520 ]; then
        echo 'backup_skipped: less than 20 GiB free; preserve existing backups' >&2
    else
        stamp=$(date -u +%Y%m%dT%H%M%SZ)
        name="database-$stamp.dump"
        pg_amcheck --database="$PGDATABASE" --heapallindexed --jobs=2 > "/backups/integrity-$stamp.log" 2>&1
        pg_dump --format=custom --compress=6 --file="/backups/$name.partial"
        pg_restore --list "/backups/$name.partial" >/dev/null
        mv "/backups/$name.partial" "/backups/$name"
        (cd /backups && sha256sum "$name") > "/backups/$name.sha256"
        date +%s > /backups/last-success
        echo "backup_created: $name; archive listing and SHA-256 recorded; restore testing is separate"
    fi
    sleep 86400 &
    wait $!
done
