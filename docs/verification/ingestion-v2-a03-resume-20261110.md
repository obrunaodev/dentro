# A03 continuation — 10 November 2026

Started 09:26:51 São Paulo; 45-minute deadline 10:11:51. Local implementation only; no production migration or deployment.

## Completed in the isolated integration branch

- Staged large-group replay `c521c92` / `cef8ecc` and invalid archived-listing peer requalification `09c2de0` were integrated as `7a50f72`, `851efe8`, `bb8801e`. The peer fix keeps a malformed or changed official listing in a retryable state without hiding unrelated `ValueError`s. Group replay remains subject to production-copy and evidence/locking release checks.
- Cached vision response recheck `fceadc8` and duplicate shared-cache protection `52f8675` were integrated as `da5dbf5` and `f6cb832`; the later queued-peer and concurrent recheck fix `bdb8fb2` was integrated as `d68335a`. Rechecks use CPU without a model request, retain rejected evidence, fence current source/lease/input, and avoid redundant model calls for peer jobs. Existing dead model jobs can be explicitly retried; no new retry endpoint was added for a peer with no existing base model job. A model call already started cannot be cancelled when another peer completes recheck.
- Three history API test fixtures were corrected to use authorized opportunities when testing an eligible history workflow; a separate regression asserts unconfirmed registration returns 409. No production eligibility rule changed.

## Verification

Prepared `dentro-ingestion-v2:test`, isolated SQLite/PostgreSQL, `DENTRO_DOWNLOAD_RESERVE_BYTES=0` only in test container. On this integration branch:

```text
python -m unittest test_ingestion_gazette_large_group test_ingestion_gazette_replay test_ingestion_edition_acquisition -q
Ran 61 tests in 85.624s

OK

python -m unittest test_ingestion_migrate test_ingestion_cutover test_ingestion_replay_guard test_ingestion_gazette_large_group test_ingestion_gazette_reverify -q
Ran 204 tests in 198.481s

OK

python -m unittest test_ingestion_gazette_large_group test_ingestion_gazette_repair test_ingestion_gazette_reverify test_job_queue -q
Ran 210 tests in 205.907s

OK

python -m unittest test_snapshot test_review_api -q
Ran 27 tests in 14.353s

OK
```

The isolated test PostgreSQL was stopped. These are fixture-based, not production-copy or browser tests.

## Official sample and remaining gates

Original TCE-MG PDF SHA-256 `69b8aa8bf22702137bc85f9451b8b0422a1a757f06618d2726dcbbdb01a56936`: a fresh four-region Qwen response for page 40 passed existing independent OCR and numeric completeness checks. Page 65 failed both two- and four-region checks; its exact `25.0` discrepancy is detailed in `ingestion-v2-a03-page-65-handoff.md`. **68 of 69 pages accepted across separate runs** does not prove one assembled full-edition replay or catalog attribution. The bounded GPU test temporarily stopped the previously-running `bh-map-qwen-worker`; after cleanup read-only inspection confirmed it running with its compute process on both GPUs, and no canary containers. Other services and GPU runtime/clocks were unchanged.

The original verified production-shaped PostgreSQL copy is the same copy already mutated by C12/C13; no second verified rollback copy exists. No A03 migration was run against it. A separate disposable clone and tested backup/restore are required before production-copy claims. Old static/CDN snapshot access remains unverified. The exact evidence, competing safe approaches, and adversarial acceptance tests for page 65 are in the page-specific handoff; do not weaken number matching or inject the expected answer. A03 remains incomplete, unmerged into the main worktree, and undeployed.
