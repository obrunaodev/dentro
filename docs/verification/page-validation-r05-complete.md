# R05 — integrated backend verification closed locally

## Scope and release identity

R05 is complete for the local backend gate defined in the ownership repair plan. Start2026-11-11 21:46:07 UTC; completed within45 minutes. Isolated worktree /private/tmp/dentro-page-validation-r05, base5a22df5. No production application code changed in this phase. Previous drafts, browser, production data, bare-metal services and GPU configuration were not modified. No dependency additions, live inference or deployment occurred.

page-validation-r05-code-manifest.json pins the production base, verification-file hashes, CPU image, official recipe, original-capture manifest, original ownership oracle, PDF and private input hashes. Its production_code_unchanged assertion was checked against the actual working tree before this report was written. The commit containing this report and the verification overrides is the R05 gate revision; prior implementation commits are its ancestors.

## Acceptance matrix

| Gate | Verified result |
| --- | --- |
| Official authority and reader | Original institution/journal/calendar evidence hashes checked; normal discovery, review and reader qualification APIs used; compiled B5 recipe matches actual replay configuration |
| Original immutable PDF | SHA69b8aa8bf22702137bc85f9451b8b0422a1a757f06618d2726dcbbdb01a56936,69 physical pages, pinned original bytes |
| Every physical-page outcome | Per-page production-resolver ledger for all69 pages:64 accepted,5 rejected,0 missing |
| Real worker provenance | Every selected decision links to native evidence, immutable CPU-worker evidence and a successfully completed supervised worker turn |
| Page65 positional proof | Accepted via url_continuation_verified; proof absent from input candidate and present in worker result; PDF/page/native/candidate hashes and missing numeric scope verified; worker evidence identity and confirmed process exit checked |
| No blanket numeric exception | The gate verifies the actual missing-number set and narrow positional proof fields; it does not change validator policy or insert accepted decisions |
| Opening ownership | Original pages22–62, excluding preceding audit text on22 and next-section text on62 |
| Annex ownership | Original pages67–69, separately owned and linked to the same workspace through actual PDF relationship evidence |
| Facts and consultation | Two reconciled units, one workspace,44 current fact pages; guarded owned-text and chatbot-context paths tested |
| Batch/format stability | Native/OCR/vision/plain and proven Docling formats, same-page divisions, literal examples, ambiguous metadata, serialized fences, and original batches1/8/69 plus boundary splits verified |
| Evidence changes | Removed, rejected and accepted-replacement closing evidence fences stale facts/text; restoring valid evidence restores access; final69-page ledger equals pre-consultation ledger |
| Automatic recovery | Closing/supporting-page events, bounded recovery, restart, rollback, narrower rebuilt units, idempotency and cached69-page replay tested |
| Required original checks | Source captures, private page65 worker/facts and private page22 restricted-validator check all executed; no required original check remains skipped |
| No fabricated expected domain rows | Source/index/admission/reconciliation APIs create actual workspaces/resources; no expected catalog/ownership rows are inserted |

The new integrated_backend_verified field is stored only in page-validation-r05-receipt.json. It is engineering verification evidence, not a browser switch or a production-ready/coverage flag. Source cutover and complete coverage remain false.

## New verification checks

backend_verification_receipt inspects bounded sets of16 current pages under the required-policy lock. It verifies the immutable decision/evidence graph and successful worker supervision; it never grants acceptance. The real worker already regenerates independent OCR and positional proof against the pinned bytes. The gate explicitly checks that stored provenance instead of assuming accepted=True is sufficient. The per-page ledger records state, reason, stage, candidate/decision/policy IDs and worker/evidence IDs without copying full page bodies.

The receipt is checked again after ownership, facts, guarded consultation and fault-injection recovery. No mixed or changed final decision set is accepted. Negative receipt tests reject copied input proof, wrong document/page/text hashes, wrong numeric scope, malformed coordinates and missing corroboration. These are QA assertions, not an alternative production validator.

## Exact test results

Main serial command, with PostgreSQL, original source captures, retained cache and private page65 PDF/response supplied:

    python -m unittest test_backend_verification_receipt test_ownership_acceptance test_structural_lines test_ingestion_multiline_acts test_pdf_annex_relationship test_page_validation_official_recipe test_ingestion_annex_inventory test_ingestion_units test_ingestion_validated_pages test_page_validation_delivery test_ingestion_validation_consumers test_ingestion_gazette_replay test_ingestion_replay_guard test_ingestion_gazette test_ingestion_workspace_text test_page_validation_jobs test_full_edition_validation

```text
Ran 339 tests in 667.384s
OK (skipped=1)
```

The skipped test was test_page_validation_jobs.ValidationPostgresCommitTest.test_original_page22_ocr_commits_via_restricted_validator, because its private request variable was missing in that invocation. This was not silently waived. The unchanged retained OCR input was exported read-only; its text SHA matched the test's independently pinned da98770a9fa01601b4a1bffe13609e2189b81c9645d456ec77a86b8f02f20b8d. Supplying DENTRO_OFFICIAL_PAGE22_PDF and DENTRO_OFFICIAL_PAGE22_REQUEST, the exact skipped method ran separately:

```text
Ran 1 test in 8.511s
OK
```

Thus338 main-run passes plus the resolved private case equal339 distinct checks passed, with no required check left unexecuted. No code changed between the two runs. The code manifest records both results transparently rather than claiming the main run had no skips.

Source replay completed backend_decision_ledger_verified, original_ownership_oracle_passed, all three stale_closing_fenced_and_restored cases and integrated_backend_gate_passed. The final receipt includes all69 decisions and the inspected positional proof. git diff --check passed.

The main run exceeded10 minutes because it combined the broad regression suite with the bounded CPU source replay. Progress was inspected: the worker was advancing through layout/OCR stages and PostgreSQL shared memory remained healthy. No blocked/infinite retry was observed. The original replay itself retained its15-minute execution budget. This task used a fresh isolated postgres:16 container, dentro-r05-postgres, with512MiB shared memory and no published port; other test databases were preserved.

## Remaining limits, deliberately not approved as coverage

- Pages8/20 reject numeric_occurrence_missing;14/15/21 reject numeric_evidence_missing. Their validation jobs completed, but their text is not approved. These pages are outside the target opening/annex and remain explicitly listed; the edition index is partial.
- Native/layout/OCR candidates were tried before retained vision responses. No live Qwen, other model or GPU process was started.
- The replay uses original HTTP/PDF captures at I/O boundaries; it is not a fresh nationwide crawl or proof of current live-site availability.
- Chat retrieval/authorization is verified; live model response quality and actual browser behavior are not claimed.
- Existing production records have not been migrated, and production has not been activated. Browser/API presentation, production-copy migration/rollback, independent release review and controlled activation remain separate gates.

## Decision review

Alternative: infer readiness from the old accepted Boolean or source metadata, and rerun all OCR to conceal unresolved pages. Rejected. R05 instead verifies real current immutable decisions, supervised worker evidence and exact original ownership, while retaining unrelated numerical rejections under the plan's explicit unresolved-page allowance.

## Files changed

- backend/tests/backend_verification_receipt.py
- backend/tests/test_backend_verification_receipt.py
- backend/tests/test_full_edition_validation.py
- docs/verification/page-validation-r05-complete.md
- docs/verification/page-validation-r05-code-manifest.json
- docs/verification/page-validation-r05-receipt.json
