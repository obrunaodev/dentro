# C04 — two-page directory handoff

Starting commit: `5f699dc`. Work was performed in the isolated C04 worktree. The unrelated drafts in the main worktree were not modified. No production data, service, route, image, schema or deployment was changed.

## Implemented

An explicitly configured and authorized institution directory can hand off an institution listed on its first page whose official website is identified on a separate detail page. The scanner retains both pages and their digests, checks the listed institution's identity and geographic and government scope, and creates the typed evidence used by the existing authority verifier. The verifier replays both archived pages before approving the institution and queues the existing reader-validation job. No model is required for the handoff.

Approval depends on the current parent authority, reader configuration, route, target, directory snapshot and detail observation. Revocation, conflicting identities, changed or unavailable detail evidence and changed configuration invalidate previously accepted evidence. The scan publishes the snapshot and admission jobs together; retries are bounded so a failed detail does not prevent later institutions from being examined.

## Verification

The affected test suites were run in `dentro-ingestion-v2:test` with synthetic fixtures on SQLite and an isolated PostgreSQL 16 database. The tests include the end-to-end handoff, replay and tampering, scope and identity mismatches, revocation, stale leases, changed evidence and configuration, retries, and concurrent publication. These are fixture tests, not live-source validation.

```sh
docker run --rm -v /tmp/dentro-c04-coverage:/work -w /work \
  -e PYTHONPATH=/work:/work/backend:/work/backend/tests \
  -e 'DENTRO_TEST_DATABASE_URL=postgresql://postgres:c04test@host.docker.internal:50117/c04test' \
  dentro-ingestion-v2:test python -m unittest \
  test_ingestion_directory_two_page test_ingestion_directory test_ingestion_authority \
  test_ingestion_discovery test_ingestion_listing test_ingestion_registry \
  test_source_discovery test_institution_inventory test_source_agent \
  test_research_workflow test_reference_data

Ran 247 tests in 135.577s

OK
```

## Limits

No real directory was configured or activated. Only the current directory page is processed; a continuation link is recorded as incomplete, and pagination remains C07. This result does not establish nationwide coverage. Deployment and live validation were not performed. Approving from a similar hostname alone was rejected because it cannot prove that a site belongs to the institution listed in the directory.
