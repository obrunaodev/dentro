# PostgreSQL-only application stores — 2026-11-14

Status: implemented and targeted-tested; not deployed. This does not approve the ingestion release or close unrelated release gates.

## Scope and isolation

Worktree: `/Users/bruno/projects/dentro-v12-pdf-fallbacks`; baseline `dff44ef`.
The 45-minute window started at 01:51:46 UTC; deadline 02:36:46 UTC.
Only the task-owned local PostgreSQL/probe containers were used. No SSH, GPU, bare-metal, production or development services were changed. Existing spec drafts and historical verification reports were not edited. No dependency, historical migration or schema version changed.

## Implemented contract

- API, scheduler, workers, maintenance writers and controlled child processes require PostgreSQL. Missing/blank `DATABASE_URL`, SQLite URLs and filesystem paths fail before storage opens. Invalid connection configuration is reported without echoing credentials.
- `Repository` holds shared persistence behavior without opening a database. `PostgresRepository` is its runtime implementation. The former SQLite constructor/connection live in an explicit `LegacySQLiteRepository`, used only for old-file migration fixtures. AST comparison proved every moved constructor/connection and shared persistence method retains its baseline body.
- Controlled execution accepts only a PostgreSQL locator. Historical reference maintenance no longer manufactures a `development.sqlite3` locator. Read-only maintenance requires PostgreSQL or an explicitly supplied legacy file.
- Ordinary integration fixture stores now use real PostgreSQL schemas. File-looking fixture labels identify schemas; reopening a label reuses its schema and creates no SQLite file. Fixtures require `DENTRO_TEST_DATABASE_URL` and never infer it from runtime `DATABASE_URL`. API imports use a separately seeded test namespace inside that explicit test database.
- Existing rollback/fault tests now inject failures through real PostgreSQL triggers or schema availability. Worker subprocess tests receive their fixture PostgreSQL URL. SQL-boundary publisher access checks remain enforced.
- `compose.postgres.yaml` defines only PostgreSQL, with loopback binding, checksums, persistent project-scoped storage and a required password. Development and test instances use separate projects, ports and database names; see `docs/postgresql-development.md`.
- PostgreSQL SUM(bigint) counters are converted to exact JSON integers at the account coverage response boundary. The conversion caught and fixed an actual API serialization failure formerly hidden by SQLite fixtures.
- Browser fixture tooling now requires the isolated test database. The isolated V12 upgrade tool supplies its already-verified PGHOST explicitly instead of passing an empty repository connection string.

## Preserved files and boundaries

Frozen M01 manifests remain SQLite artifacts. Their writer, registry and assessment implementations were not edited. A regression test freezes a manifest and verifies its byte hash remains identical across PostgreSQL repository startup; existing live manifest files were never opened or rewritten by this task.

SQLite is still supported as an explicitly opened old database input, saved replay cache or manifest file. It is not selected as an application-store fallback. The explicit old-file migration/import tests intentionally continue reading SQLite input files while their target is PostgreSQL. Removing these file readers would violate preservation requirements.

No automatic import, full-history backfill or deletion occurs at application startup. Fixture schemas remain for diagnostics until the disposable test database is reset; no DROP/TRUNCATE cleanup was introduced.

## Verification

Evidence directory: `/Users/bruno/.local/state/dentro/postgres-adoption-20261114`.

| Check | Actual result | Evidence |
| --- | --- | --- |
| Final runtime, scheduler, references, proposal/layout, account coverage, full ingestion chain, cache/API and actual CPU OCR tests | `Ran 121 tests in 145.906s` / `OK (skipped=2)` | `final-recheck.log` |
| PostgreSQL migration, bounded historical reference backfill, validation storage, queue and worker CLI | `Ran 72 tests in 25.130s` / `OK` | `maintenance.log` |
| Local PostgreSQL Compose isolation tests | `Ran 2 tests in 0.495s` / `OK` | root test run |
| Existing full-service Compose contracts | `Ran 5 tests in 0.658s` / `OK` | root test run |
| Full backend test discovery | `DISCOVERY 4387 tests; 0 import failures` | `maintenance.log` |
| Earlier worker fault/recovery checks | Five relevant PostgreSQL fault, outage, checkpoint and startup tests passed | `api-workers.log` |
| Syntax and whitespace | All app/test/tool Python parsed; `git diff --check` passed | command output |

The final 200-test selection passed 198 cases and skipped two requiring private official page-65 evidence. Publisher and model network boundaries in synthetic ingestion tests are controlled; CPU extraction/OCR and PostgreSQL operations are real. This is not a new production-copy V12 rehearsal, private page-65 revalidation, deployment, or full 4,387-test execution.

The first matrix exposed a minimal layout fixture missing validation tables; that fixture now uses the real PostgreSQL schema. Its final replay passed. An exploratory API run exposed Decimal serialization; the actual coverage/API regression and final coverage suites passed after the fix.

## Broader-suite failures retained explicitly

The full suite is not claimed green. `matrix.log` ran 99 tests with two failures and one error. All three reproduced identically against untouched baseline `dff44ef` in `baseline-failures.log`:

1. `test_postgres.PostgresIntegrationTest.test_coverage_dedup_and_backfill_checkpoints_use_real_jsonb_projection`: expected one deduplicated observation, received zero.
2. `test_repository.RepositoryTest.test_duplicate_reviews_and_repeated_observations_keep_run_history`: expected no second observation, received one carrying unresolved publisher context.
3. `test_postgres.PostgresIntegrationTest.test_migration_preserves_ids_and_refuses_nonempty_target`: its historical input uses invalid ISO timestamp `2026`.

`api-workers.log` also records failures from unavailable IBGE HTTP access in the isolated container and older expectations about alias response fields, a collection refresh result and retired classification work. Their complete baseline parity was not established in this window; they remain broader-suite investigation items, not silently labelled passing. The PostgreSQL coverage serialization failure from that run was repaired and rechecked separately.

## Decision

Keeping SQLite for fast application integration fixtures was the strongest alternative. Rejected because it conceals PostgreSQL typing, locking and permission differences; the Decimal coverage failure demonstrates that difference. Preserve SQLite solely where it is the existing file format, and use PostgreSQL for all operational stores and ordinary integration fixtures.
