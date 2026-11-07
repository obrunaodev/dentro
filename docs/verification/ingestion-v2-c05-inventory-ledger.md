# C05 — selected-scope inventory gap ledger

This report records the earlier partial C05 implementation. See [the follow-up verification](ingestion-v2-c05-relationships-pagination.md) for relationship checks and pagination.

Starting commit: `4070217`. The implementation is in the isolated C05 worktree; unrelated drafts in the main worktree were not modified. Evidence below uses synthetic fixtures, not live websites or a production database.

## Symptom and changes

C04's two-page scan did not retain the typed directory rows before detail-page processing. Therefore, an institution listed in a directory but not yet admitted to the source registry was absent from account coverage. The C05 SQLite reproducer initially failed with `ModuleNotFoundError: No module named 'app.ingestion_inventory_ledger'`, demonstrating that no account inventory ledger existed. Additional regressions reproduced omitted statewide municipal directories, stale policy evidence, a missing directory target, and failure to record a legacy directory fetch error.

The existing directory target now stores typed institution claims, archive location and checksum, source and reader revisions, and a fingerprint of the target and directory configuration. This retains observations independently of detail-page success; it does not grant authority. One-page typed listings use existing retained records and their source observations. Existing target and record tables remain the source of truth: no parallel institution registry or schema migration was added.

The authenticated `GET /api/collection/status` response now includes `inventory_ledger`. It restricts results to the saved jurisdictions, powers, states and cities; a statewide municipal directory is included when relevant, but its institution claims are filtered to the selected cities. It reports directory state and continuation information and separates missing institution linkage, pending authority, missing reader, and unproven listing enumeration. The institution publisher role can be missing, pending, or verified; gazette and organizer relationships are currently reported as `unknown`; this receipt does not yet resolve those relationships even if separate evidence exists. A failed legacy directory attempt is recorded as blocked while preserving its previous retry checkpoint.

The receipt deduplicates rows only where they resolve to the same currently verified publisher, retaining each supporting directory reference. Unverified claims remain separate because similar names or identifiers from different directories are not proof of shared identity. The expected selected-scope total remains null because the existing configuration cannot establish that all institutions are represented. No nationwide completeness percentage is calculated. At most 200 observed institution entries and 500 targets are returned; truncation flags indicate when those bounds were reached. The receipt does not yet provide pagination through entries beyond the 200-item limit. URL query strings and fragments are omitted from receipt links. Counts refer to the returned observed claims, and unverified claims can contain duplicates.

## Verification

Affected directory, authority, coverage, account and research suites passed on an earlier C05 snapshot, before the final receipt-output refinements:

```text
Ran 226 tests in 134.699s

OK
```

A subsequent affected-suite run passed before the final URL-redaction and last test additions:

```text
Ran 184 tests in 105.271s

OK
```

The final C05 ledger suite and legacy failure regression ran on the final code using SQLite and an isolated PostgreSQL 16 database:

```sh
docker run --rm -v /tmp/dentro-c05-coverage:/work -w /work \
  -e PYTHONPATH=/work:/work/backend:/work/backend/tests \
  -e 'DENTRO_TEST_DATABASE_URL=postgresql://postgres:c05test@host.docker.internal:63303/c05test' \
  dentro-ingestion-v2:test python -m unittest test_ingestion_inventory_ledger \
  test_source_discovery.SourceDiscoveryTest.test_failed_legacy_directory_records_blocked_and_retains_checkpoint

Ran 35 tests in 30.014s

OK
```

These include three observed institutions with two ready readers and one missing linkage, failed partition, policy and parent revocation, two directory targets for one approved publisher, mismatching identities, location/power isolation, statewide directory selection, configured target missing, one-page and two-page input, authenticated status response, response bounds, and URL query redaction. PostgreSQL tests were executed, not skipped.

## Release state and limits

Implemented: yes, in the isolated worktree. Tested: yes, with synthetic fixtures. Built: no application release image. Deployed: no. Activated: no. Existing scans without the new receipt fields must be refreshed before their observations can appear as current. No real directory was configured or live-validated in this task. C04 still requires real source configuration, and C07 remains responsible for proving pagination and archive coverage. Browser presentation belongs to C16.

The strongest alternative was using registry row count as the inventory denominator. It was rejected because registry rows can represent several channels for one institution and omit institutions never added to the registry.
