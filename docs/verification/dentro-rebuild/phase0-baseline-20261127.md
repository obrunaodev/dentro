# Refactor phase 0 — baseline, 2026-11-27

Phase 0 of the [refactor plan](../../specs/dentro-rebuild/refactor-plan.md) builds the safety net before any code moves. This records what exists after the first session and what is still open.

## Done

| Item | Where | Verified |
|---|---|---|
| Tag of the last pre-refactor commit | local tag `pre-refactor-20261127` → `59e9e749` | `git show pre-refactor-20261127`. Not pushed |
| Dependency manifest of the API runtime | [`rebuild/requirements-runtime.txt`](../../../rebuild/requirements-runtime.txt) | `pip freeze` in `dentro-runtime:local` (`sha256:510eb603…`, Python 3.12.16) |
| One-command test run | [`rebuild/infra/run_suite.py`](../../../rebuild/infra/run_suite.py), usage in [`rebuild/infra/README.md`](../../../rebuild/infra/README.md) | Full run below |
| Catalog regression snapshot (gate c) | [`tools/catalog_snapshot.py`](../../../tools/catalog_snapshot.py), [snapshot](evidence/catalog-snapshot-20261127.json) | 80 concursos captured; immediate compare reports 0 missing, 0 added, 0 changed; 2 unit tests pass |
| Read-only host inventory script | [`rebuild/infra/iaia_inventory.sh`](../../../rebuild/infra/iaia_inventory.sh) | `sh -n` passes; credential masking checked on sample lines. **Not yet run on iaia** |

## How the suite runs

`run_suite.py` uses only images already on the Mac and never pulls one. It:
- creates an internal Docker network with no internet route;
- starts PostgreSQL 16, creates `dentro_iaia`, `dentro_vps` and an empty database with the role names the code checks, and applies all 176 iaia and 30 app migrations (both pass);
- keeps the migrated databases as templates and gives every test module fresh copies;
- starts a throwaway MinIO with one bucket and empties it before every module;
- runs each module in the stand-in worker image `dentro-ingestion-v2-cpu:test` (Poppler 25.03, Tesseract 5.5 with `por`, Pillow, Docling 2.145, RapidOCR 3.10) with the repository mounted read-only.

The real iaia worker image is set on the host and is not in the repo, so these results describe the stand-in, not production.

## Baseline result

Commit `59e9e749` plus the working tree, which still holds GPT's uncommitted drafts. This run, from 22:12 to 22:36 UTC, includes a throwaway MinIO for the S3 tests. [Full per-module report](evidence/test-baseline-20261127.json)

| Measure | Count |
|---|---|
| Test modules | 324 |
| Modules passing | **285** |
| Modules failing | 39 |
| Tests run | 1,836 |
| Failures / errors / skipped | 6 / 146 / 54 |

An earlier run without S3 passed 278 modules and ran 1,678 tests.

### Why the 39 modules fail

**Tests that expire with the calendar (21 modules), the largest group:**
- 18 catalog runtime modules (`test_act_evidence_runtime`, `test_act_identity_runtime`, `test_act_scope_runtime`, `test_contest_identity_runtime`, `test_offering_runtime`, `test_dynamic_offering_runtime` and others), plus `events.test_events`, `events.test_script_attachment` and `listings.test_direct`.
- All fail with "Current directory check is failed, stale or outside the reviewed policy": their recorded fixtures are judged against today's date.
- Before S3 was available, the 18 catalog modules stopped earlier, at the missing S3 credential.

**Missing test infrastructure (10 modules):**
- 8 accounts tests need specially bootstrapped "isolated candidates" (F4.x private upload, private authority, `vpsquota`, a reviewed C1 geography snapshot).
- 2 repair tests need Docling layout models (`LAYOUT_MODELS_ROOT`).

**Other environment needs (4 modules):**
- `blind.test_handoff_curl` needs `curl` in the image.
- `catalog.test_reader_catalog_delivery` needs a paired iaia+VPS candidate.
- `inventory.test_inventory` needs IBGE geography loaded.
- `app.test_runtime` belongs to the retired B1.2 shell.

**Not unit tests (2):** `catalog.test_sql` and `catalog.test_withdrawal_evidence` are B2 drill scripts.

**Failing in the code or its tests (5):**
- `listings.test_archive_catchup` and `listings.test_daily_qualification` fail at the committed version too.
- `listings.test_supplemental_archive` is broken by GPT's uncommitted draft; it passes at `59e9e749`.
- `publishers.test_municipal_page_db` is unresolved.
- `catalog.test_delivery_outbox` newly reaches an error (`cannot unpack non-iterable NoneType`) now that S3 exists. It needs a closer look.

### Problems the runner itself exposed

- Tests left rows behind that changed later modules' results. `test_source_discovery_worker` passed alone and failed in a shared database. Fresh copies per module fixed it.
- Bare-name imports resolve to the wrong file when several directories share the import path:
  - `publisher` loads `catalog/publisher.py` instead of `publishers/publisher.py`;
  - `normalize` loads `institutions/normalize.py` instead of `geography/normalize.py`;
  - `rebuild/extraction/queue.py` replaces Python's standard `queue` module.

  The runner works around these by putting the test's own directory first, except where that would shadow the standard library. The real fix is phase 2: package imports only.
- Docker's default address pools were exhausted by 198 networks left by earlier runs. The runner picks its own private subnet. The leftover networks were not deleted.
- On this Mac, `git` started from Python fails in an `xcrun` shim, so the report reads the commit from `.git` directly. It records the uncommitted-file count as unknown when git cannot run.

## iaia inventory, first pass (2026-11-27 21:18 UTC)

Bruno ran `iaia_inventory.sh` on iaia. The raw output (5,160 lines) stays out of git. In summary:

- **Containers:** 1,553 in total: 60 running, 1,492 exited, 1 created. 58 of the running ones are Dentro's, across about 27 compose projects. The other two are Cisca (`616de1b-fiscal-extraction-1`) and BH Maps (`bh-map-qwen-worker`).
- **Parallel generations:**
  - Several preview stacks run side by side: `autopreview23`, `autopreview24`, `autopreview-live`, `autopreview-ui`, `rebuild-preview-31aadcd`, `rebuild-preview-380f9ca`.
  - About 13 PostgreSQL containers serve QA, deploy and blind-run candidates.
  - The newest stack is `autopreview24` (up 21 hours).
- **Legacy stack still running:** `dentro-api-1`, `dentro-browser-worker-1`, `dentro-semantic-search-1` and `dentro-db-1`, from `~/dentro-releases/33be54f` and `cd6c3bb`. Its backup container `dentro-database-backup-1` has **13,752 restarts**.
- **One worker image, many directories:**
  - Every new worker runs image ID `649c8030b78d`, with no tag.
  - Its compose directories are spread over at least ten temporary paths: `dentro-act-qa.YfnLa3Zt`, `dentro-edition-catalog.Zt4LJ2`, `dentro-banca-intake.ptpJSl`, `dentro-discovery-3983b95.DxHjqo`, `dentro-retained-originals.CRe6Ihpl`, `dentro-pncp-recruitment.fBiBfizE`, `dentro-ciga-editions.ybg1VINy`, `dentro-municipal-lotacao.coECXw`, `dentro-unimontes-all.T5RGXs` and others.
  - For example, `catalog-official-acts` and `source-recheck` come from `dentro-act-qa`, while `catalog-daily-opening` comes from `dentro-edition-catalog/releases/37b81d0`.
- **Directories and git:** 215 `~/dentro*` directories hold 340 GB, and **none is a git checkout**. The bare remote `~/git/dentro.git` has only `main` at `6564da4` (2026-11-01).
- **Scheduled jobs:** five Dentro cron entries:
  - source-recheck advice, every 15 minutes;
  - public coverage publish, every 15 minutes;
  - national demand enqueue, daily;
  - SP DOE publisher refresh, daily;
  - national listing control, every 6 hours.

  Each runs from a temporary directory, and three use `docker exec` into a specific container name. The only backup jobs in the crontab are Cisca's (restic).
- **Disk:** 1.4 of 1.8 TB used (80%, 359 GB free). There are 261 Dentro images.

What the first pass could not establish:
- which database backs the preview at `localhost:18129`;
- whether any Dentro rebuild database is backed up;
- why the legacy backup container keeps restarting;
- what the worker image contains.

`iaia_inventory.sh` now also prints published ports, networks and mounts of running Dentro containers, volume sizes, the worker image's packages and tools, the backup container's last log lines, and the newest files in `~/dentro-backups`.

## iaia inventory, second pass (2026-11-27)

| Question | Answer |
|---|---|
| What serves the preview at `localhost:18129`? | `dentro-rebuild-preview-380f9ca-web-1` (iaia `127.0.0.1:18129`), up 9 days, from `~/dentro-rebuild-deploy.380f9ca.ykMsEN` |
| Which database is the live VPS side? | `dentro-rebuild-b11-deploy380f9ca-vps`, volume `dentro-rebuild-b11-deploy380f9ca-vps_pgdata`. Every preview API uses it: `380f9ca`, `autopreview23`, `autopreview24`, `-live`, `-ui`, and the official-archive browser |
| Which database is the live crawler side? | `dentro-rebuild-b11-autopreview-live-iaia`, volume `…autopreview-live-iaia_pgdata`, bootstrapped from `~/dentro-autopreview.4NXl9W/source/rebuild/infra`. It serves the daily workers (source recheck, DOU intake, scope discovery, scout, dossier, catalog delivery…) |
| What is the worker image? | `dentro-documents:50f11e5` (`sha256:649c8030…`): Python 3.12.16, Docling 2.145, RapidOCR 3.10, Pillow 13, psycopg 3.3.6, Tesseract 5.5.0, Poppler; no curl. 110 packages are recorded in [`rebuild/requirements-worker.txt`](../../../rebuild/requirements-worker.txt) |
| Are the rebuild databases backed up? | **No backup was found.** The crontab backs up only Cisca. The legacy container `dentro-database-backup-1` backs up the old `backend/` database; its last logged backup is 2026-11-05 and it keeps restarting (13,752 restarts). The newest file in `~/dentro-backups` is from 2026-10-31. `rebuild/storage/backup.py` exists but nothing schedules it |
| How large are the volumes? | Unknown. Reading Docker volume folders needs root, so `du` printed nothing |

There are 50 Dentro Docker volumes, most of them PostgreSQL data for QA, blind-run or deploy candidates. The two live databases above sit beside them, and nothing in their names marks them as production.

## Still open in phase 0

1. **Back up the two live databases** (`deploy380f9ca-vps` and `autopreview-live-iaia`) now, and schedule it. This is the most urgent item: the rebuild's accounts, catalog and all crawler evidence currently have no backup. The archived originals in object storage (the `dentro-preview23-public-storage` container) need the same check.
   - *Prepared:* [`rebuild/infra/backup_live_databases.sh`](../../../rebuild/infra/backup_live_databases.sh); usage and a cron line are in the infra README.
   - *Tested on the Mac* against replicas built with the repo's `pg_hba.conf` and app roles. Both dumps restored with identical table lists and 5,100 rows each. No password or password hash appears in the output, the files are owner-only, no throwaway container or volume is left, and a stopped database makes the run fail before writing.
   - *First run on iaia, 2026-11-27 21:52–21:52:28 UTC:* `~/dentro-backups/rebuild/20261127T215204Z`, marked `COMPLETE`.
     - VPS database: 12 MiB on disk, 408 KB dump, 21 tables, 6,773 rows.
     - Crawler database: 213 MiB on disk, 60 MB dump, 132 tables, 134,483 rows.
     - Both restored into throwaway databases with table lists identical to live.
     - The live table counts equal the repo's migrations plus each side's migration ledger (131 + 1 iaia, 20 + 1 VPS). Columns were not compared.
   - *Second run* at 21:52:36 UTC (`20261127T215236Z`) gave identical counts.
   - *Scheduled* 2026-11-27 by Bruno: iaia crontab entry `# dentro-live-db-backup`, daily at 04:30, running `~/dentro-ops/backup_live_databases.sh` under `flock` and logging to `~/dentro-backups/rebuild.log`.
   - *Still open:* copy backups off iaia and decide retention.
   - *Object storage and files* (probe of 2026-11-27):
     - Live services use MinIO in `dentro-preview23-public-storage`, bucket `dentro-preview-official`, endpoint `http://public-s3:9000`, with data in `~/dentro-stable-wire23.kxPkDt/storage/data`.
     - The live crawler database records only 102 bodies there: 2 in `dentro-preview-official` and 100 in the synthetic bucket `b31-official-synthetic`. There are no private uploads (0 rows).
     - Most retained originals are digest-named files in worker-mounted directories. The main one is `~/dentro-daily-catalog.ZV7mZD/live-evidence`, used by 9 containers; others are `dentro-discovery-3983b95`, `dentro-edition-catalog/stable-artifacts`, `dentro-retained-originals/recovered` and `dentro-unimontes-all/artifacts`.
     - **Running code is patched file by file.** Individual modules are bind-mounted over the image from other temporary directories, for example `/opt/catalog/lifecycle_wire.py` from `~/dentro-homologacao-contract.f3732G22/modules/` in three containers. Neither the image nor any one directory shows the code that runs.
     - [`backup_live_files.sh`](../../../rebuild/infra/backup_live_files.sh) snapshots every non-secret bind mount of the running Dentro containers. It was tested on the Mac with fake mounts:
       - unchanged files were hard-linked across runs;
       - the secret mount and `.partial-` files were skipped;
       - a planted damaged digest file failed the run.
     - *Not yet run on iaia.*
2. ~~Wire S3 into the runner~~ — done with a throwaway MinIO (the live system uses MinIO, not SeaweedFS).
3. **Run the suite in the real worker image.** Its packages are now pinned in `rebuild/requirements-worker.txt`. The image itself (linux/amd64) is only on iaia; copying it to the Mac is a multi-gigabyte transfer that needs Bruno's approval.
4. **Redeploy one worker from a tagged commit** in a fixed directory, to prove the procedure.
5. **Decisions from Bruno:** push to GitHub; the external DeepSeek / opencode / tinyfish scout.
