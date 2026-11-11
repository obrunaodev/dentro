# V12 — production-copy upgrade and logical rollback

V12 passed against a verified **disposable clone of the retained C12/C13 production-shaped database**. Base application release: `3cd9fe1`. This is a database-upgrade gate, not a live deployment or a claim that all historical pages have been revalidated.

Started 2026-11-11 22:53:20 UTC; deadline 23:38:20 UTC. Work was isolated in `/private/tmp/dentro-page-validation-v12`, branch `codex/page-validation-v12`. The receipt records completion, code hashes and exact test output. Other drafts were not edited.

## Copy and recovery boundary

The source was the stopped, retained `/tmp/dentro-c12-production-20261108/physical-final` database on the bare metal. As the existing C13 report explains, it contains the November 8 production backup plus earlier C12/C13 canary writes; it is not a fresh November 11 production snapshot.

The approximately 32 GiB source was mounted read-only and cloned into `/tmp/dentro-v12-20261111/pgdata`. Copying took 8 minutes 30 seconds. The original copy was never started or migrated. The new database ran on the internal-only `dentro-v12-isolated` Docker network with no published host port, two CPU cores and 4 GiB RAM. Verification processes had no GPU access. The live application's public archive was mounted read-only.

Before startup, the disposable clone passed its offline check:

```text
Checksum operation completed
Files scanned:   36959
Blocks scanned:  4199646
Bad checksums:  0
Data checksum version: 1
```

The retained source is the recoverable pre-upgrade baseline. It was not copied back over later writes. The upgraded clone was stopped cleanly and retained for subsequent inspection; its final offline checksum check also reported zero bad pages.

## Actual upgrade and backfill

| Check | Observed result |
| --- | --- |
| Existing scale | 3,012,614 jobs; 3,694,189 observations; 215,873 registry sources; 580 workspaces; 29 opportunities |
| Schema upgrade | Version 44 → 55 |
| Actual SQL reapplied | Full schema SQL executed twice; second application was not merely the fingerprint fast path |
| Migration timing | 0.281 s for initial upgrade, 0.025 s for SQL reapplication; baseline/preservation scans are timed separately |
| Original account cohort | Both copied accounts and their existing user-owned/reference rows retained their original fingerprints |
| Original extraction cache | All 96,745 rows retained the exact original SHA-256 fingerprint |
| Interrupted legacy batch | Child committed one version, flushed its result and exited abruptly with code 23 |
| Resumed batch | A new process retained the next two distinct versions; it did not repeat the committed version |
| Legacy meaning | Old accepted flags remained explicitly unverified history; rejected legacy flags were preserved |
| Representative quality resolution | An existing cached public PDF page was validated by the supervised CPU worker under the restricted validator login |

The three-version interruption cohort is a bounded migration rehearsal, not migration of the entire cache. Additional one-row timing probes advanced the same durable cursor without changing any original cache row. The original cache fingerprint was verified again afterward.

## Current selection rollback

The representative retained PDF was selected dynamically from existing resource/cache rows. Its SHA-256 is `1edab4a121dcdd92a553a27c132f154e86c0dcd4a0b0518af35061f32aa34eaf`, page 1. Policy ID: `0cf324936846d9c05b420db6b4979546939b99d6a58ae27d9daf24ef49766e46`.

| Worker turn | Current result | Selection generation | Publication-fence revision |
| --- | --- | ---: | ---: |
| Retained legacy native text | Accepted | 1 | 2 |
| Current native reference | Accepted | 2 | 4 |
| Deliberately mismatched native candidate | Unresolved | 3 | 6 |
| Restore the earlier accepted candidate | Accepted | 4 | 8 |

The final decision ID equals the earlier accepted decision ID. Recovery used a fresh queued request and the existing authoritative worker; it did not insert an accepted selection by hand. The generation and publication fence advanced. All immutable candidates, decisions and events remained available.

Exactly four validation jobs existed after the resumed verification runs. Completed validation stages were skipped on resume, and the original extraction cache remained unchanged. The worker's necessary verification of PDF bytes is separate from regenerating the extraction cache. No Qwen inference was run.

## Catalog rollback and later writes

A clearly labelled publication fixture was added to the production-shaped copy. The fixture is not an officially discovered concurso. Existing copied opportunities were not substituted with fabricated expected records.

The normal catalog checkpoint API captured this controlled cohort. Its content was then deliberately changed, and a new private account/profile write was made after the checkpoint. `restore_catalog` restored only the declared cohort under a higher revision and preserved that later write. The normal publisher wrote an actual immutable snapshot at revision **281**, ID `b9b331a99a673ddbbe604c82`. The total checkpoint/rollback/publication gate took 0.522 s.

A verification-controller failure also reproduced the gap after snapshot commit but before queue acknowledgement. After the old lease expired, the job was claimed again with a fresh lease. Re-publication returned the **same snapshot ID**, and the correct `JobQueue.finish` acknowledgement completed it. Regression tests cover this gap and rejection of the old lease token.

## Query plans and transaction measurements

Actual PostgreSQL `EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)` output is saved with this report. Measurements are warmed-cache observations in the isolated copy, not production throughput promises.

| Query | Observed plan | Execution |
| --- | --- | ---: |
| Bounded cache cursor | `document_page_versions_pkey` index scan | 0.063 ms |
| Bounded queue cursor over the copied job table | `worker_jobs_pkey` index scan | 0.154 ms |
| Current validation job | Target/request primary keys and unique job-key index | 0.094 ms |
| Obsolete validation-job inspection | `worker_job_dispatch` bitmap index path; no obsolete jobs returned | 0.121 ms |

A real one-row legacy retention transaction took **0.0122 s**, including its connection/transaction boundary. The detailed plans and timing probe separately confirm unchanged original account references/cache and the four validation jobs.

## Regressions

The new tests exercise selection rollback under a fresh revision, preservation of later writes and immutable history, stale rollback refusal, invalid copy guards before any connection, the bounded PostgreSQL archive probe, crash recovery between snapshot commit and acknowledgement, and database failure before cursor commit. The latter uses actual SQLite/PostgreSQL triggers: the failed batch leaves neither retained rows nor an advanced cursor, then resumes successfully after the injected fault is disabled.

The complete run includes existing migration, catalog cutover and concurrent-publisher tests. Exact final output is retained in `page-validation-v12-receipt.json`.

## Issues found during verification

These were defects or missing inputs in the new verification harness; no production application change was needed:

1. Some C12 canary archive aliases pointed outside the mounted live archive. The probe was bounded to 16 distinct PDFs and recovered bytes only from explicitly supplied, read-only public evidence directories after checking the exact stored SHA-256. Recovered aliases were written only inside the disposable archive.
2. The first distinct-document query had an invalid PostgreSQL `ORDER BY`. It was corrected and a real PostgreSQL regression probe added.
3. The initial publisher acknowledgement called a nonexistent helper. The actual `JobQueue.finish` API was used; the resulting real crash gap was recovered and covered by regressions.
4. A metrics-only query initially used an unbound literal percent sign through the parameterized database adapter. It was corrected to a bound parameter and successfully executed on the copy.

Earlier failures remain in the private attempt logs and the primary receipt's `prior_failures`; they are not presented as successful first runs. Completed schema/backfill/validation gates were retained across explicit resumes.

## Scope, artifacts and alternative

The application/schema code remained exactly the V11 release. The CPU runtime was the already-installed `649c8030b78d…` image with that release mounted read-only; no dependencies or lockfiles changed. The original 69-page Diário replay from R05 was not rerun here, and this report does not claim qualification of another runtime image or current nationwide coverage.

Private working artifacts are retained at `/tmp/dentro-v12-20261111` on the bare metal and `/private/tmp/dentro-v12-proof` locally. Connection settings and account-row snapshots are not committed. Committed artifacts contain aggregates, decision hashes, query plans and sanitized outcomes.

All V12 containers finished or were stopped. BH Maps remained running with the same PID, **37264**, before and after the work. No commands changed live Dentro/Cisca services, GPU settings or the Docker daemon.

The strongest alternative was restoring the entire old database. It was rejected because it would overwrite later writes. The exercised approach restores current evidence/publication through fresh fenced operations while retaining immutable history and advancing revisions.

A final read-only audit explicitly found **three retained immutable decisions and four events**, with current selection generation **4** pointing to the earlier accepted decision. This check ran against the stopped/restarted disposable copy; it did not rely only on an assumption about the worker's implementation.

## Files changed

- `tools/validate_page_validation_upgrade.py`: guarded copy-only rehearsal, resumable verification checkpoints, archive recovery by exact hash, transaction/plan probes and immutable-history audit.
- `backend/tests/test_page_validation_upgrade_rollback.py`: regression cases for both database implementations and the isolated-copy guard.
- `docs/verification/page-validation-v12-complete.md`, `page-validation-v12-receipt.json` and the `v12/` evidence directory.

No application, frontend, dependency or schema implementation file was edited for this phase.

Final regression output:

```text
Ran 53 tests in 36.571s

OK
```
