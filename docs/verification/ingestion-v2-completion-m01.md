# M01 — frozen duplicate assessment

Started 2026-11-09 17:54:26 America/Sao_Paulo; deadline 18:39:26. Baseline `3629438`. Status: complete for non-authorizing assessment; M02/M03 and deployment remain incomplete.

`assess_candidate` reads one C13 SQLite manifest read-only and evaluates only a recorded duplicate pair. It verifies manifest completion and snapshot label, frozen membership/bounds, actual parsed payload equality, original/current row equality, queued state, absent leases, and a supplied legacy-to-paused epoch transition. It preserves the original rows, decisions, payload and route evidence for a candidate passing these preliminary checks. Its only non-deferred result is `requires_destination_proof`, and **every result sets `retirement_authorized` to false**. It cannot write to PostgreSQL or retire jobs. Caller-supplied rows and route transitions are not authoritative until independently read and locked in the eventual executor transaction.

Current `worker.execute_job` maps both attachment kinds to the same handler, but this implementation conservatively requires the same kind: cross-kind candidates remain deferred until equivalence is proven at the transition. Frozen snapshot metadata identifies historical input; no equality against a live database transaction snapshot is required. A job missing from the frozen manifest, even if its ID sorts within its old boundary, is excluded from this selection. A representative also selected as duplicate is rejected. M02 must prove that work survives; M03 must lock/revalidate all evidence, fence routes and leases, and atomically journal before cancellation. No live migration functionality is wired or deployed.

Tests in the existing `dentro-ingestion-v2:test` container, with fresh isolated PostgreSQL 16 and existing dependencies:

```text
docker run --rm --network dentro-ingestion-v2-test -v /private/tmp/dentro-completion-migration:/work -w /work -e PYTHONPATH=backend:backend/tests -e DENTRO_TEST_DATABASE_URL=postgresql://postgres@dentro-m01-test-pg/dentro_test dentro-ingestion-v2:test python -m unittest test_ingestion_migration_assessment test_ingestion_queue_manifest -q
Ran 28 tests in 8.741s

OK
```

Evidence: synthetic manifest validation and C13 manifest capture against SQLite plus existing PostgreSQL preview checks. Tests cover current-row changes, source/fence mismatches, malformed input, incomplete manifest, representative cycles, stale route transition and no cancellation. One intermediate test-edit attempt failed with an unterminated test string and was corrected before the recorded passing run. No live database, other services, GPU or unrelated drafts were changed.

Strongest alternative: directly use equal-payload candidates as the retirement list. Rejected because equal payloads do not establish a valid surviving destination, current permissions, lease safety or current route ownership.
