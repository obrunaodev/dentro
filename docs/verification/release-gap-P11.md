# P11 — Verified recovery artifacts and bounded P12 procedure

**Preparation complete; no restore performed.** P10's 145 unique passing cases, log hashes, fixture hashes, original receipt and unchanged runtime trees were rechecked. No confirmed P10 defect required a repair. P11 began 14 November 2026 at 15:20:58 BRT with a 15:50:58 deadline. This phase only inspected evidence and prepared recovery; it did not start a database, migrate a schema or change an application/GPU service.

Preparation checks completed at 15:44:53 BRT. All five shell command blocks passed syntax checks; their restore/setup commands were **not executed**. The companion `release-gap-P11.json` records current artifact hashes, actual metadata, preflight capacity and the planned target. No new application test run is claimed for this documentation-only phase.

## What is actually recoverable

The retained baseline is a PostgreSQL **custom-format logical archive**, not the mutable physical working directory. The exact independent restore has not been demonstrated: the V12 report explicitly records successful decoding and hashing, followed by schema-36-to-56 upgrade/selection/catalog rollback on a different working copy. Those results do not establish recovery from this archive.

| Artifact | Verified identity |
| --- | --- |
| Archive | `/home/iaia/dentro-validation/v12-resume-20261113T153455Z/proof/schema36-baseline.dump` |
| Archive size/hash | 15,794,135,206 bytes; `d0ae1d642950826979e6927cd524816cc177423cdc1a5ef8b1a811f63218ef65` |
| Protected globals | Same directory, `schema36-globals.sql`; 667 bytes, mode 0600; `cbacb1fa6be1a281860bc86274ce9bac5a4a863c82f0d0d8793439ac2821b9d9` |
| Baseline counts/private fingerprints | Same directory, `before.json`; `b2b2f3e94d477a44f111023a43638b3cf32120fe699211987c3b6262999bc01a` |
| Original manifests | `schema36-baseline.sha256` and `schema36-globals.sha256`, beside the archive; both checks passed against the actual current bytes |
| Format/toolchain | Custom 1.15-0, gzip; archived database and dump client 16.14; installed `pg_restore`/`pg_dump` 16.14 |
| PostgreSQL image | `sha256:e684c11a6c7c127c1b7602063cc6a13db0a12b62dfd770d83936c089751d498d` |
| Registry digest | `postgres@sha256:e013e867e712fec275706a6c51c966f0bb0c93cfa8f51000f85a15f9865a28cb` |
| Compatible CPU application image | `sha256:649c8030b78d2cc335e3bdaaedb1fb309e5f2f1a8577006800ea544f309599d1` |
| Compatible source package | `/home/iaia/dentro-validation/v12-final-20261113T162716Z/release.tar.gz`; `91652d68386eb244156ad23142212412d6ba53002fdba0c9da00e9f6c48ff33b`; V12 source commit `9033bf7443ce14db763b31056709cc0934b3615f` |

The source image is the same immutable PostgreSQL image currently available on IAIA. No package/image download is required. The TOC header reports 565 entries; `pg_restore --list` exposes 561 item lines. There are 133 tables and 133 table-data items, 51 standalone indexes, 143 constraints, 87 foreign-key constraints, five sequences and five sequence-value items. The data section has exactly 138 entries: 133 tables plus those five sequence-value items, with no large-object payloads. Pre-data does not issue `CREATE SCHEMA public`, avoiding a default-public-schema collision.

The archive's database metadata specifies owner `dentro`, encoding UTF8, libc locale provider and `en_US.utf8`. Preserve those attributes; only the isolated target database name intentionally differs.

The already upgraded working directory is about 39,849,400,114 bytes. It is **not** a pristine baseline or an alternative restore target. Neither it nor any live volume may be overwritten.

## References and comparisons declared before restore

Baseline schema is 36, with 133 application tables. Compare **all** table counts against the private `before.json`; selected headline counts are:

| Table | Expected rows |
| --- | ---: |
| source_observations | 4,314,966 |
| worker_jobs | 4,536,389 |
| registry_sources | 344,675 |
| linked_resources | 112,698 |
| document_page_versions | 96,813 |
| source_document_versions | 16,384 |
| opportunities | 28 |
| users / user_region_preferences / user_collection_sources | 1 each |

Compare the seven private fingerprint groups from that same file: `users.id`, `collection_refresh_requests.user_id`, `documents.user_id`, `saved.user_id`, `sessions.user_id`, `user_collection_sources.user_id`, `user_region_preferences.user_id`. Reuse its canonical JSON/hash algorithm, but keep raw rows, password/session material and returned profile/preferences out of logs and Git. The historical observation witness is also recorded there and must match its stored byte count and MD5. A new logical cluster will have a different `system_identifier`; record it, but do not incorrectly require the old physical identifier.

The original selected PDF is digest `0000f8bc9c6d2c0bf7767c0ca4e77b7d9230dd2ddf7e9489f653f2d72410afd8`, page 1. Its retained V12 archive partition is:

`/home/iaia/dentro-validation/v12-final-20261113T162716Z/proof/source-archive`

Its exact key is `source_fb3dda4d8615872d6b2a07d9/0000f8bc9c6d2c0bf7767c0ca4e77b7d9230dd2ddf7e9489f653f2d72410afd8`. A fresh byte-hash check matched the recorded digest. P12 must find that same identity through restored `document_origins` and native-cache metadata, then verify the original bytes through a read-only mount. Do not substitute an unrelated PDF or re-extract/OCR it.

## Target and resource preflight

The following names were checked and do not yet exist; **they are planned, not deployed**:

- Root: `/home/iaia/dentro-validation/p12-recovery-20261114T182058Z`.
- Database container: `dentro-p12-recovery-20261114-db`.
- Database: `dentro_recovery`; bootstrap role: `p12_restore`.

Use `--network none` on the database, no published ports and no restart policy. A maintenance client may explicitly share only this container's network namespace to reach loopback; it must not join the live Docker network. No app entrypoint, scheduler, crawler or GPU worker is started. Restored queued jobs remain inert rows.

Observed preflight: 20 logical CPUs, about 46.4 GB available RAM and 639,078,416,384 bytes available on the NVMe filesystem. The operating allocation is **160 GiB**, allowing substantial space beyond the approximately 37.1 GiB working database for indexes, WAL and temporary files. This is a monitored budget, not a filesystem quota. Recheck free space immediately before P12; stop task-owned work if available space falls below 200 GiB or target growth exceeds its allocation. Never prune existing volumes, archives or services to make room.

Limits: database two CPUs/4 GiB RAM/512 MiB shared memory; client one CPU/768 MiB RAM; one restore session at a time. Suggested database settings: shared buffers 512 MiB, work memory 16 MiB, maintenance memory 256 MiB, one parallel maintenance worker, 12 connections, WAL target 2 GiB, compressed WAL and temporary-file limit 4 GiB per process. These settings do not make WAL or total disk growth hard-capped. Monitor actual usage and retain shutdown headroom.

All source archive, globals, source-code and original-file mounts are read-only. Only the new root's `pgdata` and `proof` subdirectories are writable. Give the root mode 0700. Bind the target receipt to the archive hash, globals hash, image IDs and database name before any restore command; refuse a collision or a different archive on resume.

The protected globals define one role, `dentro`, including SUPERUSER/INHERIT/LOGIN/REPLICATION/BYPASSRLS/CREATEDB/CREATEROLE and password material. Do **not** replay that file verbatim or expose its password. Recreate the owner role with its recorded non-authentication attributes but `NOLOGIN` and no password. Preserve table/sequence ownership and ACLs; do not silently use `--no-owner` or `--no-acl`. The changed LOGIN/password state is an explicit isolation exception, not an exact role-authentication recovery claim. The separate bootstrap role is target-only. Do not reuse live credentials.

## P12 execution recipe — not executed in P11

The variables below identify existing evidence and the planned fresh target. Run setup only after the collision, free-space and service-inventory checks; a resumed target must be authenticated from its existing receipt, not initialized again.

```sh
P12_ROOT=/home/iaia/dentro-validation/p12-recovery-20261114T182058Z
P12_DB=dentro-p12-recovery-20261114-db
P12_BASE=/home/iaia/dentro-validation/v12-resume-20261113T153455Z/proof
P12_IMAGE=sha256:e684c11a6c7c127c1b7602063cc6a13db0a12b62dfd770d83936c089751d498d

test ! -e "$P12_ROOT"
install -d -m 0700 "$P12_ROOT" "$P12_ROOT/pgdata" "$P12_ROOT/proof"
docker run -d --name "$P12_DB" --network none --restart no \
  --label dentro.phase=P12 --cpus 2 --memory 4g --shm-size 512m \
  --pids-limit 128 --stop-timeout 60 \
  --mount "type=bind,src=$P12_ROOT/pgdata,dst=/var/lib/postgresql/data" \
  -e POSTGRES_USER=p12_restore -e POSTGRES_DB=dentro_recovery \
  -e 'POSTGRES_INITDB_ARGS=--encoding=UTF8 --locale=en_US.utf8 --locale-provider=libc --data-checksums' \
  -e POSTGRES_HOST_AUTH_METHOD=trust \
  "$P12_IMAGE" postgres -c listen_addresses=127.0.0.1 \
  -c shared_buffers=512MB -c work_mem=16MB -c maintenance_work_mem=256MB \
  -c max_parallel_maintenance_workers=1 -c max_connections=12 \
  -c max_wal_size=2GB -c wal_compression=on -c temp_file_limit=4GB
```

The local trust setting is confined to an unpublished, isolated loopback namespace. Do not publish a port or attach a live network. Wait for the actual server PID 1 and readiness, then create the sealed owner role through target-only `psql -v ON_ERROR_STOP=1`. No original globals password is supplied. Record database owner/encoding/collation expectations before proceeding; retain any intentional target-name/bootstrap differences.

```sh
docker exec "$P12_DB" psql -X -U p12_restore -d dentro_recovery \
  -v ON_ERROR_STOP=1 \
  -c 'CREATE ROLE dentro NOLOGIN SUPERUSER INHERIT CREATEDB CREATEROLE REPLICATION BYPASSRLS' \
  -c 'ALTER DATABASE dentro_recovery OWNER TO dentro'
```

These statements are fresh-target setup only. On resume, verify the recorded role/owner attributes instead of issuing a duplicate CREATE.

Obtain the actual TOC from the immutable archive through a maintenance client. The command is read-only against source evidence:

```sh
docker run --rm --network none --read-only --cpus 1 --memory 256m \
  --mount "type=bind,src=$P12_BASE,dst=/archive,readonly" \
  "$P12_IMAGE" pg_restore --list /archive/schema36-baseline.dump \
  > "$P12_ROOT/proof/toc.list"
```

Create exact TOC allow-lists under the new proof directory: pre-data; one list per table-data entry; sequence-value entries; and ordered post-data entries. Derive IDs from this TOC and bind list hashes to the archive hash. Validate the 133 table-data names against `before.json`; stop on an unexpected item or large-object section. Do not select by an unrestricted table-name prefix.

Restore pre-data **once**, atomically. This is the concrete maintenance-client invocation; later stages change only the selected list/section and application name:

```sh
docker run --rm --network "container:$P12_DB" --read-only \
  --cpus 1 --memory 768m --pids-limit 64 \
  --mount "type=bind,src=$P12_BASE,dst=/archive,readonly" \
  --mount "type=bind,src=$P12_ROOT/proof,dst=/proof,readonly" \
  "$P12_IMAGE" timeout --signal=TERM --kill-after=15s 180 \
  pg_restore --exit-on-error --single-transaction --section=pre-data \
  --dbname='host=127.0.0.1 dbname=dentro_recovery user=p12_restore application_name=p12_predata' \
  /archive/schema36-baseline.dump
```

For table data, use `--section=data --use-list=/proof/lists/ENTRY.list` and a stage-specific application name. `ENTRY.list` denotes the exact generated TOC allow-list, not an existing file from this phase. Keep `--single-transaction`, omit parallel jobs and allow at most 900 seconds per table. Example verified TOC identities are 4601 for `users` data and 4603 for `worker_jobs` data; verify them against the bound TOC rather than treating them as a universal mapping.

For post-data, preserve TOC dependency order and restore a bounded object/list in a single transaction, with a 600-second maximum. Do not use `--clean`, drop/recreate existing targets, disable constraints to accept bad data, or initialize the application schema. Sequence-value restoration is separate, as explained below.

After a timeout, stop the task client and explicitly inspect only this target's `pg_stat_activity`. Cancel the exact `p12_*` backend; if it does not exit, terminate that task-owned backend and wait for rollback. Never assume killing the Docker client proves the server transaction has ended. Do not touch live database backends.

## Supported checkpoints and time budget

The custom format supports exact TOC selection, and `--single-transaction` makes an individual selected restore atomic; parallel jobs cannot be combined with that atomic mode. See [PostgreSQL 16 pg_restore documentation](https://www.postgresql.org/docs/16/app-pgrestore.html). These are object-level checkpoints, not a claim that an arbitrary interrupted full restore can resume.

P12 must enforce these restart rules:

1. **Pre-data:** commit its schema fingerprint only after successful completion. On resume, inspect the target catalog and binding first. A different/partial schema stops the run; never blindly replay pre-data over it.
2. **Table data:** check each immutable baseline row count after its atomic restore. A matching count in this task-only, writer-free target permits a skip even if a crash occurred after commit but before writing its external marker. Zero rows with a nonzero expectation permits a retry after confirmed rollback. A partial/excess count stops recovery; do not truncate it or append blindly. Empty tables require no COPY work. Do not allow concurrent independent writers to this target.
3. **Sequence values:** PostgreSQL sequence changes are [not transactionally rolled back](https://www.postgresql.org/docs/16/functions-sequence.html). Restore the five exact SET entries only after table data; repeating their archived literal values is safe because no application/writer runs. Verify `last_value` and `is_called`. Do not claim table-transaction rollback covers sequence state.
4. **Post-data:** skip an existing index/constraint only after checking its bound definition and validity. Missing objects can be restored in dependency order; a mismatch/invalid object stops the run. A stale progress file alone never proves completion.
5. **Verification:** all 133 counts, seven private groups, selected original bytes, owners/ACLs and compatible read results must pass. Record schema 36 separately from any future schema upgrade; no upgrade is needed for this recovery proof.

There is **no measured restore rate** for this exact archive. The earlier combined backup/decode/hash stage took about 2,055 seconds and is not a restore ETA. One 45-minute card is not guaranteed. Allocate at most 40 minutes to work and five to checkpoint/cleanup. Do not start a new object near the deadline; stop cleanly between completed objects. If a single large table cannot finish its 15-minute bound, retain the successful earlier objects and report the need for a larger supervised window; do not repeat the same timed-out restore each turn.

## Verification commands and compatible application reads

On the target only, these bounded queries must match the recorded baseline:

```sh
docker exec "$P12_DB" psql -X -U p12_restore -d dentro_recovery \
  -v ON_ERROR_STOP=1 -c 'SELECT max(version) FROM ingestion_schema_versions' \
  -c "SELECT count(*) FROM pg_tables WHERE schemaname='public'" \
  -c 'SELECT count(*) FROM source_observations' \
  -c 'SELECT count(*) FROM worker_jobs' \
  -c "SELECT count(*) FROM pg_index WHERE NOT indisvalid"
```

P12 implements a task-owned verifier for the complete table-count map, private fingerprints, owners/ACLs and observation witness. Reuse the existing fingerprint algorithm; the old `inspect_copy.py` has a different hostname guard and must **not** be invoked unchanged or edited in place. Its replacement must assert this exact target/database/archive binding and use read-only transactions.

For a compatible application smoke test, mount the verified V12 source package read-only and use its verified `ReadOnlyRepository(database_url, sqlite_path)` plus `Repository` read methods, without calling a schema-initializing constructor. The archived reader requires the second, unused path argument even for PostgreSQL; assert a nonempty PostgreSQL URL so it cannot select its historical file branch. Current application runtime still requires PostgreSQL.

Exercise actual `get_profile(user_id)`, `get_region_preferences(user_id)`, `public_records()` and the bounded `retained_pdf_candidates(reader)` through read-only connections. Determine user IDs from the restored private cohort; do not print returned values. Record only row counts/IDs or fingerprints. Compare public rows with restored baseline opportunity identities (28 total rows), not with the later 18-record V12 canary snapshot. Mount the verified retained archive partition at `/archive:ro` and use the actual `read_public_archive(key, digest, limit)` boundary for the selected PDF. Do not call `retained_document()` here: its missing-byte fallback can copy files. No OCR, extraction, model inference, source fetch, HTTP app startup or queued job processing is allowed.

Capture compatible source/image IDs, schema, read outcomes and before/after fingerprints. Fail if a read needs a schema write or unsupported missing table; do not silently migrate to make the smoke pass. Stop the target cleanly and leave its data/proof directory intact. Recovery status remains partial until every section and verification passes. **P13 is still blocked on P12 recovery evidence.**

## Preserved evidence and scope limits

The corrected bounded artifact audit read the large archive once at an 80 MiB/s I/O cap and half a CPU, and both stored checksum comparisons passed. An earlier duplicate-read audit was intentionally stopped and replaced before making any acceptance claim. A separate broad live-archive filename lookup hit its bound; that task-owned utility was stopped, and the small retained V12 partition supplied the verified original instead. No backup, repair, integrity rebuild, database restore or application smoke was run in P11.

The final audit compared all 213 pre-existing containers, including stopped services. Their configurations matched: initially different configuration hashes were proven to differ only in Docker's mount-list ordering, not in settings. Only `/dentro-database-backup-1` changed state metadata: its existing automatic restart counter increased and its PID changed. No command was issued to that service; the earlier V12 reports also record its restart loop. It remains an unrelated operational issue, not a repair performed here. Other service states/PIDs/restart counters matched. Task-owned read-only utilities were removed after exit; no recovery target was created.

Strongest alternative: restore everything in one parallel command and retry it after interruption. Rejected because partially committed data and indexes cannot safely be appended/recreated blindly. The bound-archive, writer-free, per-object transactional procedure preserves completed work and makes interruption visible without modifying an existing service or copy.
