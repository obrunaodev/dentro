# ST10 — Operation receipts and writer capability

Implemented and tested on an isolated PostgreSQL 16.14 database on 2026-11-15.
Baseline: `92fe3e4` on `codex/v12-pdf-fallbacks`.
Time box: 14:46:08–15:31:08 UTC; no live deployment or mode activation.

## Contract and implementation

Additive schema 63 was the next available registered version. It adds immutable,
bounded operation receipts and a nullable enqueue-cycle identity on worker jobs.
Applying the schema does not populate old jobs, rewrite observations, or enable
normalization. Both current-schema replay and additive replay preserve data.

An operation binds source, purpose, stable owner, expected context/checkpoint,
and input hashes. The owner is an enqueue cycle with the actual stored job kind
and payload, or the existing typed listing/edition request generation. History
work also binds its focused contest and research identity. Receipt descriptors
contain digests rather than another document body. The receipt and existing run,
observation, content references, progress and outbox writes share the caller's
transaction. Expensive collection and content preparation stay outside locks.

Concurrent identical commits resolve to the original run and observation IDs.
A retry keeps the original `checked_at`; a new enqueue cycle creates a new real
check even when the database reuses the job row. Existing queued/running work
retains its cycle across lease renewal, expiry, reclaim, retry and deferral.
Old jobs without a proven cycle and callers without an owner retain separate
audit rows while sharing their heavy content through the existing storage layer.

Generic source/backfill/history retries can resume a uniquely identified
successful or partial committed result before collecting an advanced checkpoint
again. They invoke the existing fenced materializer; classification is not moved
inside the receipt transaction. Ambiguous scopes are not resolved arbitrarily.
Newer forced-refresh requests remain pending when an old result resumes.
Typed listing and edition checkpoints retain their route, lease and generation
guards; an already committed exact checkpoint forces checkpoint reload rather
than replaying an old acknowledgement against new work.

The strongest alternative was lease-token-only identity. It was rejected because
reclaim rotates that token and would duplicate the same committed operation.
Byte-only deduplication was also rejected because distinct real source checks
must retain their own freshness and audit history.

## Database enforcement

Only in `normalized_required` mode, a deferred commit trigger requires matching
canonical storage evidence and rejects eligible heavy inline text. Small inline
metadata remains supported through the canonical writer. Unknown metadata at
non-codec paths is not mistaken for extractable text. Inserts and updates are
checked against their final row state and storage generation.

The check reads the protected database control row with a share lock. Its
security-definer function pins the migration's trusted schema search path,
including placing temporary objects last; public direct execution is revoked.
Tests prove that an ordinary obsolete writer cannot bypass it with a self-
declared capability setting or a temporary shadow control table. Receipt source
ownership and the receipt-backed source run's source/time identity are immutable.

This is the ST10 writer-awareness fence, not ST14 runtime-role qualification.
Canonical positive fixtures use the private database owner; existing restricted
application/validator format-2 privileges are not loosened. A privileged owner
able to alter database guards is outside this enforcement boundary. No live
mode may be enabled until shared consumers and runtime roles are qualified.

The installed psycopg 3.3.6 context manager was inspected: a deferred COMMIT
exception bypasses its later close call. Repository connections now close in
`finally`; rejected-commit regressions verify closure and retained original data.

## Verified PostgreSQL results

Evidence root on iaia:
`/home/iaia/dentro-st10-20261115T145700Z`.
Local receipts: `/private/tmp/dentro-st10-20261115`.

```text
focused.log:
Ran 23 tests in 118.074s
OK

final.log:
Ran 62 tests in 292.291s
OK

update-check.log:
Ran 8 tests in 37.544s
OK

schema-local-client.log:
Ran 1 test in 6.292s
OK

boundary-guard.log:
Ran 9 tests in 3.302s
OK
```

Runs overlap existing cases; these counts are not a claim of distinct-test total
or a whole-repository test run. No skips occurred in these selected runs. The
new operation suite has 13 cases: its first 12 ran in `final.log`; the final raw-
update rollback/connection-close case ran in `update-check.log`.

Coverage includes two-connection duplicate commits, failure before receipt commit
with complete rollback, reclaimed post-commit materialization without HTTP,
unchanged IDs/outbox, distinct contexts/inputs/sources/purposes/cycles, per-contest
history scopes, legacy no-owner behavior, ordinary-role insert rejection, raw
update rejection, additive schema replay, queue retry budgets, scheduler paths,
existing publication fences, direct listing/gazette writers and dedup semantics.

Initial diagnostic logs are preserved. An early test used the adapter's empty
parameter tuple for raw DDL containing `%ROWTYPE`; the fixture now executes raw
DDL through the driver's no-parameters interface, as schema setup does. A role
test exposed share-lock privilege requirements; the protected definer check
replaced the unsafe alternative of granting UPDATE on the control row.

The full-schema psql replay timed out at its unchanged 30-second command limit
over the Mac-to-database connection, including once in a fresh isolated database.
Running the same test with psql beside the private database passed in 6.292
seconds, without changing SQL, timeout, database limits or application behavior.
The task-only client wrapper forwards stdin to that container's existing psql;
no package was added and no live database was used. Both timeout logs remain.

## Preservation and release limits

Only existing images and task-owned containers were used. The private database
had no published port, 0.5 CPU and 768 MiB RAM; runners had 1.5 CPU and 3 GiB RAM,
read-only source mounts, no GPU devices or model endpoint, and nine-minute caps.
The task-owned SSH forwards were closed. Only the task's PostgreSQL container was
stopped after verification; its synthetic rows, database files, source and logs
remain retained. No production data was copied, normalized, deleted or restored.

Final source hashes and before/after service inventories are retained in
`source-verification.json` and `service-verification.json`. No other draft,
live control row, GPU setting, host runtime or application deployment was changed.
All pre-existing application/GPU container identities, states and PIDs were
unchanged except the previously recorded recurring restart of
`dentro-database-backup-1`: its restart counter rose from 81 to 82 while remaining
running. No task command targeted that service; its exact PID/start-time change
is recorded without investigating or altering that unrelated service.
The eleven tested Python file hashes match the final checkout, Python parsing
passed, and `git diff --check` passed.
This phase does not complete the later migration, activation or recovery gates.
