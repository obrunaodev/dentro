# B01 — Admission and document association

- Owner: processing B. Base: `3629438`. Code commit: `5299d2f`.
- Start: 2026-11-09 17:54:22; verification finished 18:06:27, São Paulo. Status: complete for the isolated tests below. Deployment: no.
- Boundary: synthetic fixtures using existing prepared image and isolated SQLite/PostgreSQL. No live source or GPU check; no claim of complete national coverage.

## Reproduced issue and fix

`ingestion_container.link_relationship` classified `https://www.youtube.com/edital.pdf` with a matching edital title as `('owned', 'verified_container_literal_pdf')`: a public HTTPS check alone does not reject social hosts. The container scan would then create a document grant. The fix applies the existing `collectors.authority.source_host` policy, without introducing another list, before a scanned link becomes owned. An integration test exercises an inspected official page, verifies zero grants and zero fetch jobs, and another test checks the direct decision. A structured JSON document field was already rejected by its parser; a new test preserves that behavior. CDN file permission and source revocation remain covered by existing tests.

Four initially failing tests expected `RouteChanged` on revoked evidence. Current bounded proof-search logic deliberately acknowledges `superseded`, cancels the job and makes no network request. The two older tests were updated to assert that actual safe behavior, including database state and no fetch; this is not a change to the underlying permission policy.

## Verification

Prepared image `dentro-ingestion-v2:test`, private container `dentro-b01-postgres` on `dentro-ingestion-v2-test`, `PYTHONPATH=backend:backend/tests`, `DENTRO_DOWNLOAD_RESERVE_BYTES=0` only for the test container, and `DENTRO_TEST_DATABASE_URL=postgresql://postgres@dentro-b01-postgres/dentro_test`.

```text
test_ingestion_admission test_ingestion_container test_ingestion_auxiliary_records test_ingestion_events test_ingestion_c11_allocation test_ingestion_directory test_ingestion_link_section_permissions
Ran 171 tests in 108.831s

OK
```

Command: `timeout 240 python -m unittest test_ingestion_admission test_ingestion_container test_ingestion_auxiliary_records test_ingestion_events test_ingestion_c11_allocation test_ingestion_directory test_ingestion_link_section_permissions -q` inside the prepared runtime with the environment above. No skips reported. The separate focused SQLite test reported `Ran 3 tests in 1.068s` / `OK`. Earlier runs returned `Ran 166 tests` / `FAILED (failures=4)` before fixing the obsolete assertions, and a test-only initial 3-test trial failed while proving the JSON reader already rejected social document fields. PostgreSQL test container stopped after verification.

The suites cover same evidenced edition and competing editions, one authorization with separate editions, partial allocation, scoped homologation, organizer/directory authority, unrelated and social content, exact CDN grants and revoked evidence. They do not prove every live production publisher or every possible ownership path. B02 remains separate and must test deduplication, concurrent generations and route fencing.

Alternative considered: maintain another social-host list in the container reader. Rejected because the existing authority policy already owns that shared decision.
