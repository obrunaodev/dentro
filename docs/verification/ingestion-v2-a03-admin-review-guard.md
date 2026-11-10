# A03 administrator review and cache guard

Isolated branch based on replay commit `0bed821`; not deployed. Manual administrator reviews now return HTTP 409 while any gazette replay is pending or has not yet published its replacement snapshot. This is deliberately global because a new review can refer to an observation without an existing workspace ID. It does not require the administrator to identify affected records.

The API captures the hierarchy replay revision before reading the observation. The repository rechecks the revision and replay state inside its write transaction, with PostgreSQL admission-pool then catalog-row locks. The final response checks again. If a replay starts between the save and snapshot publication, HTTP 409 explicitly states that the review was saved. All `/api/` responses receive `Cache-Control: no-store`, including rejected untrusted origins. This does not control previously cached or direct static/CDN snapshots; hosting configuration remains a deployment gate.

Before changes, the pending replay endpoint returned 404 rather than 409, and the write transaction had no replay revision check: four SQLite/PostgreSQL tests returned `FAILED (failures=2, errors=2)`. After changes the same four returned `Ran 4 tests in 4.090s` / `OK`. A real PostgreSQL concurrent transaction holding the catalog row and starting replay before a review write returned `Ran 1 test in 1.603s` / `OK`: the review waited, rechecked and did not write.

Prepared runtime with isolated PostgreSQL and SQLite: `python -m unittest test_ingestion_replay_guard test_api_cache_policy test_snapshot -q` returned `Ran 42 tests in 55.194s` / `OK`. Three ordinary review tests (incremental save, evidence URL validation and stale edit rejection) returned `Ran 3 tests in 3.132s` / `OK`.

The snapshot and review suites previously failed at setup because the reference registry was missing. Seeding the existing fixture removes that setup failure; the full 26-test pair then returned `FAILED (failures=1, errors=2)` due three history/profile cases expecting access while registration is not confirmed future/open. Running the exact seeded fixtures against unchanged `0bed821` produced the identical three failures; they remain unresolved and are not asserted to pass. No production registry, GPU, queue or other drafts were changed.

Strongest alternative: guard only existing opportunity IDs. Rejected because administrator reviews can create a new record directly from an affected observation without an existing workspace ID.

## Review fixture follow-up

The three history failures were caused by test data that left registration unconfirmed while requesting an eligible profile analysis. The history-progress, subscription and Unicode-summary cases now use an authorized opportunity; an additional test verifies that a saved opportunity with unconfirmed registration is rejected with HTTP 409. No production eligibility rule changed. The exact prepared-runtime command `PYTHONPATH=backend:backend/tests DENTRO_DOWNLOAD_RESERVE_BYTES=0 python -m unittest test_snapshot test_review_api -q` returned:

```text
Ran 27 tests in 11.574s

OK
```

This check ran on SQLite. It tests API functions in a prepared container; it is not a browser or deployment test.
