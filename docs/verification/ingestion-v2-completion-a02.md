# A02 — pagination, checkpoints and bounded inspection

Started 2026-11-09 18:08:54 São Paulo; 45-minute deadline 18:53:54. Base `c3836b4`, code commit `a108661`. Status: **incomplete**: the scoped error-page fix is verified, but a separate existing allowed-redirect acquisition failure remains, and publisher-side search-result-cap behavior has not been established. Not deployed; no live writes or GPU work.

## Fixed and tested

A typed HTML reader could treat HTTP 200 `Access denied` HTML as a legitimate empty listing when the configured empty selector happened to match the response. The new test failed before the fix: `AssertionError: ValueError not raised`. The fix moves the existing health-check detector into `collectors/html_error.py`, reuses it in `coverage_worker.py`, and rejects error pages before interpreting typed listing records. A legitimate empty result still succeeds. A listing-worker test confirms no candidates and no bounded-complete coverage are created for an error response.

Inspected `ingestion_inventory_pagination.py`, `ingestion_listing.py`, `ingestion_inspection.py`, `ingestion_inspection_cpu.py` and reader tests. Existing regression coverage exercises >200 directory institutions, duplicate page/cursor gaps, missing terminal proof, page failure/retry, forced refresh with unfinished pagination, and unchanged inspection-budget exhaustion. Added an evidence-budget-limit regression and a persisted pagination checkpoint test that reopens a repository and resumes page two. This last test simulates repository reopening; it does not kill and restart an operating-system worker process.

Prepared `dentro-ingestion-v2:test`, `PYTHONPATH=backend:backend/tests`, `DENTRO_DOWNLOAD_RESERVE_BYTES=0`, isolated `postgres:16-alpine` and `DENTRO_TEST_DATABASE_URL`:

```text
python -m unittest test_ingestion_listing_evidence test_ingestion_listing_redirects test_ingestion_listing test_ingestion_inspection test_ingestion_inventory_pagination test_durable_workers -q
Ran 150 tests in 69.279s

OK
```

The added restart tests were run afterwards in SQLite and PostgreSQL:

```text
python -m unittest test_ingestion_listing.ListingSqliteTest.test_pagination_checkpoint_survives_repository_restart test_ingestion_listing.ListingPostgresTest.test_pagination_checkpoint_survives_repository_restart -v
Ran 2 tests in 1.076s

OK
```

All inputs above are synthetic fixtures; no real source or nationwide coverage claim follows.

## Remaining acquisition failure

An earlier prepared-runtime suite including `test_ingestion_institution_acquisition` returned:

```text
Ran 173 tests in 94.177s

FAILED (failures=2)
```

Both SQLite and PostgreSQL variants of `test_allowed_redirect_is_the_relative_link_base_and_retains_transport_evidence` failed (`'broken' != 'enumeration_ready'`). The SQLite test also fails unchanged at clean coordinator baseline `c3836b4`. The retained failure reason is `Institution transport request identity changed`: the acquisition path calls the card reader with the redirected final URL while still holding original response evidence whose request URL is the original root. The mismatch blocks acquisition of that allowed redirect. This issue was not modified because A02 limits work to one reproduced reader-family fix. The regression suite above intentionally omits the containing acquisition module; it is not evidence the acquisition test passed.

The 1,000-entry pagination evidence limit is now tested and produces an explicit gap; it is not evidence that every publisher-imposed search result cap is detected or correctly partitioned. The next continuation should fix the allowed-redirect provenance handling with its existing regression and test publisher-cap semantics using an independently evidenced protocol. Do not loosen URL namespace or transport checks to satisfy the fixture.

Strongest alternative: treat a matching empty selector as conclusive. Rejected because an HTTP-success error page may reuse the same structure and falsely mark the period covered. Existing detectors are conservative; a blocked page remains a visible gap, not proof of absence.

## A02 continuation — allowed redirects and known result caps

Continued at 18:16:20 under the same 18:53:54 deadline. Code commits `81218b1` and `e440bad` resolve the two remaining scoped findings above.

- An allowed redirect used its final URL as if it were the original request on the second card-reader pass. The fix passes the actual requested URL and retains the final URL separately. It preserves the original namespace checks and rejects mismatched request evidence. The previously failing unmodified regression now passes. A separate navigation → redirected card listing fixture confirms both requested and final URLs survive in the receipt.
- When an official source has an evidenced result cap, its declarative reader recipe can now set `pagination.result_cap` to a positive integer. This is backend source configuration; no browser configuration UI was added. Once observed rows reach that cap, the crawler retains the records and sets the listing gap reason `publisher_result_cap_reached` instead of claiming bounded completeness. It does not automatically partition or retry the query. Engineering must configure an evidenced cap and a supported narrower partition before that source can claim a completed capped window. No source-specific value is hardcoded.

Unknown publisher caps remain an inherent coverage limitation: if the site silently reports an apparent total below an undocumented cap, this change cannot infer that limit. Exact equality with a known cap conservatively reports a gap even if the true total happens to equal the cap. The reviewer or source maintenance process must use independent publisher evidence; a successful query alone does not establish exhaustive search semantics.

The final combined command used the existing `dentro-ingestion-v2:test` image with an isolated PostgreSQL database and test-only `DENTRO_DOWNLOAD_RESERVE_BYTES=0`:

```text
python -m unittest test_ingestion_listing_evidence test_ingestion_listing_redirects test_ingestion_listing test_ingestion_inspection test_ingestion_inventory_pagination test_ingestion_institution_acquisition test_ingestion_institution_card_reader test_durable_workers -q
Ran 204 tests in 127.403s

OK
```

This includes SQLite and PostgreSQL cases, the prior failing redirect tests, known cap coverage, error-page handling, forced refresh, pagination and inspection checks. The repository reopening test verifies a persisted cursor with a new repository object; it does not prove an actual worker-process crash recovery. Tests use synthetic fixtures; no live source completeness claim follows.

**A02 status: complete for the scoped local behavior with the above limits.** No deployment or live write occurred. The strongest alternative for a known cap is to accept the publisher's matching total as complete; rejected because the reported total itself may be capped. Unknown search semantics and real-world protocol verification remain source-coverage work.
