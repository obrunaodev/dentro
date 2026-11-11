# R03 — automatic ownership recovery verified locally

## Scope and result

Base0d0f1bd; isolated branch codex/page-validation-r03 in /private/tmp/dentro-page-validation-r03. R03 local acceptance is complete. Start21:01:53 UTC; completed within45 minutes. Prior drafts, production data, bare-metal services and GPU configuration were not modified. No packages added or GPU/model inference started.

## Confirmed gap and fix

page_validation_delivery.affected_workspace_query previously matched an isolated association only through owned-page references or an obsolete-policy reference. Closing evidence can be on a different page; multiline closing proof can depend on several pages. R02 correctly denied stale text, but the event scan could miss a dependent workspace before its projection/rebuild was requested.

The shared query now includes the exact closing locator and supporting_pages. Both noncorrelated event delivery and correlated publication masking use the same predicate, on SQLite and PostgreSQL. New-policy pending masking includes units with closing dependencies. Existing whole-document and opening-preview ownership paths remain present. Event-page binding occurs once so existing parameter order is preserved. No source, institution, location or notice exceptions exist.

No parallel recovery engine was added. The existing bounded outbox, replay fences, cursor checkpoints, cached indexing, normal admission, resource reconciliation and fact workers perform rebuilding.

## Acceptance evidence

- Separate closing page: rejecting page2 hides the page1 owner's workspace before delivery, durably requests one projection target, and keeps stale facts and chatbot text unavailable.
- Multiline closing support: an event on a supporting page, outside the preceding act's range and different from its primary closing locator, affects that preceding workspace too. Both database variants pass.
- Corrected boundary: start with a two-page admitted/reconciled unit and stored facts; commit a changed accepted extraction via a test event, then run the real dispatch/replay/admission/reconciliation/fact path. Result is one owned page, one association, the original workspace and one current-generation fact page.
- Restart: replace the repository/queue instances after the first bounded event scan. Durable cursors resume processing without discarding state.
- Storage interruption: raise at the database boundary after inserting a projection target. Target and projection-generation writes roll back together; cursor remains at its prior checkpoint. Retrying inserts one target, and repeating delivery does not amplify it.
- Idempotency: repeat delivery/replay after recovery; association generation, workspace count and replay-event count remain stable.
- Cache reuse: corrected-boundary replay rejects any attempted native extraction. Existing69-page replay likewise stays in retained caches.
- Existing tests cover revoked/restored source authority, paused-source isolation, changed selections before release, peer group staging, independent-document preservation, catalog masking and publication fences.

Tests inject decisions/events only as storage fixtures; they do not insert expected catalog rows or ownership. The actual source/reader, index, admission and association paths generate those results. Long lifecycle tests intentionally retain a single fixture across interruption/recovery to prove their assertions refer to the same persisted unit.

## Verification

Final serial command in the existing CPU image, with PostgreSQL and the original page65 PDF/retained response supplied:

    python -m unittest test_page_validation_delivery test_ingestion_validated_pages test_ingestion_validation_consumers test_ingestion_gazette_replay test_ingestion_replay_guard

```text
Ran 153 tests in 198.966s
OK
```

No skips or expected failures. git diff --check passed.

Earlier broad run:153 tests,19 infrastructure errors after the old test PostgreSQL container exhausted its64MiB /dev/shm and entered recovery. It was not treated as a code success. A fresh isolated postgres:16 container, dentro-r03-postgres, with512MiB shared memory and no published host port ran the complete final suite successfully. Existing dentro-b5-postgres and its evidence were preserved. Early test-fixture failure paired an old candidate with a reused replacement decision; SQLite rejected that foreign key. The event helper now preserves the current candidate ID with reused decisions, and both database regressions pass.

## Limits and remaining release work

This verifies automatic recovery through backend/queue APIs locally. It is not deployment, a browser test or a production-data migration. No new full original69-page extraction run was needed because extraction and boundary parsing did not change; R02's original workflow result remains separate. The suite includes cached69-page replay and private original page65 worker/fact checks. Five original numeric-evidence rejections remain unrelated to this fix. R04 acceptance-matrix closure and later release gates remain separate.

## Decision review

Alternative: invalidate every workspace referencing the PDF or launch a fresh crawl. Rejected because unrelated page events would block unaffected units and repeat unchanged extraction. Explicit owned/closing/supporting dependencies permit bounded recovery through existing jobs.

## Files changed

- backend/app/page_validation_delivery.py
- backend/tests/test_page_validation_delivery.py
- backend/tests/test_ingestion_validated_pages.py
- docs/verification/page-validation-r03-complete.md
