# P01 checkpoint — incomplete

13 November 2026. Base `ec6d0e9`, clean worktree. P00 rechecked against its acceptance criteria: the matrix now contains evidence identities/environments, static route categories, conditional paused-job rules, schema allocation caveat and one primary owner per gap. Unknown live cohort/queue state remains explicitly unresolved rather than falsely certified. No additional P00 application work is required.

P01 source trace confirms these boundaries:
- `document_facts.publish_document_facts` reads requested revision, calls `reassess_archive`, then marks that revision complete.
- `extraction_jobs.reassess_archive` refreshes approved text before `record_source_run`.
- `repository.record_source_run` refreshes/assesses outside `_persist_source_run`, then invokes `_materialize_source_run` separately.
- Existing `test_legacy_validation_readers.test_facts_reject_a_selection_changed_after_read` verifies the request handoff, not a complete read-to-publication interleaving.

No stale catalog disclosure or commit race was reproduced. P01 remains incomplete: approved baseline, rejection/rotation/revocation barrier cases, neighboring evidence, lease loss and consultation assertions still need actual isolated PostgreSQL execution. No P02 fix is justified yet.

Local host Python lacks `psycopg` (`ModuleNotFoundError`). Prepared CPU Docker images exist. Existing local PostgreSQL containers `dentro-r05-postgres`, `dentro-r03-postgres`, `dentro-b5-postgres` were observed running and left alone. Use a new uniquely named test database; do not repurpose them. Docker `system df` stalled despite `docker ps` responding; this does not prove Docker or the project is broken. No package was installed and no database/service was changed. A CPU-only disposable dependency probe was requested; its result was not captured as a verification pass. No tests are claimed.

Continuation: inspect `backend/tests/test_document_validation_status.py` admitted fixture and `backend/tests/test_legacy_validation_readers.py`, then create a diagnostic outside normal test discovery using real repository calls and two isolated PostgreSQL connections. Gate at the repository I/O transaction boundary; do not mock assessment/resolver pure code. Record all observable facts/catalog/consultation results before proposing P02. Preserve the existing no-extraction requirement and all current policy/lease fences.

Strongest alternative: add commit locks immediately from static inspection. Rejected because P01 requires a reproduced failure or proof that existing invalidation already prevents current exposure.
