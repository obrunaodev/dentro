# ST07 continuation — legacy migration fixture compatibility

Started 2026-11-15 13:19:59 UTC; deadline 14:04:59 UTC. Baseline `50d5c41`,
initially clean, in `/Users/bruno/projects/dentro-v12-pdf-fallbacks`.
This receipt supersedes only the obsolete SQLite-worker fixture limitation recorded
in `observation-storage-ST07.md`; the historical receipt and other drafts remain
unchanged. ST08 was not started. No application code or running service was changed.

## Cause and focused repair

Two tests in `test_postgres.py` constructed old SQLite artifacts by calling current
`record_source_run` and publication/review methods. Those methods now require
PostgreSQL verified inputs and transaction fences. Executing a current worker on
SQLite was not a valid way to test import of saved historical data.

Both tests now restore explicit, synthetic saved rows into a temporary legacy
artifact. The existing SQLite compatibility adapter initializes the old schema
only. No SQLite worker, classifier, catalog reader, or publication writer runs.
The import and all operational assertions use a real isolated PostgreSQL database.
The two JSON fixtures are test-only records, not runtime seed data or user data.
Their synthetic document paths are relocated into the temporary test directory
before the saved artifact is sealed for import.

The strongest alternative was restoring SQLite worker support. It was rejected
because it would reintroduce a runtime the project deliberately removed and would
avoid testing the actual saved-file import boundary.

## Regression coverage

- Import two source origins of the same opening edital while preserving both
  observation IDs, original page text/PDF links, both version IDs, a manual title
  and reviewed status, and the subscriber's saved concurso reference.
- Continue collection on PostgreSQL after import: a new official publication is
  associated with the existing concurso without overwriting the manual review.
- Import account/session identity, profile, material path, observations, saved
  reference, checkpoint/generation, linked traversal cursor and retry timing.
  New account IDs advance beyond the imported user ID.
- Refuse a second import into a nonempty target without changing prior data.
- New regression: fail late while remapping a material outside the specified
  source directory, after earlier tables have been inserted. PostgreSQL rolls
  back those rows; a corrected retry succeeds with retained IDs/references.
- Original SQLite bytes remain identical after successful import, rejected import,
  and failure/retry. No actual source documents or retained artifacts are deleted.
- Runtime configuration continues rejecting SQLite execution/configuration.
  Existing normalized/unknown-format offline-import refusals stay in place.

## Bounded validation

**Closed: both formerly incompatible tests and the new rollback/retry test pass.**
The two disjoint bounded runs completed with these exact results:

```text
targeted-b.log:
Ran 9 tests in 6.695s
OK

continuation.log:
Ran 21 tests in 41.141s
OK
```

No tests were skipped. Together these runs cover all 17 tests in `test_postgres`,
six PostgreSQL-only runtime configuration checks, five manifest/isolation/runtime
integration cases, and two ST07 legacy/normalized-import regressions. This is 30
distinct selected checks, not a claim to run the entire repository suite.
`git diff --check` passed; the changed Python file parses and fixture rows have
valid column counts.

`source-verification.json` confirms eight source/fixture file hashes match the
checkout, including the unchanged application importer, compatibility adapter and
PostgreSQL/storage boundaries. `services-before.json`, `services-after.json` and
`service-verification.json` show **all existing container IDs, running/stopped
states, PIDs and restart counts unchanged**. Only the task-created database was
stopped; its data, schemas and logs were retained. No existing service was started,
stopped, reconfigured or deployed. No GPU was used.

The normalized-storage recovery/transfer restrictions from ST07 still apply;
this repair qualifies legacy inline import, not a normalized-data recovery tool.
There is no remaining SQLite-worker test blocker from this ST07 investigation.
Remote evidence: `/home/iaia/dentro-st07-legacy-fix-20261115T132400Z`.
Local evidence: `/private/tmp/dentro-st07-legacy-fix`.

Existing images were reused in a new internal network and task-only PostgreSQL
16.14 container, with no published ports, GPU devices or production credentials.
The database is limited to 0.5 CPU/768 MiB and the runner to 1.5 CPU/3 GiB.
Only synthetic private schemas are written. Each run has a nine-minute timeout.
No packages were installed and no existing container was started or stopped.

The initial targeted run passed the originally reported opening test, then found
that the account fixture's synthetic `/legacy/documents` root did not exist in
the read-only runner. Fixture restoration now relocates those synthetic paths into
the test directory. Application path validation was not weakened; the new rollback
regression deliberately supplies a different existing directory to test rejection.
