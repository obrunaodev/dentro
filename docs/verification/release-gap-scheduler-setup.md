# Scheduler setup repair after P07

Baseline `143bf37`, initially clean `codex/v12-pdf-fallbacks` worktree. Started 2026-11-14 01:26:40 UTC; deadline 02:11:40 UTC. Scope is the 17 scheduler setup errors reported during P07. No application implementation, deployment setting, earlier draft, running service or live database was changed. P08 was not started.

## Cause and repair

All 17 original cases reproduced `RegistryNotInitialized: Reference registry has not been imported` in 1.416 seconds. `SchedulerTest.setUp` created users and gazette definitions, then called `configured_targets` without importing its managed research dataset. Gazette query policy intentionally comes from the database; opening a new repository does not silently import bundled files.

The fixture now invokes the existing `platform_fixtures.seed_registry` helper before resolving targets. This uses the real bootstrap importer and an isolated minimal registry, including the versioned IT research policy. It does not load nationwide production data, add runtime fallback behavior, mock registry resolution or modify users' saved preferences. The fixture's seeded publisher is outside the user's selected geography, so the original four custom publishers remain the scheduler targets.

All 17 original scheduler cases passed immediately after this import. Three additional regression cases verify:

- After restart, changed database-owned gazette queries cause the corresponding sources to be rescanned while old checkpoints and user preferences remain intact. Runtime seed-file reads are forbidden at the file-I/O boundary during this check. Non-gazette source identities remain unchanged. Query order is compared without assuming ordering before canonical normalization.
- A separate fresh repository still raises the explicit missing-registry error until its own import is performed.
- Collection harvesting queues record projection, and queues publication only after the real projection handler has prepared it. The source worker does not synchronously write the snapshot.

The worker-concurrency case now explicitly enables the same queued-publication mode configured in `deploy/cpu-only.override.yaml`, `deploy/document-gpu.override.yaml` and `deploy/ingestion-v2.override.yaml`: `DENTRO_INCREMENTAL_CATALOG=1`. Publication remains real database-backed work, verified by the new integration case; no publication function is mocked. Other scheduler compatibility cases retain their previous mode.

Strongest alternative: automatically seed `LocalRepository` or fall back to bundled JSON when its registry is missing. That would change production/development startup behavior and conceal an actual missing bootstrap. Explicit test initialization preserves the existing application contract.

## Separately exposed legacy SQLite export issue — unresolved

After the setup error was removed, one concurrency run encountered `sqlite3.OperationalError: database is locked` inside synchronous snapshot export. This is separate from registry initialization and is not claimed fixed by the test change.

A retained isolated diagnostic reproduced the public `export_snapshot` failure in SQLite's default DELETE journal mode. The exporter held `replay_read_lock`'s read transaction; another connection updated catalog state and attempted to commit; the exporter then opened another connection through `public_records`. SQLite's pending writer blocked that new reader while waiting for the exporter's original read guard. The read timed out. The writer committed after the guard was released, and an ordinary later read succeeded. The diagnostic used real SQLite, bounded waits and instrumentation at the filesystem-lock I/O boundary; application code was unchanged.

Relevant implementation is `ingestion_replay_guard.replay_read_lock` → `snapshot.export_snapshot`/`_export_snapshot` → `repository.public_records`. A separate repair should reuse the guarded read connection through record/history hydration and verify pending-writer behavior, retaining replay/validation publication checks. Releasing the replay guard early, increasing timeouts or enabling WAL only to suppress the failing test would not establish that contract. This task does not redesign that legacy publication path. The deployment-mode concurrency regression avoids invoking synchronous publication while source writers are active, as the checked deployment configurations require.

Private diagnostic evidence: `/Users/bruno/.local/state/dentro/scheduler-setup-20261114/legacy-export-repro.log`; retained script: `/Users/bruno/.local/state/dentro/p01-20261113/legacy_snapshot_repro.py`. This remaining compatibility issue is not a passing release gate or a newly fixed application feature.

## Verification and preservation

The focused run passed all 20 scheduler cases in 8.171 seconds, including the 17 previously blocked cases and three new regressions. The final full selection repeats the six modules from P07's previously failing inherited run: contracts, downloads, phase-two recovery, scheduler, exact references and validation workers. Exact final outputs and hashes are in the companion JSON receipt. Private-fixture/integration skips are reported separately from passing cases.

```text
Ran 210 tests in 319.933s

OK (skipped=17)
```

This is 193 passing cases, zero failures/errors and 17 explicitly skipped private-input/integration checks. All 20 scheduler cases pass within that run. The final test file hash remained unchanged during the run; Python syntax and `git diff --check` pass. The task client exited 0 and its disposable PostgreSQL stopped cleanly. The prior P07 report's 17-error result remains preserved as historical evidence; this receipt closes those scheduler fixture errors without claiming the separate SQLite export defect is fixed.

Only the task-owned local CPU client and disposable PostgreSQL were used. No package/image was added; no GPU, SSH, external API or live service was used. Other local databases and prior receipts were left unchanged. This closes the scheduler fixture defect locally; it does not deploy P07, implement P08, fix the separately recorded SQLite synchronous exporter, or approve the full ingestion release.
