# R02 complete locally — closing proofs and stale-content regressions

Supersedes R02 progress/dependency reports for this implementation scope. Isolated worktree `/private/tmp/dentro-page-validation-v10-c`; prior drafts remain unchanged. No deployment, shared service changes, package additions or live GPU inference. Work started20:27:25 UTC and completed within45 minutes.

## Implemented rules

- Next-act: retain the original closing observation. For multiline starts, defer the predecessor until the full next identity is recognized; retain every supporting page. Incomplete/conflicting/unreadable headings cannot confirm the predecessor.
- Next-annex: a detached annex cannot establish a parent's end. That parent remains unresolved without an independent ending. A following annex may bound an existing annex; explicit-end requirements remain enforced.
- Explicit-end: retain the observed closing line and exact page evidence; mismatching IDs remain unconfirmed.
- Edition-end: retain the last physical-page observation. Under current validation, the last line/page must match the selected candidate and the worker-verified document bounds. A caller's at_end flag alone cannot authorize an early ending; an empty final batch cannot prove one.
- Section-end: retains original same-page/cross-page closing evidence separately from owned text.
- Skipped/repeated physical pages cannot silently bridge an open publication.

Closing/supporting pages are checked through the current production resolver during retention and authorization. Owned-page evidence is retained for native text too, preventing native-only legacy units from losing provenance on validation migration. Annex authorization checks both its own and its parent's closing dependencies. These checks use the existing document locks, record permissions, generations and source fences; no duplicate ownership store was introduced. Existing legacy transition remains explicit; this does not claim old deployed records have been migrated.

## Stale-content behavior verified

Actual original workflow first stores44 fact pages in two units of one workspace. The regression then fault-injects a removed decision, a rejected replacement and a different accepted replacement. For every case:

1. Existing stored facts are excluded by the projection's authorized facts reader.
2. Both parent and annex text are unavailable through owned_text_batch.
3. Chat document assembly returns no stale documents and indicates partial content.
4. Real claimed fact-worker jobs reject stale permission without modifying the stored facts.
5. Restoring the qualified decision restores both documents.

Fault injection uses test-only storage mutation, not a production bypass; no expected catalog rows or fabricated ownership are inserted. Separate SQLite/PostgreSQL regression proves a closing page outside the owned range remains a dependency: revoking page2 blocks facts/chat for a page1 act without including page2's unrelated content. Retained facts remain for audit; invalidation means they are not authorized for reuse, not that audit rows are deleted.

## Verification

Final serial regression command: python -m unittest test_structural_lines test_ingestion_multiline_acts test_ingestion_gazette test_ingestion_annex_inventory test_ingestion_units test_ingestion_validated_pages test_page_validation_readers.ValidationReaderTest test_page_validation_readers.ValidationReaderPostgresTest test_ingestion_workspace_text

```text
Ran 154 tests in 114.274s
OK
```

No skips or expected failures. PostgreSQL, original PDF and retained page65 response were supplied. The private registered-worker page65/facts check ran.

The final-code original-edition test also completed all workflow and fault assertions: opening22–62, annex67–69,44 fact pages, removed/rejected/replaced faults fenced and restored, sample_qualification_complete. Its receipt is page-validation-v10-c-r02-complete-receipt.json. It ran inside the earlier156-test integrated invocation, which reported8 failures in the old annex fixture. That fixture relied on an unrelated open publication being implicitly ended by an annex. The fixture now contains its own explicit section end; the complete154-test regression rerun above passes. No production changes occurred between that original replay and the rerun; only the faulty fixture changed. Earlier test-only failures (fault restoration using row keys, and parallel admission-lock contention) were corrected/retested and are not hidden as successes.

## Remaining limits

64/69 physical pages have accepted current decisions;8,14,15,20,21 remain unresolved numeric evidence. Index remains partial. Source cutover and coverage remain false. No live model execution occurred; cached vision candidates were last after native/layout/OCR and freshly validated. This closes the requested R02 proof/invalidation implementation, not production activation or nationwide source coverage. Source-specific boundary expressions stay in data; unsupported structures must remain unresolved instead of receiving page/source exceptions.

## Decision review

Alternative: include the closing/supporting page in the owned range or let any next annex confirm the parent. Rejected because both can expose unrelated publications. Separate dependencies preserve original ownership while allowing live authorization checks.

## Changed files

Production: ingestion_acts, ingestion_gazette_validation, ingestion_gazette, ingestion_permissions, ingestion_annex_index, ingestion_annex_inventory.
Tests: test_structural_lines, test_ingestion_multiline_acts, test_ingestion_annex_inventory, test_ingestion_validated_pages, test_page_validation_readers, test_full_edition_validation, edition_invalidation_replay.
New documents: this report and its receipt. Earlier drafts are unchanged.

## Verified production-file hashes

- backend/app/ingestion_acts.py: 5fb07ed1f335d497eef700893e104733d7645ddb0a7e8d5ba972eb1a050b6a23
- backend/app/ingestion_gazette_validation.py: e81b8bd6e75f4c3ca4f8c1040865b55144c00ea73e18bfae47d84b171531cb0b
- backend/app/ingestion_permissions.py: eb92c6d426a0a0c45f3c74ef9ac150a2f937040ab9cf4fce2d3d90745b3adbcc
- backend/app/ingestion_annex_index.py: 1437cea3ee6025b2da0845a7f12e55ef7be3d8fcc5bd65dbde146115595fb2fe
- backend/app/ingestion_annex_inventory.py: 4ae296a8afd898bd5234f1f85fd5d665a0576d2e496732ec2105babc23f3d2cc
- backend/app/ingestion_gazette.py: 35386eda0a6c92b936424b89f7d98e56f1cfaeb74040704e124be6df41f31122
