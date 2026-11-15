# ST06 — Worker evidence and commit fences

Status: **implementation delivered; full ST06 acceptance is not closed**.
Not deployed. Normalized production writes remain disabled. This is backend work;
no browser interface, source configuration, running service or live data was changed.

Started 2026-11-15 01:32:52 UTC; deadline 02:17:52 UTC (45 minutes).
Baseline: `bc2e64f`, clean `codex/v12-pdf-fallbacks` checkout at
`/Users/bruno/projects/dentro-v12-pdf-fallbacks`. The separate, dirty main checkout
and its drafts were not edited. No packages or schema versions were added.

## Implemented

- `observation_inputs.py` resolves the actual event/run/source identity, calls the
  canonical PostgreSQL storage loader, and returns the original bytes plus an
  internal read token. There is no SQLite runtime fallback. Tokens never enter
  observation JSON, queue payloads, API responses or persisted receipts.
- Publication reassessment, archive scanning/reassessment, document-link discovery,
  attachment/recovery and workspace backfill load verified content rather than
  interpreting normalized null placeholders as text.
- A reclassification carries its original token through assessment into the source
  transaction. Supporting publication tokens are carried separately. Both are
  rechecked before persistence, at the materialization transaction boundary, and
  before catalog publication. The newly materialized observation has its own token.
  Catalog writes retain their existing canonical page, permission, route, revision
  and job-lease checks. Input loading/parsing happens before the main catalog lock.
- Supporting notice comparisons use verified bodies. Existing publication-history
  merges now keep database IDs/run IDs/clocks authoritative, preventing source JSON
  from redirecting a linked-publication worker to another event.
- Reassessment SQL treats an indexed text slot as a reason to schedule a verified
  read, never as evidence of acceptance. The original extracted-document and
  assessment-version filters remain.
- Reference backfill uses reconstructed byte sizes and exact original hashes, and
  rechecks the read token inside the checkpoint/reference transaction. It preserves
  the 100-row, 32-MiB and 100-reference limits, fixed ceiling, keyset cursor,
  independent sources/URLs and latest-version ledger.
- Explicit pre-storage-schema maintenance keeps its existing separate path. Its
  PostgreSQL comparison now uses the exact `xmin` row version, not two copies of a
  large JSON parameter. Any update invalidates the prepared row, including an
  oversized unresolved row. Runtime storage never infers a legacy fallback from a
  missing control row. The test's bulk fixture setup gets a 15-second local timeout;
  the maintenance connection's existing 1.5-second query budget is unchanged.

The companion `observation-storage-ST06-boundaries.json` records all 51 ST00-owned
ST06 boundaries and current file hashes. Unchanged retirement/continuity/manifest
joins use event/resource/source metadata, not page bodies. Parent retry/inventory
reads discard page/act text before a fresh fetch and do not authorize publication.
No document, observation, opportunity, saved-user or provenance ID was remapped.

## Verified results

All tests used fresh schemas on a new, socket-only PostgreSQL **14.13** cluster.
No existing database or container was reused. PostgreSQL 16 is not claimed tested.

1. Frozen codec/storage/schema/read regressions:

   ```text
   Ran 114 tests in 54.568s
   OK
   ```

2. Final targeted suite, including reference backfill, reference guards, publication
   jobs, mixed-format links, reassessment, extraction scheduling and new commit tests:

   ```text
   Ran 172 tests in 189.535s
   OK (skipped=24)
   ```

   That is 148 executed passing cases plus 24 explicitly skipped Linux-only cases;
   combined with group 1, **262 cases passed**. Three inherited failing cases were
   explicitly excluded from group 2 and remain listed below; this is not a claim
   that the complete repository suite passed.

3. Real PostgreSQL boundary tests demonstrate:
   compaction invalidates stale work and a fresh retry succeeds; a second transaction
   cannot materialize stale original input; selection removal/rejection and publisher
   revocation still withhold output; equal snapshots cannot donate permission;
   an expired lease cannot publish or reset attempts; a failed catalog commit leaves
   no partial publication; retry after commit coalesces; and a newer classification
   request remains queued without spending a failure attempt.
4. Normalized publication replay recovered the opening edital, its role annex and
   linked publications. Normalized HTML-link tests preserved authorized shared
   download/attachment behavior, blocked global navigation and stopped closed-root
   expansion. Synthetic source JSON could not overwrite database event identities.
5. `compileall` and `git diff --check` passed.

## Acceptance still open

| Gate | Observed evidence | Required engineering verification |
| --- | --- | --- |
| Full existing and normalized P02 publication suites | Original fixture fails on unchanged HEAD: `Controlled CPU supervisor failed; retain its slot until exit evidence is recovered`. The supervisor explicitly requires Linux. All 24 new normalized variants are marked skipped on macOS. | Run both complete suites in an isolated Linux CPU runtime against PostgreSQL, retaining the original extraction, permission and lease checks. No GPU is required for the native fixtures. |
| Existing four-stage recovered-PDF test, base and PostgreSQL variants | `CPU extraction did not finish within four bounded stages`, also reproduced on untouched HEAD. Local optional layout/OCR runtime tools are unavailable; exact runtime qualification is still needed. | Use the qualified CPU extraction image and inspect retained page-stage failures if the same assertion remains. Do not relax validation or silently accept unresolved pages. |
| Existing missing-publisher-context fixture | `ValueError: Invalid resource provenance URL`, reproduced independently on untouched HEAD in `source_inventory.resource_manifest`. | Resolve the existing fixture/provenance contract in a separately scoped change; this task did not weaken URL validation. |

An isolated Linux container probe using the existing image failed before startup:

```text
error creating overlay mount ... no space left on device
```

No Docker images, volumes or existing containers were pruned, restarted or removed.
No repeated container attempts were made. These gates prevent declaring ST06 fully
qualified or proceeding with production normalized writes; passing the focused
PostgreSQL tests does not waive them. ST07's remaining catalog/chat/API/tool adoption
and ST08's normalized generic writer are still separate work.

## Preserved evidence and reproduction

Task directory, database and logs are retained at:

`/var/folders/_1/t1q78y2507ldzp_j7qdrry8h0000gn/T/dentro-st06-khb3hyqq`

- `storage-regressions.log`: 114-test result.
- `final-regressions.log` and `final_regressions.py`: exact final selection,
  explicit baseline exclusions, skip count and result.
- `post-review-workers.log`, `targeted-final.log`, `commit-fences-final.log`,
  `normalized-link-tests.log`: detailed worker/commit and broader test evidence.
- `baseline/`: untouched HEAD source archive used independently.
- `baseline-environment-check.log` and `baseline-provenance-check.log`: reproduced
  inherited failures. Initial interrupted exploratory runs remain in separate logs;
  they are not counted as passing runs.
- `data/`, `socket/`, `server.log`: private PostgreSQL test cluster; stopped at close,
  retained without deleting any database or fixture rows.

The existing approved temporary environment was reused without installing packages:
`/var/folders/_1/t1q78y2507ldzp_j7qdrry8h0000gn/T/dentro-st05-0hk3enkp/venv/bin/python`.
Use `PYTHONPATH=backend:backend/tests` and an explicitly isolated
`DENTRO_TEST_DATABASE_URL`; never inherit a live `DATABASE_URL`.

## Design check

The strongest alternative considered was a database view that transparently expands
every payload. It was rejected because metadata queries would unexpectedly hydrate
PDF bodies and obscure the exact read-to-commit identity. Explicit canonical loading
and token checks preserve the existing ownership and validation boundaries. Existing
long SQL/transaction functions were kept intact where splitting would hide their
single bounded query or commit boundary; no unrelated cleanup was performed.
