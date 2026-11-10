# V08 — Versioned invalidation and bounded replay

Date: 2026-11-10. Base `e18043a`; isolated branch `codex/page-validation-v08` in `/private/tmp/dentro-page-validation-v08`. Started 17:09:20 -03; completed 17:47:52 -03, before the 17:54:20 deadline. Implementation and verification are local and isolated. No deployment, bare-metal access, GPU service change or dependency installation occurred.

## Implemented workflow

1. The trusted validator commits the immutable decision, current selection, outbox event, initial delivery intent and job acknowledgement in one transaction. Selection changes also advance catalog/publication revisions so a concurrent publisher cannot acknowledge an older selection unnoticed. The restricted validator role receives only the additional insert/update permissions needed for those operations.
2. The existing dispatcher advances validation deliveries independently of the current account's selected sources. Each sweep admits at most eight events by default; each event scans at most 32 workspace, fact or index dependencies per turn. Database cursors retain progress across interruption. PostgreSQL advisory locks prevent two dispatchers from handling the same event simultaneously; the SQLite development path serializes its in-process consumers.
3. Affected workspace projections are requested once for each canonical workspace/document/selection stamp. Whole-document fact refreshes use a separate durable retry list, so one unavailable source does not hold up other events. Isolated-act facts are rebuilt through the existing gazette re-admission path. Alias targets are moved to their current canonical workspace in bounded maintenance turns.
4. Changed gazette evidence enters the existing retraction/replay machinery, including explicit accepted-to-rejected transitions. Old generations lose authority before replacements become available. Groups larger than 32 peers use the existing staged group fence and bounded release cursor. Replay pins the document policy and selected decision identities; another quality change during retraction, indexing or release prevents the old replay from becoming runnable.
5. Replay consumes stored selected pages. The 69-page regression changes one page, fences/reprojects the previous act, and reindexes from cache with native extraction disabled. Rejected pages remain unresolved; readable neighbouring pages are retained.
6. Publication fencing covers both unconsumed events and requested projections. A corrected SQL row alone does not reopen an old snapshot: affected API records remain hidden until the corresponding catalog revision is published. The publisher can export the corrected prepared records while ordinary readers remain fenced. Unrelated catalog entries remain available. Legacy/unfiltered exporters and manual approval cannot bypass pending validation changes.

A required-policy change is masked even before the first new-policy decision has committed. Publication can resume after a backend-only projection when the publication route becomes available; it does not remain stuck on an already-applied generation.

## Durable state and retry behavior

Additive schema version **52** adds:

- `page_validation_deliveries`: event phase (`workspaces`, `facts`, `indexes`, `complete`), cursor, retry time and last error.
- `page_validation_projection_targets`: requested projection generation and the catalog revision that must be published before ordinary readers may see it.
- `page_validation_index_targets`: completed index handoffs.
- `page_validation_workspace_versions`: semantic coalescing of repeated requests for the same current document selection.
- `page_validation_fact_targets`: whole-document fact refreshes, with their own retry time and error.

These are backend records; this phase adds no browser controls. The dispatcher resumes due work automatically. Lock contention backs off for five seconds at delivery level; source/evidence errors wait thirty seconds. Fact-target failures also wait thirty seconds. Heavy extraction jobs retain their existing bounded worker retry policy; a delivery retry does not reset those attempts or call a GPU model.

Legacy outbox rows are bootstrapped by an indexed, bounded cursor in `ingestion_repair_cursors` under `validation_outbox_bootstrap`; `~` marks completion. New validator commits create their delivery intent atomically, including events whose hash sorts before that cursor. V09 still owns migration of older queued verifier jobs and mixed-version producer compatibility; this phase does not deploy a rolling mixture of old and new producers.

## Stable evidence and lock order

Quality evidence identity now depends on immutable candidate, policy and canonical result, rather than the requesting source/path. Two separately authorized requests yielding the same quality result reuse one evidence record and decision. Source eligibility is still checked independently for each request and owning act/document. The dependency contract is explicitly bumped to **`deps-ocr-proof-v2`**; existing immutable records are preserved.

Shared validation reads no longer wait behind a validator while holding source/workspace evidence locks. They yield with `IngestionContention`; workers already defer that condition, and the existing HTTP handler returns 503 with `Retry-After: 1`. The PostgreSQL regression holds a source record lock while a validator owns the document lock and verifies that the reader yields, allowing both transactions to finish without inversion.

## Verification

Existing replay, large-group, validator and reader compatibility:

```text
python -m unittest test_page_validation_delivery test_ingestion_gazette_replay test_ingestion_gazette_large_group test_page_validation_jobs test_page_validation_readers test_page_validation_store -q
Ran 151 tests in 179.691s

OK
```

The broader worker, API, projection and catalog compatibility run, before the final publication-fence refinements:

```text
python -m unittest test_page_validation_delivery test_ingestion_validation_consumers test_ingestion_workspace_text test_ingestion_native_chat_policy test_ingestion_projection test_ingestion_fact_refresh test_page_validation_jobs test_catalog_projection test_catalog_projection_postgres -q
Ran 190 tests in 330.477s

OK (skipped=1)
```

The one expected skip is the SQLite instance of a row-lock-ordering test that requires PostgreSQL; its PostgreSQL counterpart ran. Original-PDF fixtures were supplied to both runs.

After the publication-revision fence, atomic delivery intents and legacy-export guard:

```text
python -m unittest test_page_validation_delivery test_page_validation_jobs test_catalog_projection test_catalog_projection_postgres -q
Ran 81 tests in 90.699s

OK
```

Final regressions, including the bootstrap and large-group release checks:

```text
python -m unittest test_page_validation_delivery -q
Ran 37 tests in 49.860s

OK
```

The last two runs had no skips. New cases cover both databases, rejection and acceptance, real fact refresh/reprojection/publication, 69 cached pages without native extraction, idempotent duplicate events, pending policy changes, paused/revoked/restored sources, unrelated-event progress, interrupted cursors, alias target recovery, additive migration applied twice, more than 32 staged peers, selection changes during large-group release, restricted-role decision reuse, legacy snapshot refusal and PostgreSQL lock order. Fixture events used for dependency scenarios are explicitly synthetic; authoritative commit/role behavior is separately exercised by the actual validator tests.

The initial dependency tests exposed a fixture using the wrong catalog enable flag; it was corrected to the existing `DENTRO_INCREMENTAL_CATALOG` setting. No production configuration was changed. All verification calls had explicit timeouts below ten minutes and ran sequentially against disposable PostgreSQL to avoid cross-suite admission-lock contention.

Python syntax parsing and `git diff --check` passed. The protected main worktree retained the same 18 dirty/untracked paths. Only the isolated V08 files listed below were changed. The disposable PostgreSQL container and verification network were removed after the tests.

## Boundaries and design choice

V08 implements the invalidation and replay path for committed validation changes. It does not claim that every legacy extraction producer, candidate or queued old-policy job has already been migrated; those remain V09. Old snapshots already cached outside these server-side read/export paths remain a V12/V14 rollout concern. Full original-edition ownership/segmentation, browser verification and production deployment remain their later gates. No nationwide coverage or full-ingestion completion claim is made.

The strongest simpler alternative was acknowledging an event as soon as replacement jobs were queued. Rejected because that permits stale catalog bytes to become visible before corrected projections and their replacement snapshot have actually been published.

## Files

- `backend/app/page_validation_delivery.py`
- `backend/app/page_validation_publication.py`
- `backend/app/page_validation_replay_state.py`
- `backend/app/page_validation_jobs.py`
- `backend/app/page_validation_policy.py`
- `backend/app/page_validation_readers.py`
- `backend/app/page_validation_schema.py`
- `backend/app/dispatcher.py`
- `backend/app/ingestion_gazette.py`
- `backend/app/ingestion_gazette_replay.py`
- `backend/app/ingestion_gazette_group.py`
- `backend/app/ingestion_gazette_repair.py`
- `backend/app/ingestion_projection.py`
- `backend/app/ingestion_replay_guard.py`
- `backend/app/snapshot.py`
- `backend/tests/test_page_validation_delivery.py`
- `deploy/sql/page-validation-roles.sql`
- This receipt.
