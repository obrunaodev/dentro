# V12 — current production baseline blocked by database corruption

**V12 has not passed. No schema upgrade, production repair, or deployment was attempted.** Production is still at schema **36**. The intended target is **56**, including the validation-bypass fix.

This run started on 12 November 2026 at 00:16:30 UTC, with a 01:01:30 UTC deadline. It used the isolated branch `codex/page-validation-v12-baseline36`, based on application commit `6a40ee1`. Verification changes are committed as `5a1e0f6`, `f44cac4`, and `0ab87d9`. The previous schema-44 → 55 rehearsal remains historical evidence; it does not satisfy this gate.

## What failed

The existing daily backup service reported these errors before this run's physical backup started:

```text
WARNING: page verification failed, calculated checksum 27028 but expected 63070
ERROR: invalid page in block 376911 of relation base/16384/16684
ERROR: posting list contains misplaced TID in index "source_observation_url"
```

Read-only PostgreSQL metadata maps that storage relation to `pg_toast_16631`, the auxiliary storage used for large values belonging to `public.source_observations`. PostgreSQL explains this storage mechanism in its [TOAST documentation](https://www.postgresql.org/docs/16/storage-toast.html). That application table stores collected publication records. We have not identified the individual affected observations or established whether other relations are damaged.

A separate fresh physical backup then independently reported:

```text
WARNING: checksum verification failed in file "./base/16384/16684.2", block 114767: calculated 6994 but expected F65E
```

These are the **same page and checksum mismatch**, expressed differently. The server reports 8,192-byte pages and 1 GiB file segments, so `2 × 131072 + 114767 = 376911`. Hexadecimal `6994` and `F65E` equal decimal `27028` and `63070`.

This establishes a real integrity blocker. It does not establish whether the underlying cause is RAM, storage, a software fault, or something else. It also does not show that accounts or private uploads are damaged. No production data was repaired, deleted, zeroed, or reindexed during this task.

The regular backup volume records its last successful run as **5 November 2026, 16:22:03 UTC**. Separately retained November 8 copies exist; that daily-backup timestamp is not an inventory of every historical copy. The daily backup container has been restarting after its integrity check fails. Its restart counter is not a count of distinct damaged pages.

## Copy handling

The fresh backup client ran with one CPU, 1 GiB RAM, and `--max-rate=80M`. PostgreSQL performs additional server-side backup work outside the client container's CPU limit. No GPU was exposed to the test.

After the checksum warning, the backup was stopped and its partial output retained privately. Its last progress message was **60%**. The client needed forced termination after the 30-second Docker stop grace period and exited **137**. That status is an intentional interruption, not a completed backup's checksum-failure exit status. A subsequent primary-side query reported **zero active base backups**.

The partial copy is **diagnostic evidence, not a recovery backup or migration baseline**. Its marker explicitly records incomplete backup, failed/unverified integrity, and ineligibility for migration. No isolated PostgreSQL server was started on it, and neither offline checksum approval nor migration was attempted.

PostgreSQL documents that normal physical backups verify enabled page checksums and report failures with a nonzero result; disabling that check would remove this safety boundary. Its separate relation checker examines heap/TOAST data and B-tree structures. The offline checksum tool requires a cleanly stopped database. These checks are complementary. [Physical-backup documentation](https://www.postgresql.org/docs/16/app-pgbasebackup.html), [relation-integrity documentation](https://www.postgresql.org/docs/16/app-pgamcheck.html), [offline-checksum documentation](https://www.postgresql.org/docs/16/app-pgchecksums.html).

## Rehearsal safeguards completed

The verification harness now requires an explicit expected starting schema. A mismatch is rejected before migration or preservation scans, preventing another schema-44 copy from being mistaken for the current schema-36 baseline.

The second migration pass includes PostgreSQL enrollment triggers. The disposable-copy marker also requires successful relation-integrity verification. Runtime application and validator logins have separate random passwords and are provisioned in the actual schema. The rehearsal submits validation and catalog operations through the restricted application login; authoritative decisions remain the validator's responsibility.

PostgreSQL and SQLite regression output:

```text
Ran 44 tests in 37.603s

OK
```

Those tests cover wrong-baseline refusal, repeatable enrollment migration, distinct restricted runtime credentials, catalog publication/rollback through the application login, interrupted processing, and the validation-bypass regressions. They ran on disposable local test databases. **They do not prove that the current production copy can be upgraded or rolled back.**

The actual CLI was also invoked with this failed copy's marker. It exited 1 with `ValueError: A verified disposable V12 PostgreSQL clone is required`, before connecting to a database.

## Acceptance status

| Gate | Result |
| --- | --- |
| Confirm actual production schema | Passed: 36 |
| Obtain a complete healthy current snapshot | Failed: independent checksum failure; partial copy retained |
| Upgrade current baseline 36 → 56 | Not attempted |
| Reapply full migration SQL on that production copy | Not attempted; regression coverage passed separately |
| Exercise restricted runtime credentials on that production copy | Not attempted; regression coverage passed separately |
| Interrupt/resume backfill and exercise rollback on that production copy | Not attempted; regression coverage passed separately |
| Verify original accounts/cache after that upgrade | Not attempted |
| Leave live application configuration and shared services unchanged | Verified within the service-inventory scope below |

## Shared-service boundary

The before/after inventory covered **149 existing containers**. The only observed existing-container PID change was the already-failing daily backup container. No command restarted, stopped, migrated, or reconfigured that service.

The live database remained PID **5447**, BH Maps PID **37264**, and Cisca's fiscal extraction service PID **5441**. Every other existing container retained its recorded state, ID, PID, and image during the comparison. No live database roles were provisioned. No GPU inference, clock adjustment, Docker daemon change, or host runtime maintenance occurred.

The two task-owned backup clients are stopped. The new empty Docker network is internal and has no published endpoint. The partial database files remain under a private task directory; credentials are in a separate private environment file and are excluded from committed artifacts.

## Engineering work required before retrying V12

1. **Establish a recovery source and corruption scope in isolation.** Preserve current evidence and verify restoration of available historical backups. Locate affected publication records and check both their large-value storage and indexes. Acceptance: a documented list of damaged objects, tested recovery inputs, and an explanation of which later writes must be preserved. Do not infer a hardware cause from checksum errors alone.
2. **Rehearse data recovery on a complete isolated copy.** Recover affected publication data from verified retained evidence/backups, with provenance checks, or rebuild it from its official sources where possible. Rebuild damaged indexes only after their underlying data is readable. Preserve current account, profile, upload, preference, queue, and relationship records. Acceptance: relevant reads, supported relation checks, and offline page checks pass; recovery and rollback are documented. Reindexing alone cannot be assumed to repair an unreadable large-value data page.
3. **Plan a separate controlled database maintenance operation.** Choose targeted repair or a verified replacement database from the rehearsal results, preserve writes made after historical snapshots, and define service pause/restart and rollback boundaries. This task authorized a copy-only rehearsal, so live repair is outside this run. After recovery, take a fresh verified schema-36 copy and rerun V12 against schema 56, then V13 and V14.

Each investigation or implementation unit should remain bounded to 45 minutes. A large restore/copy may need its own bounded provisioning checkpoint; it is not a reason to run repair loops or skip integrity checks.

The strongest alternative was to reuse the previously verified schema-44 copy. It was rejected because it would repeat the starting-schema error and leave current production corruption unresolved. Restoring a whole older database over production was also not attempted: it would discard later writes.

## Evidence and attempts

Committed sanitized evidence is in `v12-baseline36/receipt.json`, `production-integrity.log`, and `fresh-backup-warning.log`. Private artifacts are retained locally at `/private/tmp/dentro-v12-baseline36-proof` and remotely at `/tmp/dentro-v12-baseline36-20261112T001630Z`. No passwords or publication payloads are committed.

Preparation included corrected invocation errors: a Python bracket typo, a backup-client directory-permission error, and a standalone refusal probe missing the test-module import path. The permission and import-error logs remain in the private evidence. The corrected backup reached the independent checksum failure; the corrected refusal probe reached the intended safety check. These setup errors are separate from the existing database integrity failure.

Other drafts and the previous V12/V13 reports were not edited. The only pre-existing files changed are the rehearsal harness and its regression tests.
