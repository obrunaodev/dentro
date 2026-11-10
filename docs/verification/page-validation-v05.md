# V05 — Shared validation decisions in caches and planners

Date: 2026-11-10. Base `410ac65`; isolated branch `codex/page-validation-v05`. Started 14:44 -03 and completed within 45 minutes. Other drafts, frontend configuration, production data and GPU services were not changed. No deployment occurred.

## Implemented

Caches (`ingestion_page_cache`), page planning (`ingestion_page_plan`) and progressive document readers (`document_pipeline`) now resolve the same immutable candidate and decision under a persisted document policy requirement. Schema version 49 adds that requirement. Creating a new validation request sets its policy; duplicate/completed requests do not reset the policy or restart an exhausted job. A document with no requirement intentionally stays on its existing legacy path. Once a requirement exists, missing/rejected/wrong-policy decisions cannot fall back to legacy acceptance flags.

The resolver reads bounded batches and verifies candidate, policy, evaluation and decision identities. Accepted results carry exact candidate/decision/policy IDs and selection generation. Reader snapshots take a shared document lock; request/selection writers take the corresponding exclusive lock. Publication rechecks the policy and selected IDs before updating document state. No proof, OCR or quality algorithm is rerun merely to resolve a stored decision.

`ResolvedValidation` and `PendingValidation` are internal routing types; they are not authentication mechanisms. Trust comes from the protected database writer and verified identities. Imported JSON containing an `accepted` Boolean or `decision_id` cannot create either a stored selection or a resolver-produced check. Pending decisions wait rather than trigger additional layout/OCR/model work. The bounded planner can still process unseen pages. The reason `waiting_page_validation` is returned by the planner and used by the association continuation; this is backend behavior, with no new browser controls.

Two integration gaps found while adopting the readers were closed:

- The earlier validator only handled retained vision text. Native candidates now use fresh PDF parser evidence without OCR; retained layout/OCR candidates use independent CPU OCR. Vision keeps its independent OCR and narrowly evidenced URL proof. Validation makes no model requests. These are page-transcription decisions; interpreting tables, act ownership and publication facts remains separate.
- The CPU child now records the verified PDF digest, physical page count and byte size. The commit checks these bounds and persists physical metadata. Complete accepted documents can rebuild their progressive cache without opening the original PDF. Conflicting physical metadata fails closed. Native batch receipts are preserved separately from the decision-bearing pages returned to readers.

The native/layout/OCR/vision stages retain distinct immutable candidate identities. Old CPU-child input without an explicit stage remains the legacy vision request format. Database permissions include the new requirement and physical-metadata operations; provisioning must be rerun after applying this migration during the later rollout.

## Verification

Existing CPU image, isolated PostgreSQL 16, separate restricted runtime logins and read-only private official evidence were used. Existing Docling models were mounted read-only for layout compatibility checks; no packages/models were downloaded and no GPU was exposed.

Combined regression run:

```text
python -m unittest test_page_validation_readers test_page_validation_jobs test_page_validation_store test_page_validation_cpu test_page_validation_proposal test_positional_url_evidence test_document_pipeline test_ingestion_extraction test_layout_jobs -q
Ran 227 tests in 228.328s

OK
```

After the physical-bound fast path and final pending-decision guards, the final focused run was:

```text
python -m unittest test_page_validation_readers test_page_validation_jobs test_page_validation_store test_page_validation_cpu test_page_validation_proposal test_positional_url_evidence test_document_pipeline.ProgressiveDocumentTest.test_real_native_pdf_is_validated_without_loading_layout_or_vision test_document_pipeline.PostgresProgressiveDocumentTest.test_real_native_pdf_is_validated_without_loading_layout_or_vision -q
Ran 106 tests in 73.391s

OK
```

No tests were skipped in these runs. Checks cover the same decision through all three readers, original page 65 acceptance/citations without repeated extraction, cache regeneration without PDF access, wrong policies and corrupted candidate/decision hashes, conflicting physical bounds, policy changes before publication, pending-decision wait behavior, forged JSON receipt fields, legacy compatibility, and real native/layout/OCR worker execution. The original-PDF fixture has synthetic source attribution and unresolved peer-page fixtures; it proves reader consistency, not a complete official edition or source-to-catalog release.

An initial broader compatibility invocation reported one failure and four errors because the container lacked its `/models` mount. Repeating the affected `test_layout_text` and `CpuLayoutConsumerTest` cases with the existing model volume reported `Ran 8 tests in 56.783s` / `OK`. The combined run above used that mount and passed. Existing Docling deprecation warnings were not changed.

Python compilation, `git diff --check`, and preservation of the main worktree's dirty/untracked inventory were verified. The temporary PostgreSQL container/network are removed after verification.

## Remaining plan boundaries

V05 is complete in isolation. Facts, isolated-act references and continuation adopt decisions in V06; gazette indexing and workspace/chat readers follow in V07. Durable downstream outbox consumption and bounded invalidation/replay remain V08. Old documents are not bulk-promoted: bounded legacy migration/revalidation is V09. A page awaiting a required decision remains incomplete until the validator processes its candidate; a legacy Boolean is never promoted automatically. No complete catalog, browser or production rollout claim is made here.

Strongest alternative: independently recompute quality/OCR/URL rules in each reader. Rejected because it repeats expensive work and recreates the conflicting acceptance outcomes that blocked page 65.

Touched files: `backend/app/{document_pipeline,ingestion_extraction,ingestion_page_cache,ingestion_page_plan,page_validation_cpu,page_validation_inputs,page_validation_jobs,page_validation_proposal,page_validation_readers,page_validation_schema,page_validation_store,page_validation_worker}.py`; `backend/tests/test_page_validation_{jobs,proposal,readers}.py`; `deploy/sql/page-validation-roles.sql`; this receipt.
