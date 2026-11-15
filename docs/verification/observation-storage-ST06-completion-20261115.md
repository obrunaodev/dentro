# ST06 completion — 2026-11-15

**ST06 acceptance is closed. ST07 was not started. Nothing was deployed.**
This supersedes the pending status in `observation-storage-ST06.md`; that historical
receipt and other drafts remain unchanged. Started 11:27:16 UTC; work stayed within
the 45-minute limit ending 12:12:16 UTC.

## Resolved gates

- Both publication commit suites ran on Linux with real native PDF extraction and
  PostgreSQL 16.14: the existing 24-case suite and its 24 normalized-storage variants.
  No skips, mocked validation decisions, reduced permissions or GPU processing were
  used. The same run passed both previously failing recovered-PDF variants and all
  publication-logic cases: **62 tests, 310.941 seconds, OK**.
- The provenance fixture used `official.example`, which production URL validation
  correctly rejects. Its synthetic origin now uses `publisher.example.org`.
  Production URL validation is unchanged. A new PostgreSQL regression verifies that
  rejected origins roll back without changing retained runs, observations or inventory.
- Broader continuation validation exposed a misconfigured worker test: it called
  the dispatcher without enabling progressive publication, so the legacy path
  correctly cancelled an unprocessed document instead of entering the expected
  deferred-history path. The fixture now explicitly enables the intended workflow.
  A closing run of that worker test, source-inventory regressions and publication
  logic passed: **22 tests, 41.915 seconds, OK**. The preceding eight PostgreSQL
  continuation cases—including the long bounded traversal, retries, crash replay,
  lease expiry and newer references—had passed in the wider run.
- All storage schema regressions passed against the isolated Linux PostgreSQL 16.14
  server: **19 tests, 157.015 seconds, OK**. The existing `psql` client in the database
  container executed SQL directly; Python connections used a task-only loopback SSH
  forward. No client package was installed and the original 30-second per-command
  timeout remained unchanged. Full-schema setup initially timed out in the heavily
  populated shared test database; the unchanged suite passed in a fresh dedicated
  test database. This was test-environment isolation, not an application timeout fix.

## Isolation and evidence

Existing images were reused. A new internal Docker network and a new PostgreSQL
container were created on iaia, with no published ports or production credentials.
The runner was limited to 1.5 CPU cores/3 GiB; PostgreSQL to 0.5 core/768 MiB.
The runner had no GPU devices, an empty CUDA device setting, disabled agent/vision
access and a read-only source mount. Only synthetic test schemas were written.
No packages, application validation rules, production data or runtime configuration
were changed. All test database files and logs were preserved; the isolated database
and local SSH forward were stopped at close.

The alternative of pruning or reconfiguring the full Mac Docker installation was
rejected because it could disturb other projects and retained verification data.

Remote evidence:
`/home/iaia/dentro-st06-validation-20261115T112900Z`.

Local evidence copy:
`/var/folders/_1/t1q78y2507ldzp_j7qdrry8h0000gn/T/dentro-st06-close-xg08l238`.

- `linux-a.log`: complete 62-test Linux gate run.
- `final.log`: complete 22-test closing run after the progressive-mode fixture fix.
- `pg16-schema-fresh-database.log` (local): complete 19-test schema result.
- `linux-e.log`: wider run; 17 cases passed before the dispatcher fixture failure,
  subsequently corrected and rechecked in `final.log`.
- `linux-d.log`: wider bounded run stopped at nine minutes; completed passing cases
  are retained, but this is not counted as a successful complete suite. Only unfinished
  groups were resumed. No full-repository-suite claim is made.
- Earlier diagnosis logs retain the temporary archive-reserve setting, omitted golden
  fixture, absent runner `psql` and shared-database timeout failures. Each test setup
  problem was addressed before retrying; no production limits were relaxed.
- `source-verification.json`: 24 relevant source/fixture files matched the Mac copy.
- `services-before.json`, `services-after.json`, `service-verification.json`: inventory
  comparison for existing containers; test containers are identified separately.
  Application/GPU containers were unchanged. The existing database-backup container's
  restart count increased from 71 to 73; it was running before and after. This task
  issued no commands to that container. Its already recurring restart problem was
  recorded rather than investigated or changed outside ST06.

The original schema/codec policies and all 51 ST06 application-boundary source hashes
remain unchanged from commit `5ecc8a3`. This continuation changes test fixtures and adds
the provenance rollback regression only. Normalized production writers remain disabled
pending the later rollout phases; ST06 completion is not deployment approval.
