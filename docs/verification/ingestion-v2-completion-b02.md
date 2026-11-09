# B02 producer amplification verification

9 November 2026. Started 18:09:06, isolated worktree base `c3836b4`; no deployment, production changes, GPU work, shared files, or unrelated drafts. Deadline 18:54:06 America/Sao_Paulo.

Initial checkpoint was incomplete, with verified existing behavior and two additional tests in `d540fd1`. The continuation below reproduces and fixes a PostgreSQL deadlock and adds the requested account/extraction and five-operation race checks. B02 is implemented and verified against synthetic fixtures; full source-listing-to-browser integration and production-shaped lock-duration measurement remain later release gates. No assertion is made about live performance or v2 deployment.

## Verified contract for M02

`ingestion_inventory._schedule_owned_work` requires the owned grant and either requests a shared fetch or calls `ingestion_work.request_association`. The association ID derives from canonical workspace, resource and unit. `resource_provenance` stores distinct edges separately. A changed effective input increments the desired generation; unchanged provenance does not. The stable reconciliation queue key is `contest_resource:<association_id>`. `begin_association` pins an immutable semantic generation under its route and lease, and completion checks the current epoch, lease and permission before applying or scheduling a newer generation. For safe migration, a matching queue key alone is insufficient: M02 must verify current ownership and valid permission, plus a durable runnable or already-applied destination; an ambiguous source or stale/terminal destination must defer retirement.

The actual caller search found v2 `request_association` calls in inventory and semantic-layout paths. Legacy attachment callers remain under the legacy route; v2 and legacy ownership is fenced by current route mechanisms. This is source-level evidence and passing fixture tests, not an exhaustive proof of all production behavior.

## Tests

Prepared `dentro-ingestion-v2:test`, clean worktree, isolated ephemeral PostgreSQL 16 database, `PYTHONPATH=backend:backend/tests`, `DENTRO_DOWNLOAD_RESERVE_BYTES=0`. PostgreSQL credentials remained isolated; temporary server stopped after tests.

`timeout 300 python -m unittest test_ingestion_contracts test_ingestion_fetch test_ingestion_resource_refresh test_ingestion_listing -q`:

```text
Ran 101 tests in 55.392s

OK
```

This suite covers 10,000 provenance edges, sequential revision coalescing, changed input during execution, force-refresh during fetch, route-epoch and lease fencing, and independent PostgreSQL registration and refresh connections. This run began before the two newly added tests were loaded.

`python -m unittest test_ingestion_contracts.IngestionContractsTest.test_shared_bytes_keep_distinct_concurso_associations test_ingestion_contracts.IngestionPostgresTest.test_shared_bytes_keep_distinct_concurso_associations -q`:

```text
Ran 2 tests in 1.028s

OK
```

`python -m unittest test_ingestion_contracts.IngestionPostgresTest.test_concurrent_ten_thousand_provenance_edges_coalesce -q`:

```text
Ran 1 test in 0.959s

OK
```

This last test uses four concurrent PostgreSQL clients and 10,000 synthetic provenance edges in two origin groups. It verifies one association, one job, one resource version and all 10,000 edges; it does not exercise separate real user accounts or prove a real PDF is extracted once.

`timeout 180 python -m unittest test_ingestion_merge -q`:

```text
Ran 24 tests in 11.755s

OK
```

The merge suite includes separate independent-connection alias registration/merge and stale-result fencing checks, not the five-way QUEUE-07 barrier. Strongest alternative considered: replace the queue with another deduplication layer. Rejected because existing association identities and queue key already coalesce the measured inputs, and no production defect justifying another layer was reproduced.

## Continuation: race reproduction and lock-order repair

A PostgreSQL five-operation fixture exposed a real deadlock while a registry authority revision and a workspace merge raced: the registry projection upsert held a projection-request row and waited for the workspace FK lock; the merge held the workspace and waited for the projection row. PostgreSQL chose a transaction as the deadlock victim; no live database was involved.

`SourceRegistry.revise` now locks the affected workspace rows in sorted ID order before either existing projection invalidation upsert. It does not acquire a global admission-pool lock. The pre-existing registry row lock and verified authority checks still govern publisher revisions; nested source-registry callers and wider concurrency combinations are not proven exhaustively by these tests. The sorted workspace scan can lock many workspaces for a widely referenced source and needs production-shaped lock-duration measurement before activation.

A deterministic PostgreSQL test held the workspace lock, started the actual registry revision, then verified the projection row remained lockable by the workspace holder. With this new test against the unmodified `3629438` application code, the result was:

```text
Ran 1 test in 1.847s

FAILED (errors=1)
```

The error was `psycopg.errors.DeadlockDetected` while locking `ingestion_projection_requests`. With the revised code:

```text
Ran 1 test in 0.925s

OK
```

A five-thread PostgreSQL fixture races first registration of a separately granted document association, completion of an existing association, a resource refresh, actual registry authority rejection, and workspace merge. The apply waits for rejection to complete before committing; it must be fenced. With the final sorted-lock implementation, this fixture passed 12 independent runs. This is a synthetic fixture; it does not prove every possible transaction interleaving. It checks that rejected-authority work cannot apply stale facts and there are no duplicate active association job IDs. It does not itself prove that a cancelled/deferred first registration is recovered after later authority reapproval.

Two persisted users with identical saved scope and source selection supplied 10,000 synthetic provenance edges to the same association, then performed an actual CPU extraction of a one-page PDF. The SQLite and PostgreSQL fixtures each observed one extraction child and one retained page:

```text
Ran 2 tests in 2.582s

OK
```

This test calls `request_association` directly after resolving the users' selected sources; it is not a source-listing-to-browser replay. The separate four-client PostgreSQL test covers concurrent submission of 10,000 provenance edges.

The source registry/admission/merge suite against the final sorted-workspace-lock code reported:

```text
Ran 94 tests in 43.311s

OK
```

A broader prepared-runtime suite (`test_ingestion_authority`, `test_ingestion_directory`, `test_ingestion_issuer_followup`, `test_ingestion_organizers`, `test_ingestion_organizer_acquisition`) reported `Ran 179 tests in 159.010s` and `FAILED (failures=2)`. Both failures were the same existing organizer-revocation expectation (`RouteChanged not raised`) on SQLite and PostgreSQL. Running those two tests against untouched baseline `3629438` reproduced both failures: `Ran 2 tests in 2.276s`, `FAILED (failures=2)`. The expected exception must be investigated against the actual cancellation/no-network behavior before this unrelated baseline discrepancy is considered resolved. It must not be silently excluded from release reporting.

Final merge suite plus the two-account extraction cases, on the final code, returned:

```text
Ran 28 tests in 14.568s

OK
```

The separate authority, directory, issuer-followup and organizer-acquisition suites excluding the previously failing organizer test module returned:

```text
Ran 140 tests in 91.781s

OK
```

The strongest alternative was to acquire the global admission-pool lock during all source revisions. It was rejected because nested callers can already hold other locks, creating a new lock-order inversion and serializing unrelated admissions. The adopted workspace-only ordering fixes the reproduced cycle without taking that global lock, while the broader nested-caller matrix and production lock-hold time remain release risks to measure.
