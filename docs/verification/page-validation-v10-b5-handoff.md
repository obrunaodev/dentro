# B5 — incomplete source qualification

## Verified in this time box

Worktree: `/private/tmp/dentro-page-validation-v10-b5`, base `bd5c304`.
The main worktree and previous drafts were not edited. No deployment, GPU changes, new packages or production source activation occurred.

The private replay used the pinned original institution page, journal page, calendar and 69-page PDF. It went through source discovery, official-source approval, normal reader qualification, bounded monthly listing, candidate admission, queued download/materialization and an indexing request. Only HTTP and the capture-date clock were substituted at I/O boundaries. The reader reached `enumeration_ready`, revision 2. This is enumeration qualification, not complete document/source qualification.

The restricted PostgreSQL validation worker independently accepted all 44 required pages: opening act pages 22–62 and annex pages 67–69. Old cache acceptance flags were not imported as decisions. The receipt lists the other 25 pages as unresolved, not accepted. The original source is NOT qualified through the complete workflow yet.

Two generic extraction fidelity defects were reproduced and fixed: layout omitted visible signature-widget appearance text, and Docling generated numeric-looking `&#124;` Markdown escapes for literal table pipes. Both repairs retain source evidence and still require normal numeric validation. No issuer, location, notice number or page number appears in production fixes.

## Tests run

Command inside `dentro-ingestion-v2-cpu:test`:

```text
python -m unittest test_layout_candidate_fidelity test_layout_text.LayoutConfigurationTest test_page_validation_official_recipe test_source_review
Ran 32 tests in 6.098s
OK
```

`git diff --check` passed. The full source test did NOT pass. Do not describe the above focused test result as complete source verification.

## Exact remaining work

1. Run `test_official_source_qualification` with the private captures/cache and PostgreSQL. The test now saves its exception and archive on failure. The prior disposable container deleted its temporary archive and terminal exception; do not invent a failure message. The latest isolated schema is `ingestion_1635fb315faf43ae9709e95dcee0d130`; its indexing state is `running`, cursor 17. Receipt: `page-validation-v10-b5-receipt.json`.
2. Investigate checkpoint handoff: `_checkpoint_edition` passes every selected page to `handoff_cpu_pages`, including resolver-selected vision output. CPU ingress rejects model candidates. This is a code-level suspect, not a captured exception from the failed replay. If confirmed, skip already pinned resolver-selected decisions when enqueueing new CPU candidates; never let an untrusted accepted boolean bypass model ingress. Add a regression and retain `pin_gazette_batch` checks.
3. Finish all bounded index turns, normal opening-act admission, parent/annex reconciliation, fact processing, and guarded reads. The harness asserts two associations in one workspace, exact owned page ranges and 44 fact pages. These assertions remain UNVERIFIED.
4. Only after a passing complete replay, persist sample verification via SourceRegistry, produce the combined B5 recipe and qualified receipt. Do not set readiness/catalog rows directly. Do not enable production or claim historical/full-edition coverage.

Private inputs: `/private/tmp/dentro-v10-b-evidence` and `/private/tmp/dentro-a03-proof-replay/progress.sqlite` (read-only). Diagnostic receipts/scripts: `/private/tmp/dentro-b5-proof`. Isolated PostgreSQL container: `dentro-b5-postgres`, no published port. Preserve it while diagnosing; no host GPU services were touched.

## Decision review

Alternative: relax numeric validation or import old accepted flags to qualify the source immediately. Rejected because both conceal lost source text and bypass the trusted worker. Fix extraction fidelity and replay real admission instead.

The 45-minute budget ends at 2026-11-11 17:47:06 UTC. Stop rather than run an unbounded additional OCR replay. B5 remains open until the complete source workflow passes.
