# P08 checkpoint — incomplete, not deployed

Baseline: `09a50f9`, initially clean `/Users/bruno/projects/dentro-v12-pdf-fallbacks`.
Implementation stopped after the requested 45-minute budget was exceeded. The clock reported 03:30:33 UTC at entry, 03:50:01 UTC during the second test analysis, then 05:08:59 UTC and 06:23:41 UTC at later checks. Command durations do not explain these jumps; no timing cause is established. Do not describe this as a completed 45-minute phase.

## Implemented locally, not finally verified

- `retire_jobs` now requires an authenticated registered manifest and candidate-to-P07-obligation IDs. The old reason-only API fails before cancellation. P09 CLI inputs remain unimplemented.
- Frozen manifest hashing/parsing occurs outside cutover locks; the registration identity is rechecked under a database share lock.
- New additive schema version **60** was checked free before allocation. Owner-only retirement bindings/members preserve exact selected IDs, original fingerprints, outcomes and proof receipts. Existing journals remain unchanged in format.
- Plan membership is fixed, unsupported/missing/stale proofs defer, and deferred IDs remain addressable after scanning. Counts derive from protected membership rather than mutable caller claims.
- Original row, validated proof, cancellation, membership outcome and migration cursor are written in one transaction. Representatives are reserved across bound plans and cannot be selected for cancellation by another batch.
- Route locks and a nonblocking maintenance advisory lock precede canonical proof locks; the existing queue maintenance lock is acquired afterward with NOWAIT. Lock/deadlock/serialization/statement-timeout errors roll back before reporting contention. No network or extraction work occurs under these locks.
- P07 validation now rereads the final locked obligation, rejecting a concurrent blocked-state change. Provenance proof rows receive a share lock. This strengthens integration locks; it does not change ownership transitions or acceptance thresholds.
- PostgreSQL initialization, explicit legacy-file initialization and role provisioning include the new owner-only schema. No live database was migrated.

## Actual test evidence

Evidence: `/Users/bruno/.local/state/dentro/p08-20261114`.

`first.log`: `Ran 31 tests in 16.917s`, one failed fixture: the lease test tried enqueueing after pause; the queue correctly refused it.

`second.log`: `Ran 48 tests in 20.596s`, six fixture errors: direct historical job inserts omitted required `max_attempts`, affecting three cases on each backend. Other executed cases passed, including initial PostgreSQL contention/destination-change/late-obligation race checks. This is not an all-green result.

Those fixtures were corrected to seed actual legacy rows with complete queue fields. Additional cursor-failure, shared-representative, runtime-permission, nondefault-budget and applied-work cases were then added. **The corrections and latest added cases have not been rerun.** No final hash-qualified green run or release approval exists.

The code is uncommitted. Earlier speculative/broad retirement tests in `test_ingestion_migrate.py` were removed because reason-only cancellation is intentionally forbidden; the new proof-based tests must pass before committing their replacements.

## Resume in one bounded turn

1. Verify worktree hashes against `checkpoint-files.json` and inspect the working diff; preserve all previous specs/reports.
2. Use only the existing task-owned local PostgreSQL/probe containers. They are stopped/exited. Never target a live URL. The private probe script was restored to its prior contents; write the intended bounded module list explicitly.
3. Run `test_proof_retirement` and `test_ingestion_migrate` first with `PYTHONPATH=backend:backend/tests` and explicit isolated `DENTRO_TEST_DATABASE_URL`. Split batches before the 768 MiB temporary database fills; do not treat DiskFull as an application defect.
4. Resolve any real failures dynamically. Check the latest direct job inserts, the cross-plan representative case, the new applied-work case and restricted-role provisioning first.
5. Ensure PostgreSQL race tests establish a real wait, prove destination/provenance/blocked-obligation changes cannot publish retirement, and verify NOWAIT contention leaves no partial journal/cursor. Run both trigger rollback points, retries and idempotent concurrent calls.
6. Run inherited `test_ingestion_continuity`, `test_retirement_selection`, `test_ingestion_queue_manifest` and role/legacy-reader regressions in separate bounded batches. The explicit SQLite compatibility class reads old-file fixtures; application runtime stays PostgreSQL-only.
7. Recheck schema replay, no startup backfill, old journal readability, old broad-plan refusal, deferred retry, representative protection and unchanged retry budgets. Review the global membership reservation and lock order, including interactions with a real queue writer.
8. Record exact final results, skips, tested hashes and any remaining gaps; commit only after passing evidence. Do not advance P09, deploy, retire real jobs or claim P08 complete until its gates pass.

All real services, other drafts and live data were left untouched. The task-owned database was stopped and the test client is exited. No dependency or image was added.
