# B02 producer amplification verification

9 November 2026. Started 18:09:06, isolated worktree base `c3836b4`; no deployment, production changes, GPU work, shared files, or unrelated drafts. Deadline 18:54:06 America/Sao_Paulo.

Status: **incomplete acceptance**, with verified existing behavior and two additional tests in commit `d540fd1`. We did not reproduce an application defect or change application code. The complete QUEUE-01/07 acceptance is not yet established: the new two-origin-group concurrency fixture is not an actual two-account end-to-end test; the five-way concurrent registration/apply/refresh/revocation/alias-merge barrier from QUEUE-07 has not been run as one test. No assertion is made about live production performance or v2 deployment.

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
