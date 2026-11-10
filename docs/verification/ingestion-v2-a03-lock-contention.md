# A03 ingestion admission contention

2026-11-09. Isolated local implementation only; no service, GPU, or unrelated draft changes.

## Change

`require_record_context` locks official source records before several operations acquire the global admission pool. Projection acquires the pool before checking its records. Waiting for the pool while holding the record can therefore deadlock with a projection holding the pool and waiting for that record. Evidence must still be locked before admission; simply moving the pool lock before authority checks would invert other established dependencies.

The record-before-pool admission, merge, container, linked-act preview, lead, edition and PDF turn-preparation paths now try the pool lock without waiting. If busy, they roll back their transaction and raise the distinct `IngestionContention` exception. A leased worker defers the same job without consuming an attempt; a container-refresh scheduler skips the current candidate and retries through its bounded cursor on a later round. The dispatcher main loop survives transient contention; an API returns HTTP 503 with `Retry-After: 1` and `Cache-Control: no-store`. This is not `RouteChanged`: a busy lock must never be treated as evidence revocation or cancel legitimate work.

PostgreSQL advisory locking is per transaction and reentrant; SQLite continues to use its existing transaction serialization. Callers outside the worker/scheduler/API boundaries must handle `IngestionContention` explicitly. A future grouped gazette proof lock can raise the same exception but needs separate proof of fairness, correct lock coverage and scheduler/API handling. This change does not implement large-group replay.

## Verification

A real PostgreSQL admission job was executed while another transaction held the pool. Before the fix, it waited three seconds while holding source evidence (`Ran 1 test in 3.955s` / `FAILED (failures=1)`). After the fix, that job deferred with its attempt count unchanged and successfully admitted the same record on retry. The independent container-refresh scheduler test also returned without waiting and resumed the same work when the pool became available:

```text
Ran 2 tests in 2.394s

OK
```

Prepared runtime, isolated PostgreSQL plus SQLite: `test_ingestion_admission test_ingestion_container test_ingestion_merge test_ingestion_edition_acquisition test_ingestion_container_refresh`, with test-only disk reserve disabled:

```text
Ran 131 tests in 97.581s

OK
```

The original merge concurrency test expected the old blocking pool acquisition; it now verifies transient contention followed by a successful merge containing the newly added record. The CPU extraction/admission-pool/API-cache suite after the nonblocking extraction change reported:

```text
Ran 76 tests in 68.705s

OK (skipped=1)
```

The skipped case requires the optional dedicated Docling image and models. Broad replay/permission paths, scheduler integration with a new proof-scope lock, starvation under sustained pressure, production lock duration and live deployment remain unverified. The strongest alternative was acquiring the pool before validating records. It was rejected because other source and hierarchy paths must acquire evidence locks before the pool; changing that global order without a full caller migration could introduce different deadlocks.

A subsequent deterministic PostgreSQL two-connection test acquired the actual discovery-record lock first in one transaction and the admission-pool lock first in another, then made each attempt the other's lock in the former deadlock order. The record-first transaction deferred, releasing the record; the pool-first transaction completed:

```text
Ran 1 test in 1.138s

OK
```

This reproduces the relevant lock order with actual `require_record_context`, not the full projection and worker pipeline. It complements, rather than replaces, the separate real admission-worker deferral/retry test above.

An additional PostgreSQL worker integration check held the pool while an actual queued `ingestion_merge` job executed. The worker deferred without spending an attempt, then successfully merged the same work after the holder released the pool:

```text
Ran 1 test in 1.212s

OK
```
