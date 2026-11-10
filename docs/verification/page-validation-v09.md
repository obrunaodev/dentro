# V09 — Preserve and migrate legacy validation

Date: 2026-11-10. Isolated branch `codex/page-validation-v09`, based on V08 commit `76f2303`, in `/private/tmp/dentro-page-validation-v09`. Worktree created at 18:39:22 -03. Completed within the 45-minute limit. Implementation and verification are local; no deployment, bare-metal access, GPU changes, dependency installation or edits to protected main-worktree drafts occurred.

## Implemented

Additive schema version 53 retains original public cache payloads and validation JSON in `page_validation_legacy_pages`, including malformed JSON, with an explicit `legacy-unverified-v1` policy and a reason. Old accepted flags never create current-policy decisions or selections. Existing caches remain available through explicitly labelled legacy compatibility; selected current-policy pages continue using the existing authoritative resolver.

The page migration has a durable ordered cursor and a default batch size of 32, capped at 128. Dry runs do not advance it or register a legacy policy. Applying twice and resuming after a partial batch does not duplicate history. Original cache rows remain unchanged. This is a stable-pass migration: legacy writers must be drained for the controlled upgrade. If an operator deliberately starts another pass after cache bytes change, a distinct historical snapshot is retained; the original snapshot is not overwritten.

Queued/dead validation requests targeting another policy are replaced using the caller's current runtime policy. Old cached vision verification and URL-proof jobs can also import their retained native/model text as immutable candidates and queue current CPU validation. Their original payload and old validation remain preserved. Embedded independence claims are removed from imported candidates; migration itself commits no accepted decision and calls no inference model. A current target already installed by another request is preserved.

Replacement request creation, original-job cancellation, migration mapping and inherited retry accounting commit in one transaction per job. Exhausted jobs remain exhausted across successive policy upgrades. An existing separately requested replacement keeps its own budget. Running leases are not moved; drain them before the controlled upgrade and rerun a bounded batch afterward. Explicit model retries are excluded from migration, preserving the operator's request.

Unavailable/revoked/changed sources or malformed inputs produce a `migration_blocked` report without cancelling that job or rolling back successful peers. PostgreSQL lock waits are capped at two seconds per job; locked queue rows are skipped. The returned `next_cursor`, accepted through `--after-job`, allows a later bounded batch to advance past a blocked entry. A new pass without that cursor retries unresolved entries after their underlying evidence or source state is corrected. There is no automatic infinite migration loop.

The restricted application role cannot update/delete legacy snapshots or job-migration mappings. Migration uses the existing application/owner boundary; authoritative decision writes remain the validator's responsibility.

## Operator interface

Backend-only command; no browser controls were added:

```sh
python -m app.page_validation_migrate pages --limit 32
python -m app.page_validation_migrate pages --limit 32 --apply
python -m app.page_validation_migrate jobs --limit 32
python -m app.page_validation_migrate jobs --limit 32 --apply
```

`DATA_DIR` selects local development storage; `DATABASE_URL` selects PostgreSQL. Run these commands in the prepared backend runtime and against an explicitly chosen isolated database until the production-copy and activation gates are complete. The jobs command derives policy identity from the installed validator and toolchain; it does not accept a guessed version number. `--after-job` accepts the previous jobs report's cursor.

Dry run means no migration records, queue changes or cursor advancement. Repository initialization still ensures the additive database schema, so this is not a substitute for a PostgreSQL read-only account.

## Verification

Existing migration, validator, reader, store and delivery suite with PostgreSQL and the SHA-matched original page-65 PDF/retained response:

```text
python -m unittest test_page_validation_migration test_page_validation_jobs test_page_validation_store test_page_validation_readers test_page_validation_delivery -q
Ran 141 tests in 151.302s

OK
```

After the final changes preserving an already-current target, adding CLI/cursor checks and testing bounded document-lock contention:

```text
python -m unittest test_page_validation_migration -q
Ran 33 tests in 20.552s

OK
```

Neither final run skipped tests. The broader run predates the final migration-only refinements; the final 33-test run covers those refinements on SQLite and PostgreSQL. Earlier PostgreSQL attempts exposed test-fixture errors (inherited validator-permission tests using an owner login, dictionary-row comparison, a running fixture mistakenly treated as queued, and an unparameterized LIKE pattern); those fixtures were corrected and the final runs passed. No production permission check was relaxed.

The tests cover dry-run/application, repeated application, partial restart, malformed cache retention, changed-byte history, account/private-upload reference preservation, queued and running jobs, exhausted retries through multiple policy changes, independent replacement budgets, paused sources, cursor progression, legacy cached verifier migration, preservation of current targets, explicit model retries, CLI defaults, audit-table permissions and PostgreSQL lock timeout.

The original PDF hash matched the retained response input's recorded digest. All original text stayed in private local fixtures; no PDF content was added to Git. Seven changed Python files parsed successfully, `git diff --check` passed, and CLI `--help` ran successfully. The protected main worktree retained the same 18 dirty/untracked paths.

## Design decision and remaining gates

The strongest alternative was immediately treating every old accepted cache entry as a current-policy decision. Rejected because an old Boolean, self-hash or embedded model assertion does not establish independent verification. Explicit legacy compatibility plus bounded queued revalidation preserves history without inventing proof or starting an unbounded extraction campaign.

V09 is implemented and locally tested. Its production migration has not been run. V10's complete original-edition vertical replay, V11's browser/API verification, V12's production-copy upgrade/rollback, V13's independent review and V14's controlled activation remain separate gates. This receipt does not claim deployment or complete nationwide ingestion.

## Files

- `backend/app/ingestion_page_cache.py`
- `backend/app/page_validation_jobs.py`
- `backend/app/page_validation_schema.py`
- `backend/app/page_validation_migrate.py`
- `backend/app/page_validation_migration.py`
- `backend/tests/test_page_validation_jobs.py`
- `backend/tests/test_page_validation_migration.py`
- `deploy/sql/page-validation-roles.sql`
- This receipt.
