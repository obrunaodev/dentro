# V12 legacy PDF selection — implementation and checkpoint blocker

Task started 13 November 2026 at 03:14:07 UTC, with a 45-minute deadline of 03:59:07 UTC. Work is isolated on `codex/v12-legacy-pdf-selection`, based on `202768f`, in `/private/tmp/dentro-v12-legacy-selection-20261113`. The original working tree and its unrelated drafts were not edited.

## Implemented and tested

The V12 verification tool no longer assumes that legacy PDF caches have corresponding V2 `resource_versions` rows. It also reads `document_origins`, the existing registry written by `register_documents()` after authorizing a complete public PDF. That registry retains the document digest, archive locator, file URL and originating publication URL. The adapter does not fabricate resource registrations or infer provenance from filenames.

Both registry queries are read-only, have a five-second statement timeout, and return at most sixteen distinct document digests each. The native cache selection orders by physical page and descending policy version, making the selected historical extraction deterministic. A full modern-registry candidate budget cannot prevent the separate legacy-registry probe. This is a bounded verification sample, not a claim that every historical PDF was searched.

The selected cache record must contain the matching page number and text. Malformed JSON, invalid public URLs, inconsistent resource digests and unsafe archive locators are rejected. The existing public archive reader verifies the exact SHA-256 and size limit of 25 MiB; the PDF reader boundary additionally requires the PDF header and end marker. Existing retained-file restoration continues to require an exact digest match, regardless of filename.

The tool writes `pdf-selection.json` in the private verification output directory on selection or bounded exhaustion. It records candidate count, invalid metadata, unavailable/integrity-failing bytes, invalid PDF bytes, and selection status. Thus a zero-candidate join is distinguishable from candidates whose bytes are unavailable. Database query failures still propagate as actual failures rather than being reported as missing PDFs.

This changes a backend verification tool only. No crawler, browser interface, production database schema or running application was deployed or changed.

## Regression evidence

Using the existing `dentro-ingestion-v2-cpu:test` image and a newly created local PostgreSQL container, on a separate internal Docker network with no published ports or GPU access:

```text
python -m unittest test_v12_retained_pdf_selection test_page_validation_upgrade_rollback -v

Ran 28 tests in 30.841s

OK
```

All PostgreSQL tests ran; none were skipped. Thirteen new regressions cover legacy-only and V2 registries, cache-only evidence without public provenance, missing/corrupt bytes, non-PDF bytes, deterministic policy selection, malformed metadata/cache records, exact-hash restoration, arbitrary retained filenames, independent registry budgets, bounded exhaustion, and the actual restricted validation worker.

The worker integration uses a generated PDF, explicitly a controlled fixture rather than production evidence. It begins with zero V2 resource versions and a legacy cache that falsely claims acceptance. Actual supervised CPU validation produces `unresolved → accepted → unresolved → accepted`: wrong legacy text is refused, fresh native extraction is accepted, a controlled mismatch is refused, and valid evidence is restored at a newer selection generation. Four immutable publication events remain. The original cache is byte-for-byte unchanged, no V2 resource version is inserted, and the application login cannot insert authoritative decisions.

`git diff --check` also exited zero with no output. No packages were added.

The strongest alternative was to insert a convenient V2 resource record into the recovered copy. It was rejected because that would conceal the precise legacy-only starting condition the rehearsal must support.

## The original V12 checkpoint cannot currently resume

Before starting the saved database container, read-only inspection found that both of these directories are absent:

- `/tmp/dentro-v12-recovered-20261112T131537Z/pgdata`
- `/tmp/dentro-recovery-20261112T020403Z/working`

The remote V12 proof directory is also absent. The stopped `dentro-v12-recovered-postgres` container still points to the missing first path. It was deliberately **not started**: starting a PostgreSQL container against a missing directory can create a new empty database, which would not resume the verified copy. The missing paths were observed after the server reboot; this task did not establish which cleanup mechanism removed them.

The Mac still retains the schema-36 baseline receipt, migration/legacy progress, integrity receipts and source package under `/private/tmp/dentro-coverage-proof`. A second private copy of those saved V12 artifacts and this task's handoff is retained outside temporary storage under `/Users/bruno/.local/state/dentro/v12-legacy-selection-20261113T031407Z`. These are evidence and source files, **not a physical database backup**.

A bounded read-only check of known durable backup locations found older November 1 physical backup files and successful logical dump filenames through November 5. Neither was established as the verified November 12 recovery copy. No older backup was substituted, no old receipt was reset, and no new integrity marker was asserted.

Consequently the selector fix is implemented and regression-tested, but the actual schema-36 production-copy V12 rehearsal is still incomplete. Its authoritative validation, catalog/decision rollback, preserved-reference/cache checks and final integrity gates have not been rerun on that original copy after this fix. Passing generated-fixture tests does not close those release gates.

## Safe engineering continuation

1. Locate a durable copy of the November 12 repaired database. Require its `PG_VERSION`, `global/pg_control`, physical files and matching provenance before creating or starting a container. Do not use the old integrity marker to bless a different database.
2. If that copy is unavailable, create a new bounded recovery/rehearsal task in durable storage, such as a dedicated directory below `/home/iaia/dentro-validation`, with new baseline and integrity receipts. Preserve current production writes; no whole-database restore over live data is authorized by this verification task. The former receipt then remains historical evidence, not a resumable state.
3. Only a recovered matching upgraded copy may resume the old receipt with `--resume --expected-schema 36`. A genuinely new copy needs a new receipt and its own verified baseline, even if its current schema number happens to match.
4. Run the remaining V12 quality, reversible rollback, history/cache preservation and query-plan gates with the corrected tool. Keep the per-operation deadlines and save durable checkpoints before any later pause.

No live service was started, stopped, configured or deployed by this task. Remote containers used for the backup-directory inspection had no network, read-only backup mounts and bounded resources. No production SQL, GPU workload, Docker daemon, NVIDIA runtime or shared clocks were changed. The existing daily backup service's unhealthy/restarting behavior remains outside this task; its presence is not evidence that a fresh verified database backup exists.
