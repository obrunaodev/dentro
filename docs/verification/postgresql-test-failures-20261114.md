# PostgreSQL test failure repair — 2026-11-14

Status: all 15 previously reported failing cases resolved; targeted regressions pass. Not deployed. P08 was not started, and this receipt does not approve the broader release.

## Isolation and budget

Baseline `6dd69b7`, initially clean worktree `/Users/bruno/projects/dentro-v12-pdf-fallbacks`. Started 02:52:48 UTC; 45-minute deadline 03:37:48 UTC. Only the existing task-owned local PostgreSQL/probe containers were used. No production/development service, SSH connection, GPU workload, package, historical migration, schema version or previous draft/report was changed. The test client exited and its temporary database was stopped afterward.

## Causes and repairs

| Failure | Finding | Repair and regression |
| --- | --- | --- |
| Two repeated-observation assertions | Progressive refresh inserts `documents=[]`; the deduplicator treated the key's presence as fresh evidence. Its own stored fingerprint also counted as enrichment. | Ignore empty document placeholders and stored fingerprints when deciding whether evidence is fresh. Keep nonempty documents, rejected-page updates, explicit cursor clearing, progress/error fields, changed metadata and independent source origins. Four new PostgreSQL cases cover these combinations in both extraction modes. |
| Old-database import case | The fixture submitted `checked_at='2026'` to a writer requiring an ISO date/time. | Supply a valid historical timestamp and verify that exact value survives import. Do not invent a date in the application parser. |
| Nine API errors | Review fixtures relied on live IBGE HTTP access in a network-isolated client. | Populate the real IBGE directory cache per test and fail any attempted external IBGE request. Run the real preference validator and PostgreSQL-backed API. |
| Refresh expectation | A legacy test inherited progressive mode, which correctly fetches inventory with a document limit of zero. Its collector incorrectly asserted three and never returned a stored result. | Declare the legacy fixture mode explicitly. A new progressive case verifies inventory-only mode, zero downloads, force refresh, lookback and retained retry requests. |
| Alias response shape | The endpoint now includes the evidence revision alongside document items. | Verify empty items, equality with the canonical response and a valid revision instead of expecting an obsolete body shape. |
| Classification under a snapshot file lock | Progressive classification correctly rejects a job without a persisted fact request. | Seed that request through the actual handoff function and test both publication modes while holding the file lock. Separately prove a job without a request remains cancelled. |

The application change is limited to the observation enrichment predicate. It contains no institution, place, organizer or concurso special cases. Validation thresholds, acceptance decisions, retry budgets and publication ownership algorithms are unchanged.

## Additional issue found by broader verification

The first combined regression batch exceeded the disposable database's 768 MiB storage cap. Its later DiskFull errors were test-resource failures; the same publication cases passed after resetting only this disposable database and running bounded batches. No live database was cleaned or reconfigured.

That batch also exposed an incorrect frozen-source fixture assumption: separate reads from a mutable PostgreSQL database do not necessarily have the same snapshot token. The precise background writer was not established. A small `FrozenPostgreSQLFixture` now holds a real repeatable-read, read-only transaction across manifest capture and source verification. Manifest, retirement and continuity fixtures use it after populating their source. A dedicated regression changes the live queue between capture batches and proves the frozen manifest still contains exactly its original rows; another proves writes through the frozen reader are rejected.

Production manifest code and the existing SQLite artifact format remain untouched. The negative test that deliberately changes a live source still uses that live source and still verifies rejection. No snapshot check was disabled or mocked. This corrects the fixture's input contract; it does not authorize manifest generation from an unfrozen production source.

## Final evidence

Evidence directory: `/Users/bruno/.local/state/dentro/postgres-failures-20261114`.

| Final check | Verbatim result | Log |
| --- | --- | --- |
| Full formerly failing modules and new dedup/API cases | `Ran 91 tests in 48.269s` / `OK` | `final-focused.log` |
| Retirement and frozen-source checks | `Ran 45 tests in 26.221s` / `OK` | `frozen-manifest.log` |
| Publication commit races and Unicode handling | `Ran 36 tests in 71.974s` / `OK` | `publication.log` |
| References, readers and latest runtime fixture | `Ran 59 tests in 19.554s` / `OK (skipped=1)` | `readers-runtime.log` |
| Manifest guard, P07 continuity and complete synthetic ingestion workflow | `Ran 59 tests in 95.583s` / `OK` | `workflow.log` |
| Backend discovery | `DISCOVERY 4395 tests; 0 import failures` | `workflow.log` |

Across these overlapping batches there are **280 distinct named cases: 279 passed and one skipped**. The skipped case is `OfficialReaderTest.test_real_url_decision_survives_all_readers`; its private original PDF was not supplied to this run. The new frozen read-only and live-write isolation cases passed in `readers-runtime.log`. All changed application/test hashes match the executed files; Python syntax checks and `git diff --check` pass.

The failed exploratory combined batch is retained in `publication-continuity.log`, not erased. It is superseded by bounded module runs after fixing the source snapshot fixture. The entire 4,395-case suite was discovered but not executed. Official-site coverage, private original-PDF revalidation and production-copy deployment gates are not claimed by these synthetic tests.

## Decision and P08 boundary

The strongest alternative was to stop the extractor from adding empty lists. Rejected because real collectors can also supply empty lists; the deduplication boundary must distinguish a placeholder from actual evidence regardless of its producer. Preserving explicit progress transitions prevents that narrower fix from discarding completion signals.

For manifests, disabling snapshot checks or suppressing background database maintenance would hide the incorrect fixture premise. A real held snapshot proves the intended frozen-input contract while the live-source rejection test stays active.

The reported test-failure blocker before P08 is closed. P08's proof-gated retirement implementation remains separate and unimplemented by this task. No real queue retirement, route cutover or service deployment occurred.

Commits `8932a00` and `62a14a9` contain the deduplication repair and review/publication fixture corrections; the following focused commit contains frozen-source fixtures and this receipt.
