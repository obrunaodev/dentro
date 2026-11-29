# B1.1 isolated PostgreSQL foundation

This is the database-only rebuild foundation: two independent Compose projects,
not an API or browser. B1.2 owns the app/web shell and B1.3 owns application
migrations. No legacy Compose file, service, credential or volume is reused.

Each project contains one pinned PostgreSQL 16 Alpine container, a scoped volume
and an internal network. There are no published host ports. Separate deployment
hosts need only their own side's directory, never the other side's files.
The image must already be available locally; `pull_policy: never` prevents an
implicit download. The digest is the locally inspected official image revision.

## Private setup

Run from the repository root. Choose a fresh external directory whose parent
exists; paths accept letters, digits, slash, dot, underscore and hyphen.

```sh
python3 rebuild/infra/manage.py init --directory /tmp/dentro-b11-private
python3 rebuild/infra/manage.py config --directory /tmp/dentro-b11-private --side vps --instance local
python3 rebuild/infra/manage.py config --directory /tmp/dentro-b11-private --side iaia --instance local
python3 rebuild/infra/manage.py up --directory /tmp/dentro-b11-private --side vps --instance local
python3 rebuild/infra/manage.py up --directory /tmp/dentro-b11-private --side iaia --instance local
```

`init` creates owner-only 0700 directories and 0600 files, with independent
256-bit random admin and app secrets per side. It refuses to overwrite anything.
`compose.env` contains identity and secret file paths, never credential values.
Keep these files outside git and out of logs. On separate hosts copy only the
selected side directory under the same private parent path; validation and Compose
need no files from the other side. The launcher rejects missing settings, altered
identities, foreign secret references, unsafe permissions and malformed secrets
before starting Compose. Compose independently requires all four settings.

The names are `dentro-rebuild-b11-<instance>-vps` and
`dentro-rebuild-b11-<instance>-iaia`. Reuse the same instance and secret directory
for a restart. Secret files initialize a **new** data directory only; changing a
file is not credential rotation for an existing volume. Rotation is a later
explicit database operation. Local Compose secrets are file mounts, not an
external secrets manager.

The application roles are `dentro_vps_app` / `dentro_iaia_app`, each restricted to
its corresponding database. They have CONNECT and USAGE/CREATE in `public`, so
future migrations can create owned tables; they cannot create roles/databases or
bypass row security. There are no application tables at bootstrap. Administrator
passwords satisfy image initialization, but network administrator login is denied;
local administration requires the container's postgres OS identity.
A root entrypoint copies only that side's application secret into a postgres-owned
0600 file on a private RAM-backed mount before the official image drops root;
this avoids relying on Compose changing host file ownership. No application
process should receive the admin secret. It also copies the bootstrap into a
separate RAM-backed initialization directory with mode 0644, so the official
entrypoint sources it reliably even when Desktop bind mounts report inconsistent
execute permissions. The health check authenticates the app
role over TCP and executes `SELECT 1`.

## Verification and retained fixtures

```sh
python3 -m unittest discover -s rebuild/infra -p 'test_*.py' -v
python3 -m rebuild.infra.verify_runtime --directory /tmp/dentro-b11-private --instance local
python3 rebuild/infra/manage.py stop --directory /tmp/dentro-b11-private --side vps --instance local
python3 rebuild/infra/manage.py stop --directory /tmp/dentro-b11-private --side iaia --instance local
python3 rebuild/infra/manage.py up --directory /tmp/dentro-b11-private --side vps --instance local
python3 rebuild/infra/manage.py up --directory /tmp/dentro-b11-private --side iaia --instance local
python3 -m rebuild.infra.verify_runtime --directory /tmp/dentro-b11-private --instance local --after-restart
```

The runtime verifier uses the candidate's normal password-authenticated TCP entry
point. It checks actual PostgreSQL 16 execution, staged bootstrap permissions and
private RAM-backed credential ownership before and after restart.
It proves own login, denied opposite password/identity/database,
maintenance/template denial and denied role/database creation. It retains one row
in `public.b11_verification_fixture` per database. Repeated verification preserves
that row, and `--after-restart` checks its exact value. Tests never remove volumes
or fixtures. Stop only these named candidates when finished; existing workloads
are outside this tool's scope. Direct psql integration clients can run in the
corresponding candidate network with only that side's app credential.

Alternative considered: one container with two databases uses fewer resources,
but shares the administrator and failure boundary. Separate projects match the
approved host ownership split and permit independent lifecycle verification.

## Observed verification environment (2026-11-16)

Docker 24.0.7 / Compose 2.23.3-desktop.2 initially failed with full Docker storage.
After authorized unused build-cache cleanup, the actual pinned PostgreSQL 16.16
container exposed a Desktop bind execution permission failure during bootstrap.
The RAM-backed bootstrap copy fixes that failure; fresh instance
`review20261116b` boots both candidates and passes authenticated TCP isolation and
privilege checks. Both candidates were stopped and started through the normal
launcher; the runtime verifier then checked their original fixture bytes and
recreated private RAM-backed files successfully.
The partial `review20261116` VPS volume is retained separately;
never reuse it as a successfully bootstrapped database. Both instances use the
retained private configuration at `/tmp/dentro-b11-review20261116-2`.

## Whole-suite test run (refactor phase 0)

`run_suite.py` runs every `rebuild/**/test_*.py` and `tools/test_*.py` module, one at a time, against throwaway PostgreSQL 16 databases with all `app` and `iaia` migrations applied. It is offline: it never pulls images, the test network is created with `--internal` (no internet route), and the repository is mounted read-only. Before each module the `dentro_iaia`, `dentro_vps` and `dentro_empty` databases are recreated from migrated templates, so one module's rows cannot change another's result.

```sh
python3 rebuild/infra/run_suite.py --output /path/to/report.json
python3 rebuild/infra/run_suite.py --output /path/to/report.json --only listings.test_daily
```

The default test image is `dentro-ingestion-v2-cpu:test`, a local stand-in that has Poppler, Tesseract (por), Pillow, Docling and RapidOCR. The real iaia worker image is set on the host (`DENTRO_AUTOMATION_IMAGE`) and is not recorded in the repo; pass it with `--image` once it is available locally. The report records the commit, the number of uncommitted paths, both image IDs, per-module outcome and counts, and the output tail of every module that did not pass. Opt-in flags that need special hardware or candidates stay unset and are listed in the report.

## Host inventory (refactor phase 0)

`iaia_inventory.sh` is read-only. Run it on a host to list containers with their compose project, directory and image, Dentro container commands, images, the user crontab and timers, `~/dentro*` directories with their git revision, the bare git remotes and disk use. Values that look like keys, tokens, passwords or DSNs are masked.

```sh
sh iaia_inventory.sh > dentro-inventory-$(date +%Y%m%d).txt
```

## Live database backup (refactor phase 0)

`backup_live_databases.sh` backs up the two live rebuild databases found by the 2026-11-27 inventory — `dentro-rebuild-b11-deploy380f9ca-vps-db-1` (`dentro_vps`) and `dentro-rebuild-b11-autopreview-live-iaia-db-1` (`dentro_iaia`) — into `~/dentro-backups/rebuild/<UTC stamp>/`, then proves each dump restores.

For each database it:
- checks that the container is running and that free disk is at least three times the database size;
- runs `pg_dump -Fc` and `pg_dumpall --globals-only --no-role-passwords`. Both run in a short-lived container on the database's network, as the application role, with the password file mounted read-only from the path the database container uses. This keeps the dump outside the database container's 256 MB / 1 CPU limit;
- records SHA-256 checksums;
- restores both into a throwaway PostgreSQL from the same image, with no network and a temporary disk volume. It compares the restored table list with the live one and records restored row counts, then removes the throwaway container and volume.

A directory marked `COMPLETE` is a verified backup. A run that fails leaves no `COMPLETE` file.

```sh
sh backup_live_databases.sh
BACKUP_ROOT=/other/dir sh backup_live_databases.sh container:database [...]
```

Limits:
- Backups land on the same disk as the databases, so they protect against mistakes and bad deploys, not against loss of the machine. Copy them off iaia; Cisca's restic setup is a model.
- `pg_dump` holds one snapshot for the whole dump. Workers keep running, but a migration that needs an exclusive lock waits until the dump finishes.
- The script never deletes old backups; retention is a separate decision.
- The archived originals in object storage are not covered.

To run it daily at 04:30, add this crontab line on iaia (not installed by the script):

```
30 4 * * * /usr/bin/flock -n /home/iaia/dentro-backups/rebuild.lock /bin/sh /home/iaia/dentro-ops/backup_live_databases.sh >> /home/iaia/dentro-backups/rebuild.log 2>&1 # dentro-live-db-backup
```

## Live file snapshot (refactor phase 0)

Dentro's archived originals are files named by their SHA-256 digest in "retained" directories bind-mounted into the workers. The same is true of evidence, policies, MinIO's data directory (`dentro-preview23-public-storage`) and individually patched code files; only a few originals are recorded in `dentro_iaia_public_document_body`. `backup_live_files.sh` therefore snapshots whatever the running Dentro containers actually mount, into `~/dentro-backups/files/<UTC stamp>/`.

What it does:
- **Picks up what's mounted:** reads every bind mount of running `dentro*` containers into `mounts.tsv`. Mounts that are secrets, keys, sockets or model weights are skipped and listed in `skipped.tsv`.
- **Copies only changes:** the rsync copy keeps full source paths and hard-links files unchanged since the last `COMPLETE` snapshot, so a daily run only stores what changed. `.partial-*` files are excluded.
- **Checks space first:** the first run refuses to start without about 20% headroom.
- **Stays out of the workers' way:** it runs at low CPU and disk priority.
- **Checks content:** every copied file named by a 64-hex digest must hash to its name; mismatches go to `digest-mismatch.txt` and fail the run.
- **Marks the result:** `COMPLETE` on success, `PARTIAL` (exit 2) when rsync could not read some files, for example ones only root can read.

```sh
sh backup_live_files.sh
```

To run it daily at 04:50, after the database backup, add on iaia:

```
50 4 * * * /usr/bin/flock -n /home/iaia/dentro-backups/files.lock /bin/sh /home/iaia/dentro-ops/backup_live_files.sh >> /home/iaia/dentro-backups/files.log 2>&1 # dentro-live-file-backup
```

Same limits as the database backup: the snapshots sit on the same disk, nothing old is deleted, and secrets are not copied, so restoring also needs the deployment's secret files.
