# Concurso ingestion v2 — implementation progress

Status on 2026-11-04: **R1 storage/ownership primitives and migration tooling implemented and tested locally; the redesigned crawler is not activated.** This is a progress receipt for the [specification](../specs/concurso-ingestion-v2.md), not acceptance of all five releases.

## Implemented

- Additive schema for typed records, resource versions, canonical associations, provenance, execution receipts, processing turns, source/channel identities and migration journals.
- One coalesced fetch per public resource and one reconciliation task per canonical workspace/resource unit. Additional evidence paths do not change the required processing generation.
- Immutable raw and semantic inputs, including A → B → A content reversions and unchanged bytes stored under another archive path.
- Generation and lease checks that reject superseded results. Current results, projection requests and queue acknowledgement commit atomically.
- Durable source, shared-resource and catalog ownership epochs. A paused/replaced owner prevents old workers from starting or committing affected work. Shadow routes cannot write canonical production work.
- Compatibility checks at legacy materialization writes, including document registration and automatic opportunity updates.
- Read-only migration preview and resumable raw-version backfill. Legacy membership alone does not prove ownership, so ambiguous relationships remain unresolved. No legacy archive, account, original observation or job is deleted by this tool.

The APIs above are internal Python/database boundaries. They have no new browser interface. Production dispatch/consumption of the full v2 workflow depends on the subsequent releases; configuring a route to `v2` is not sufficient to operate the new crawler.

## Verification

The focused run used the existing runtime dependencies, PostgreSQL 16 in an isolated local Docker network and temporary SQLite databases. No production database or GPU service was used.

Command inside the prepared runtime, with `PYTHONPATH=backend:backend/tests` and a separate `DENTRO_TEST_DATABASE_URL`:

```sh
python -m unittest test_ingestion_contracts test_ingestion_fetch test_ingestion_migrate test_platform_postgres test_catalog_projection_postgres test_durable_workers test_fetch_recovery -v
```

Observed output:

```text
Ran 98 tests in 27.786s

OK
```

These include real PostgreSQL concurrent registration and refresh-between-start-and-commit tests, 10,000 provenance edges requiring one association/job, 100 revisions coalescing into one outstanding task, lease reclamation, database rollback before commit, failed-generation retry exhaustion and actual migration CLI execution.

The CLI was also rehearsed separately: [preview/pause/apply/repeat receipt](ingestion-r1-cli.json). [Query plans](ingestion-r1-query-plans.json) cover pending subjects, dirty associations and the keyset migration cursor. The plans use a small isolated fixture; they are not a production throughput benchmark. PostgreSQL chose a sequential resource scan for the tiny migration fixture, while the dirty-association lookup used its index. None of these queries loads the observation corpus.

Broad backend comparison in the same rebuilt image:

```text
Baseline 333a37a: Ran 952 tests in 266.372s
FAILED (failures=3, errors=57, skipped=176)

Candidate: Ran 991 tests in 287.217s
FAILED (failures=3, errors=57, skipped=197)
```

The failing test-ID sets were identical: [baseline comparison](ingestion-r1-baseline.json). The existing errors comprise 50 missing reference-registry fixture errors, six invalid resource-provenance URL errors and one lifecycle HTTP 409; the three assertion failures also existed in the baseline. This broad run preceded the last additional contract assertions and fetch helper tests; the focused 98-test run includes them. The broad suite is **not green**, and its PostgreSQL skips are not counted as concurrency verification.

`git diff --check` and Python compilation passed. No dependency declaration was changed. The runtime image was rebuilt from the existing Dockerfile because the old local image lacked its declared Poppler/Tesseract executables.

## Remaining implementation and activation gates

| Release | Remaining work |
| --- | --- |
| R1 integration | Preserve stable channel aliases through real reader upgrades; complete proven legacy association consolidation and its race tests. Keep ambiguous legacy inventories unresolved. |
| R2 | Official authority/reader/coverage separation; typed contextual readers; positive pagination proof; bounded inspections and gazette indexing. |
| R3 | Proven edition identity and authorization links; ownership admission; scoped lifecycle and preliminary projections. |
| R4 | Wire the new work primitives into production handlers; finite CPU stages, durable execution slots, fair subjects, incremental link scans and recovery. |
| R5 | Browser/API visibility, official canaries, complete migration/rollback rehearsal and controlled activation. |

No nationwide completeness, processing ETA, end-to-end catalog correctness or full acceptance-test pass is asserted by this receipt. Existing services continue to use their current configuration until a separately verified cutover.

## Maintenance commands

Run these only against the intended database using the existing `DATABASE_URL`/`DENTRO_DATA_DIR` configuration:

```sh
python -m app.ingestion_migrate preview
python -m app.ingestion_migrate schema
```

`preview` opens the existing database read-only and performs no constructor migration. `schema` explicitly installs additive storage and leaves ownership routes unchanged.

`route` requires its exact current epoch and a reason; `apply` refuses to run until `shared-resources` is paused and active affected leases have drained:

```sh
python -m app.ingestion_migrate route shared-resources paused --expected-epoch 0 --reason 'Compatible resource workers drained for migration'
python -m app.ingestion_migrate apply --migration-id operator-chosen-run-id --batch-size 100
```

The epoch `0` is valid only when the route does not exist. Read the actual route state before an existing-owner change; a conflicting epoch is rejected. Repeat `apply` with the same migration ID to continue, until `complete` is true. This raw-version backfill does not retire the legacy backlog, approve sources or activate ingestion.

The strongest alternative was to retain per-origin/per-revision jobs and only pin their bytes. It was rejected because immutable pinning would fix wrong inputs while preserving unnecessary work proportional to discovery paths and superseded versions.
