# Recovery coverage completed; V12 checkpoint

Started 12 November 2026 at 10:15:37 UTC−03:00; deadline 11:00:37 UTC−03:00. Work is isolated on `codex/recovery-coverage-completion`, based on `6474b6f`. No application code, previous drafts, live services, or GPU configuration were changed.

## Recovery integrity gate closed

The two publication expression-index checks completed successfully with `--heapallindexed`, followed by matching row counts for all 133 application tables, identical original user fingerprints, clean shutdown, and zero bad physical checksums.

Audit reconciliation found a mistake in the previous handoff: the timed-out comprehensive coverage scan had started only 45 of the 859 relations checked by the complete structural scan. Checking the two expensive indexes alone did not close the entire gap. Earlier progress messages calling the gate closed were premature; no upgrade was allowed on that assumption.

The stopped repaired baseline was duplicated and the duplicate independently passed physical checksums. A fresh comprehensive `--heapallindexed` scan on the duplicate excluded only the two already-successful expression indexes. That scan exited 0. Its completed relation set, combined with those two completed checks, matches **all 859 expected supported relations**, with no missing entries. The complete recovery integrity gate is therefore now supported by actual exit-zero results, not started-work messages. PostgreSQL documents the distinction and per-index coverage in its [pg_amcheck documentation](https://www.postgresql.org/docs/16/app-pgamcheck.html).

The clean repaired schema-36 baseline remains stopped and unchanged at `/tmp/dentro-recovery-20261112T020403Z/working`. Its original corrupted forensic snapshot remains separately preserved. Neither was overwritten by upgrade testing.

## V12 completed stages

V12 ran on a separate duplicate at `/tmp/dentro-v12-recovered-20261112T131537Z/pgdata`:

- Actual migration **36 → 56** passed; the two full SQL passes took **0.282 s** and **0.038 s**. Baseline/preservation scans are additional time.
- Original accounts and baseline counts were preserved across migration: 581 workspaces, 28 opportunities, 309,067 registry sources, 4,131,257 observations, and 4,093,876 jobs.
- Interrupted legacy retention committed one record and exited with the expected code 23. The resumed process retained two different records; it did not repeat the committed record.

**V12 is not complete.** The quality/rollback stage stopped before processing a PDF. Its error was `No retained legacy PDF with matching immutable bytes found in the first 16 candidates`.

## Exact remaining blocker

A direct read-only query established that the copied snapshot has **zero `resource_versions` rows**, but **96,742 cached page versions**, including **78,843 native pages**. The verification tool's `retained_document()` selects its PDF candidates by joining those two tables. The join therefore returns zero candidates; this result does not establish that retained PDF bytes are absent or corrupt. The tool's error message obscures this distinction.

The older successful V12 run used a schema-44 C12/C13 copy containing canary resource registrations. The current production-baseline copy has not populated that newer resource table. The probe needs explicit support for this legacy-only starting state. A fabricated resource row or institution-specific PDF would conceal the missing adapter and was not inserted.

## Bounded continuation

1. Fix only the verification candidate adapter, with real PostgreSQL regressions for both legacy-only and populated-resource states. Discover eligible legacy PDF metadata from retained provenance, match it to cache rows and exact SHA-256-verified official bytes, and retain a bounded search. Distinguish zero metadata candidates from missing bytes. Do not infer a PDF identity merely from a filename or cache flag.
2. Resume the existing V12 receipt with `--resume --expected-schema 36`, on the same isolated upgraded test copy. Its recorded pre-upgrade baseline is 36; the current test database is already 56. Do not erase the receipt or rerun against the repaired baseline itself.
3. Complete the authoritative validation worker, reversible decision/catalog rollback, immutable-history, cache preservation and query-plan gates. Record all controlled verification fixtures as such; do not deploy the test copy as production.
4. Repeat independent release review on the exact release. Any live database recovery must separately reconcile writes made after the original snapshot and must not restore a whole older database over them.

Each continuation remains capped at 45 minutes. There is no need to recopy the large database for this adapter fix.

## Safety and scope

The only observed existing-container change was the already-failing daily backup service restarting itself. The live database, BH Maps and Cisca retained their recorded states and PIDs. No live database roles, data, runtime settings or volumes were changed. Test databases are stopped; private evidence and checkpoints remain available.

The strongest alternative was to seed a convenient V2 resource row to satisfy the probe. It was rejected because that would hide the real legacy-only input condition instead of testing it. The alternative of declaring V12 finished after schema migration was also rejected: validation and rollback gates remain unexecuted.

The sanitized receipt is in `recovery-coverage-v12-20261112/receipt.json`. Detailed private evidence is retained locally at `/private/tmp/dentro-coverage-proof` and remotely in the two task directories named above. Credentials and user rows are excluded from committed artifacts.

Post-upgrade offline verification also completed successfully: 2,186 files and 4,635,210 blocks scanned, zero bad checksums. All test databases and verification containers are stopped. This physical result does not replace the unexecuted validation and rollback gates.
