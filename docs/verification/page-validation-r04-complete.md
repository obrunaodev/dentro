# R04 — ownership acceptance closed locally

Baseaf11ae7; isolated branch codex/page-validation-r04. Start2026-11-11 21:16:54 UTC; completed within45 minutes. Previous drafts unchanged. No deployment, package additions, GPU inference or bare-metal service changes. Changes exist in backend matching and its tests; browser status presentation is still a later phase.

## Defects reproduced and repaired

Initial new acceptance run failed3 of5 cases: verified layout starts/annexes did not match their plain equivalents; code examples could create/end publications; an unclosed fence could permit edition-end confirmation.

Structural matching now applies same-page, unique Docling heading evidence to starts, multiline starts, explicit endings, section endings and annexes. Raw approved content, hashes and line indexes remain unchanged. Annex display matching retains the original independent PDF-link identity. Other stages cannot borrow layout metadata to promote a heading.

Fenced literal examples are tracked across pages and serialized worker cursors, including backtick/tilde type and minimum closing width. Their text remains in the document, but does not create publication identity, concurso evidence or annex links. Unclosed examples cannot confirm edition end. A boundary-like ATX marker without sufficient structural evidence stays unresolved rather than falling through to an apparently confirmed whole-tail publication.

The new unproven_structural_boundary and unclosed_code_fence reasons are parser/act/gap evidence in the backend, not new browser controls. They mean ownership lacks sufficient proof, not that extracted text was accepted for catalog use. Engineering owns reader/extraction investigation; improved evidence can follow the existing validation-event recovery path. Users are not asked to approve uncertain ownership. No complete Markdown parser or arbitrary formatter normalization is claimed: supported inputs are current plain native/OCR/vision output and proven Docling ATX headings; uncertain structures remain unresolved.

## Acceptance matrix

| Requirement | Evidence |
| --- | --- |
| Native/OCR/vision/layout parity | Equivalent fixtures produce the same exact owned line ranges while preserving original pages |
| Multiline and page/batch splits | Equivalent heading packets across physical pages and batch sizes1/8 pass; pending matching views retain raw locators |
| Misleading prose/escaped/inline/indented markers | No false heading promotion; original owned range preserved |
| Code examples | Cannot create acts, close an act, create concurso evidence or attach annexes; raw example content retained |
| Fence restarts and ambiguity | JSON cursor roundtrip, mismatched/short closing markers, unclosed fences and duplicate metadata covered |
| Metadata provenance | Wrong-page, nonheading, duplicate and foreign-stage metadata cannot authorize promotion |
| Same-page acts | Explicit disjoint ranges checked; unrelated text remains outside units |
| Detached annexes | Existing ambiguity/wrong-parent/link tests plus new layout-heading/PDF-link relationship test pass |
| Independent original oracle | Pins original PDF SHA, opening22–62, annex67–69, exactly44 current fact pages and one workspace |
| Actual neighbouring text excluded | Audit number1119780 and party name exist in selected page22 but not owned text; next-section text exists on selected62 but not owned text |
| Original batch invariance | Reparse production-resolved original candidates using batches1,8,69 and explicit splits21/22,61/62/63,66/67/68/69; same bounds |
| Trusted workflow | Normal source qualification, acquisition, restricted validation worker, indexing, admission, reconciliation, facts and guarded text reads |
| Stale evidence | Original workflow tests removed/rejected/replaced closing decisions; facts and chat fenced and restored |

Original source names/pages live only in the independent test oracle, never production conditions. Synthetic accepted booleans are parser fixtures only; the original replay obtains acceptance through the actual restricted validator. Original oracle verifies source witness text is present before asserting exclusion, avoiding vacuous negative tests. No expected catalog/ownership rows are inserted.

## Verification

Combined command in the existing CPU image with PostgreSQL, private original captures/cache and page65 worker inputs:

    python -m unittest test_ownership_acceptance test_structural_lines test_ingestion_multiline_acts test_pdf_annex_relationship test_page_validation_official_recipe test_ingestion_annex_inventory test_ingestion_units test_ingestion_validated_pages test_page_validation_delivery test_ingestion_gazette test_ingestion_workspace_text test_full_edition_validation

```text
Ran 212 tests in 513.156s
OK
```

No skips or expected failures. Original replay output includes original_ownership_oracle_passed with44 facts, two units, opening22–62 and annex67–69. Source/edition receipt: page-validation-r04-receipt.json. One additional multiline-format acceptance case was added during that run and separately verified with the complete current ownership module:

```text
Ran 13 tests in 0.004s
OK
```

No production code changed after the combined run started. git diff --check passed. Earlier oracle attempt incorrectly passed69 pages to the sparse resolver's16-page limit; the oracle now performs bounded16-page queries. The corrected oracle first passed against the retained real replay database, then passed inside the full combined run. No validator limit was weakened.

## Remaining limits

Original pages8,14,15,20,21 remain explicitly unresolved numeric-evidence cases. They do not overlap the verified opening/annex. Source/index coverage remains partial; cutover/production activation remain false. This closes R04's ownership acceptance scope, not R05 release consolidation, browser verification, legacy migration or deployment.

## Decision review

Alternative: remove Markdown syntax globally or accept guessed headings without provenance. Rejected because it can turn body/code text into ownership boundaries and alter approved locators. The repair uses matching views, independent source evidence and conservative unresolved states.

## Files changed

- backend/app/ingestion_acts.py
- backend/app/structural_lines.py
- backend/tests/test_ownership_acceptance.py
- backend/tests/original_ownership_acceptance.py
- backend/tests/fixtures/ownership-original-oracle.json
- backend/tests/test_full_edition_validation.py
- backend/tests/test_pdf_annex_relationship.py
- docs/verification/page-validation-r04-complete.md
- docs/verification/page-validation-r04-receipt.json

## Verified production hashes

- backend/app/ingestion_acts.py: b14aa4f097160ddba6cb9a522c9a64dfddffad11db47ff12785a02162b98bfff
- backend/app/structural_lines.py: 3f601c8de522e391aed2553b8a57f21e1c9d736366ab6ee9cba1fe5238ff962c
