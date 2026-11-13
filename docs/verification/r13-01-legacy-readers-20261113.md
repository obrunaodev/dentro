# R13-01 — current validation in legacy readers

Started 13 November 2026 at 14:27:35 BRT (17:27:35 UTC); deadline 15:12:35 BRT. Base `95e0a11`, worktree `/Users/bruno/projects/dentro-v12-pdf-fallbacks`. Status: **implemented and verified in isolation; not deployed**. Previous drafts and review receipts remain unchanged. V13 release approval has not been rerun.

## Repair

`stored_document()` now resolves enrolled PDFs through the existing required-policy and authoritative selection readers. Cached accepted flags and the old whole-document processing status cannot authorize pages. Missing requirements fail closed through the existing enrollment ledger. Current selected text remains available even if an old raw cache disagrees or the legacy processing row is missing.

Current page inventories determine completeness. When that inventory is missing, selected pages remain readable but the document stays partial with `validation.total_pages_confirmed=false`. This is backend result metadata, not a new browser setting. Reads do not launch extraction or manufacture the missing inventory.

Repository-backed `refresh_pdf_text()` checks current validation before disk-cache access and before returning legacy disk results, closing enrollment changes during disk I/O. Current decisions replace stale input pages and existing gzip content. The existing extraction caller now supplies its repository rather than selecting the repo-less compatibility path. Genuine never-enrolled legacy documents retain compatibility.

Isolated act/page scopes remain bounded. Isolated snippets must be present in the same currently accepted physical page; unrelated whole-page text is never substituted. Their progress metadata includes only the supplied scope. This preserves the caller's existing ownership/boundary responsibility; it does not invent new act ownership proofs.

Fact requests verify the selected text, decision and generation again while holding the existing read fence through their queue transaction. A changed selection cannot authorize an old handoff. Reauthorization generations enter the request revision; repeated requests for the same revision still coalesce without duplicate jobs. Semantic indexing receives refreshed permitted pages, and its external write is mocked only at the I/O boundary in the regression.

No institution, organizer, region, document hash or model-specific production exception was added. Numeric/quality rules, database schema, models and GPU configuration are unchanged. The strongest alternative was deleting stale cache files during invalidation. It was rejected because correctness would still depend on delivery/cleanup timing; the authoritative read check also handles caches that already exist.

## Final verification

One frozen final source directory was mounted read-only in the existing CPU image, with a fresh PostgreSQL test server on an internal network and no exposed ports. Clients were capped at 2 CPUs/4 GiB; databases at 1 CPU/4 GiB with a bounded temporary filesystem. Existing models were mounted read-only. No GPU devices, inference calls, packages or new images were requested.

```text
python -m unittest test_legacy_validation_readers test_pdf_refresh test_progressive_publication test_validation_requirement_loss test_ingestion_workspace_text test_document_validation_status test_v12_pdf_workflow.PdfWorkflowPostgresTest.test_original_pdf_legacy_bridge_reads_only_selected_ocr_without_extraction -v

Ran 118 tests in 319.949s

OK
```

No skips. Fourteen new reader regressions run on both SQLite and PostgreSQL, plus one new original-PDF PostgreSQL regression. Coverage includes active rejection, lost requirement, policy rotation without a selection, existing disk caches, stale input/raw flags, missing processing/page inventory, document identity mismatch, isolated scope/progress, changed facts after read, generation-aware coalescing, indexing, genuine legacy compatibility and enrollment during a disk read. Existing API/account-scope, replay, policy-loss/permission and progressive-publication tests ran in the same final invocation.

The original public PDF has 23 physical pages; the real CPU/validator workflow selected its first page's OCR text. The new bridge test verifies that exact selected text/decision, with extraction forbidden on the subsequent read. This is a sample-page proof, not processing of all 23 pages or nationwide source coverage.

The original V13 reproduction was also run against the repaired source inside a local CPU-only sandbox. It now stops at the expected `MissingValidationRequirement`; the wrapper reported `Original V13 bypass reproduction is now blocked by the current-policy guard.`

Earlier exploratory runs are not release passes: the local 35-case invocation had five errors and six PostgreSQL skips because of immutable-decision fixture identity and missing layout setup; the first 75-case remote invocation had six immutable-fixture errors; a 105-case run had two errors and a 35-case run had two failures/four errors from trying to enqueue legacy jobs while v2 owned their route. These fixtures were corrected without weakening either immutable decisions or producer ownership. Intermediate 114- and 116-case runs passed before the last race/progress additions. The final 118-case invocation above uses the final byte-matched source and supersedes those exploratory results. Raw logs remain private.

## Actual upgraded-copy read probe

A separate bounded probe temporarily started only the stopped V12 test-copy server, connected with `default_transaction_read_only=on` and a 30-second statement timeout, and used the repaired readers against its existing schema-56 data. No migration, backup, reindex, new decision or extraction ran. Both readers returned the current OCR decision at selection generation 6 for the retained V12 document; supplied stale input was removed. The copy was stopped cleanly afterward. Production PostgreSQL was not accessed.

The probe output was:

```json
{"schema":56,"read_only":true,"page":1,"selected_generation":6,"stored_and_refresh_use_current_ocr":true,"stale_input_removed":true,"extraction_invoked":false}
```

The companion receipt records the full public PDF hash and runtime source hashes. All six changed source/test files match the frozen final runtime. `git diff --check` passed.

## Preserved state and files

All task-owned test containers and databases are stopped; database shutdowns were clean. The V12 copy is back in its original stopped state. No command stopped or reconfigured an existing application/GPU consumer. No source project, live database or host runtime configuration on iaia was modified. The only running task workload was CPU validation in isolated containers; test source snapshots are in a separate task directory.

Private logs, source snapshots and the read-probe script are under `/home/iaia/dentro-validation/r13-01-20261113` and `/Users/bruno/.local/state/dentro/r13-01-20261113`. No credentials or document bodies are committed.

Changed application files: `document_pipeline.py`, `pdf_refresh.py`, `document_facts.py`, `extraction_jobs.py`. Tests: new `test_legacy_validation_readers.py` and the original-PDF bridge case in `test_v12_pdf_workflow.py`. Only this verification document and its sanitized JSON receipt were added beyond those implementation/test files. No frontend change or browser test is claimed by this repair.
