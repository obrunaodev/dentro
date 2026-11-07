# C04 — directory handoff progress

This report records the earlier partial implementation. See [the two-page handoff verification](ingestion-v2-c04-two-page.md) for the subsequent work and its current limitations.

Starting commit: `9d855c1`. Work was performed in the isolated C04 worktree based on the C03 and C02 commits. No application image was built and no deployment, route activation, production write or schema migration was performed. The main worktree's unrelated drafts were not modified.

## Reproduction and implementation

A synthetic, authorized directory was configured with an activated, enumeration-ready typed channel. An `official_directory` job nevertheless invoked the legacy directory scanner instead of the typed listing pipeline. The focused reproducer failed with `AssertionError: Legacy scanner must not run` before this change.

A directory definition can now contain `typed_channel` with explicit `registry_id` and `source_id`. Its official-directory job requests the existing typed listing worker only after checking the source URL and location/power scope, current directory authority, reader/channel identity, active v2 route, and the job lease. The listing and admission pipeline retains and replays the original archived record, approves through the existing `approve_directory_record` function, and schedules reader validation for the child. A mismatched, revoked, unready or inactive channel remains blocked; no route is activated and no legacy fallback silently replaces it. Directory definitions without this mapping continue using the existing legacy scanner.

The old model worker could also approve a directory-derived candidate based on model output and an observed link. A separate synthetic regression failed with `AssertionError: 'approved' != 'pending'` before this change. Directory-derived candidates are now omitted from newly scheduled model assessments, and already queued assessments cannot promote them. Assessments of non-directory sources retain their prior behavior. Existing previously approved records are not retroactively reclassified.

## Verification

Tests ran in `dentro-ingestion-v2:test` with an isolated PostgreSQL 16 database. PostgreSQL suites ran rather than skipping. Responses and publishers were synthetic fixtures, not live-source validation.

```
docker run --rm -v /tmp/dentro-c04-coverage:/work -w /work \
  -e PYTHONPATH=/work:/work/backend:/work/backend/tests \
  -e 'DENTRO_TEST_DATABASE_URL=postgresql://postgres:c04test@host.docker.internal:61942/c04test' \
  dentro-ingestion-v2:test python -m unittest test_ingestion_directory \
  test_ingestion_authority test_source_discovery test_institution_inventory \
  test_source_agent test_research_workflow

Ran 129 tests in 58.267s

OK
```

`test_official_directory_job_hands_off_to_verified_typed_reader_without_model` starts with an official-directory job, enumerates a fresh typed row, checks the archive hash, row key, parent revision and scope, approves the child without model access, and confirms the scheduler creates its reader-validation job; a repeated request keeps one institution. The same test runs on SQLite and PostgreSQL. Other new tests cover invented directory URLs, wrong target scope, a revoked parent, a stale lease, a mismatched activated alias, unready reader, paused route and malformed channel configuration. `test_model_cannot_approve_a_directory_candidate_without_typed_proof` and `test_directory_candidate_is_not_queued_for_model_assessment` cover the model boundary.

## Remaining C04 work

**C04 is partial.** The new handoff operates only when a directory already has a verified, activated typed listing reader and an explicit `typed_channel` mapping. No real directory has been configured or activated here. C03's legacy two-page detail reader does not yet produce the typed, replayable record expected by `approve_directory_record`: the existing authority replayer checks one typed listing archive, whereas C03's evidence spans a directory row and a separate detail page. Its legacy candidates therefore remain pending under the new model guard until a safe two-page replay/typed handoff is implemented or a suitable independently verified typed reader is configured. The next C04 step is to reproduce that exact C03-to-v2 scenario, retain and revalidate both archives and their identities under the existing authority mechanism, then add SQLite/PostgreSQL end-to-end, revocation and tamper tests; do not synthesize a record or approve from hostname resemblance.

SRC-03/04/05 coverage is limited to the listed fixture and existing tests. No real-source or nationwide completeness is claimed. Increasing model concurrency was rejected because it does not establish the missing authority relationship.
