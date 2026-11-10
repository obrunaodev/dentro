# V10-A1 — Public CPU extraction validation handoff

2026-11-10. Base `fe1b961`; isolated branch `codex/page-validation-v10-a1` in `/private/tmp/dentro-page-validation-v10-a1`. Work started at 19:02:02 -03 with a 19:47:02 deadline. No production deployment, bare-metal/GPU access, new dependency or protected-main-worktree edit occurred.

## Implemented behavior

Public v2 CPU extraction now retains an immutable candidate and queues its exact-policy validation request in the same database transaction as the extraction checkpoint. Native previews, subsequent native batches, layout and OCR use the same handoff. Extraction writers never insert an accepted validation decision or selection.

The connected paths are:

- Owned whole-document reconciliation, including cached CPU text adopted in batches of at most eight pages.
- Diário native indexing and supervised layout/OCR repairs.
- Linked-act native inspection, cached native/layout adoption, and supervised layout extraction.

The runtime fingerprints installed validator rules/tool options and extractor code outside checkpoint locks. Candidates include the extractor revision, stage, extraction-policy and toolchain configuration identities. Source record/revision, route fence, archived PDF identity, native candidate and selected generation are pinned in the existing request contract. A policy change during extraction refuses the stale checkpoint. Source/grant revocation and lease loss refuse the handoff as well.

`DENTRO_PAGE_VALIDATION_MODE` defaults to `current`. `legacy` is an explicit compatibility transition, not an acceptance shortcut for documents already requiring authoritative decisions. Existing contract and legacy release fixtures explicitly select that mode; new ingress tests use current mode and real validator workers. Private uploads and the older legacy-protocol progressive extraction lane retain their existing ownership/account behavior. Legacy progressive jobs do not become authorized v2 writers through this change.

## Waiting, retries and recovery

The existing `waiting_page_validation` reason is stored on the resource association and cancelled parent queue task while its validator job is pending. The bounded selected-source association-repair scan now revisits those waits. It uses the same semantic-page plan as extraction, rechecks current permission and wakes the parent only when useful work can resume. Missing current decisions do not cause repeated native extraction, and finished requests are coalesced rather than recreated.

Cached legacy PDFs are adopted without rerunning native extraction. Batches larger than eight pages advance after validation, including an exercised nine-page case. Old accepted flags cannot make a newly required policy complete. A pending semantic layout replacement waits for its own decision; a still-valid accepted native decision remains usable by a caller that does not require that layout upgrade.

Additive schema version **54** adds `page_validation_ingress_gaps`. It records document SHA, physical page, candidate ID and `native_evidence_missing` when a repair has no retained native baseline. Text is preserved; no accepted decision is created. The planner requests a bounded native stage, and arriving native evidence submits the retained repair candidate. Linked-layout jobs with missing native metadata/evidence return to their bounded native inspection stage. These are backend database states; this phase adds no browser interface.

Unavailable validator tools produce `waiting_validation_dependency` and a queue deferral without consuming an attempt or starting a document child. Fresh independent OCR that ran but did not corroborate the candidate is different: the validator commits the unresolved result, allowing the next CPU stage. Previously all unresolved results were treated as unavailable dependencies, which could retry a completed failed comparison indefinitely. No text is accepted by this distinction; failed candidate text remains unavailable to facts/chat.

Producer document-lock upgrades are nonblocking. A producer already holding source/workspace rows yields to an existing validator or document reader instead of waiting in an inverted lock order. Existing supervised-child exit and validator database-permission checks remain in effect.

## Opening-preview authorization dependency

A real captured institution-source fixture exposed a circular dependency: its supervised opening preview authorized the resource, but installing the new quality policy made that same preview unusable before extraction could checkpoint.

The qualified grant is now checked first, and its original SHA-bound, supervised native preview is retained as untrusted candidates. Installing the required policy, queuing those candidates and parking the parent commit atomically. After the real validator accepts those preview pages, the existing permission checks succeed and normal extraction resumes. The old acceptance Boolean is never promoted to a current selection.

This does not relax authority checks: a source whose current ownership/header proof genuinely fails remains unpublishable and requires the existing source requalification workflow. Automatic model fallback and the official source/act-boundary recipe remain the separate A2/B work; no ownership assertion or catalog row was invented here.

## Regression coverage

New current-mode tests exercise SQLite and PostgreSQL, using the actual supervised validator with a restricted PostgreSQL login:

- Extraction creates candidates/requests without setup SQL creating them, waits, then completes after real validation.
- Native rejection progresses through actual layout/OCR handoffs; failed independent comparisons do not wait forever.
- Cached nine-page adoption respects the eight-page batch bound and does not re-extract.
- Semantic-layout waits and continued use of independently accepted native evidence.
- Missing-native preservation/recovery and private account/upload reference preservation.
- Source revocation, lost leases, a concurrent policy change and a database-triggered crash after handoff creation.
- PostgreSQL document-reader contention yields promptly without consuming an attempt.
- Diário indexing cannot publish a raw acceptance flag before validation.
- Linked native/layout cache adoption cannot grant act ownership before fresh decisions.
- The captured opening-preview authorization chain queues validation and resumes after both real page decisions.

Network and extraction-child fixtures are used only at I/O boundaries. Original page-65 PDF/response fixtures and the existing read-only Docling model volume are supplied to the broad validation run. No inference model is invoked.

Initial checks exposed a missing local model-volume mount, an unsuitable damaged-layout test fixture (Poppler normalized its spaces), the completed-OCR dependency bug, and the circular opening-preview dependency. The runtime mount, fixture and two implementation bugs were corrected. Concurrent test batches initially shared PostgreSQL's database-wide admission lock despite using different schemas; later verification isolates batches by database. No production contention guard or test assertion was weakened to hide this harness issue.

## Design decision and boundaries

The strongest alternative was accepting the CPU writer's existing quality Boolean directly. Rejected because extraction output is a candidate, while only the separate validator may establish current-policy acceptance. The additional queue handoff preserves that trust boundary and provides durable restart/retry behavior.

A1 connects the public CPU producers; it does not complete V10. Vision/cached-model producer adoption (A2), verified official Diário listing/act/annex ownership (B), full original-edition vertical replay (C), browser verification and deployment remain separate gates. The prepared producer and validator images must expose matching policy/toolchain identities; verify this with the restricted-validator profile during the production-copy/activation phases.

## Files

- `backend/app/page_validation_ingress.py`
- `backend/app/page_validation_schema.py`
- `backend/app/page_validation_readers.py`
- `backend/app/page_validation_worker.py`
- `backend/app/ingestion_extraction.py`
- `backend/app/ingestion_page_plan.py`
- `backend/app/ingestion_work.py`
- `backend/app/ingestion_repair_cursor.py`
- `backend/app/ingestion_gazette.py`
- `backend/app/ingestion_gazette_repair.py`
- `backend/app/ingestion_linked_act_preview.py`
- `backend/app/ingestion_linked_act_layout.py`
- `backend/app/ingestion_linked_act_grant.py`
- `backend/app/document_pipeline.py`
- `backend/app/worker.py`
- `backend/tests/test_page_validation_ingress.py`
- `backend/tests/test_ingestion_contracts.py`
- `backend/tests/test_ingestion_integrated_release.py`
- This receipt.

## Final verification results

The final complete ingress/extraction/linked-act/validator/reader run used a dedicated PostgreSQL database, existing CPU image/models and the original page-65 fixtures:

```text
python -m unittest test_page_validation_ingress test_ingestion_extraction test_ingestion_linked_act_preview test_ingestion_linked_act_verification test_page_validation_jobs test_page_validation_readers -q
Ran 148 tests in 313.499s

OK (skipped=6)
```

The six skips are opt-in original linked-act/full-layout cases whose private final-act/layout fixtures or execution flags were not supplied. They are not skipped ingress tests or the original page-65 validator test. No original linked-act-to-finalized-catalog claim is made by this phase.

The compatibility run used a different PostgreSQL database, avoiding cross-batch contention on the deliberately database-wide admission lock:

```text
python -m unittest test_page_validation_delivery test_page_validation_migration test_ingestion_gazette_repair test_ingestion_replay_guard -q
Ran 158 tests in 187.860s

OK
```

The final semantic-page check, after preserving independently accepted native evidence while a layout upgrade is pending, also passed:

```text
Ran 2 tests in 7.364s

OK
```

Both broad clean runs include all final application changes. Earlier combined runs failed because of shared-database admission contention; the clean reruns did not require weakening the admission guard. Python syntax checks and `git diff --check` passed. The main worktree retained the same 18 protected dirty/untracked paths.

**Status: V10-A1 implemented and locally tested.** Final verification completed at 19:43:42 -03, before the 19:47:02 limit. The isolated change is committed separately. No deployment or full V10 completion is claimed. The disposable local PostgreSQL container is removed after verification.
