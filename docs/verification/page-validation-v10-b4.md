# V10-B4 — Separate PDF annex units and supervised metadata

**B4's remaining implementation gaps are closed and locally tested. Nothing is deployed or activated.** This finishes the execution/cache integration, separate annex-unit workflow and scoped original-document checks described in the frozen handoff. It does **not** establish source qualification or a successful current-policy 69-page production replay: original page 22 still fails numeric validation. All three source-readiness/coverage/cutover flags remain false.

Work is on `codex/page-validation-v10-b4` in `/private/tmp/dentro-page-validation-v10-b4`, following checkpoint `6b94162`. The resumed session began at 2026-11-11 16:34:27 UTC (13:34:27 America/Sao_Paulo), within the requested 45-minute timebox. The main workspace's 18 pre-existing draft paths remain untouched. No GPU, bare-metal, Cisca or BH Maps service was used or changed.

## Closed gaps

### One admitted turn, one accurately recorded execution

The former `attach_internal_links` subprocess launch has been removed. It now only attaches supplied metadata to parser-only page copies; an annex-configured indexing call without a supervised metadata reader fails explicitly.

`GazetteExecution` handles three paths under the existing durable CPU pool and watchdog:

1. Cold native extraction and missing metadata run together in `app.ingestion_gazette_batch`, under one child and one confirmed exit receipt.
2. Cached native text with missing metadata runs one metadata-only child in the admitted turn. Its receipt records that a process actually ran.
3. When both inputs are cached, indexing launches no child and retains the existing explicit unlaunched-turn receipt.

The execution object rejects a second physical launch in a turn. Child failures and incomplete/malformed metadata do not become successful cache entries. Existing finite retries still apply; the regression with an exhausted retry budget leaves the job dead, the index blocked, the cursor unadvanced and the metadata cache empty. Initialization is inside the turn's cleanup boundary, so a cache-read failure cannot bypass slot cleanup.

The metadata child pins original bytes by SHA-256 and performs CPU-only work. It validates a finite range, emits a digest/version/physical-page-count packet, then optionally streams native page packets. The parent validates that packet and preserves the remaining native stream unchanged. Existing supervisor deadlines, output limits and descendant termination cover both operations.

### Durable metadata independent of text validation

Additive schema version 47 creates `gazette_pdf_link_pages`, keyed by document digest, physical page and metadata-reader version. Each checkpoint retains at most eight metadata pages in the same fenced transaction as the indexing cursor. Conflicting immutable results are rejected. The cache is independent of publisher identity and page extraction stage because it describes the same original PDF bytes, not ownership or text quality.

The existing PDF reader bounds remain: at most eight requested physical pages, 128 annotations per page, 16 coordinate pages, a 20-second coordinate budget, bounded external-tool output and 1,000-character labels. Unsupported named/action destinations, rotated/cropped geometry, invalid rectangles/coordinates and competing actions cannot grant ownership. External actions never trigger a fetch. Unsupported or unproven annexes stay unresolved; these formats are not represented as implemented support.

Metadata is attached to **copies used by the act parser**, not to native cache records or immutable text-validation candidates. Current-mode regression tests confirm that candidate/page payloads contain no `_pdf_internal_links`, no decisions are invented, and no resource grants appear before actual page validation. Retaining metadata does not grant page acceptance. Requiring a new validation policy blocks existing annex permission even when all four fixture metadata pages remain cached.

### Separate units through normal downstream mechanisms

The prior checkpoint's digest-bound relationship matcher and provenance rules remain in force: current parent, canonical notice/year, issuer compatibility, a unique reference inside owned boundaries, unique source labels, exact same-document destination and matching target label are all required. Matching notice numbers or adjacency alone do not establish ownership.

The annex has its own unit and page range inside its parent's existing workspace. An unrelated publication between parent and annex does not inherit the annex. Late-batch annex discovery requeues the parent's ordinary admission instead of creating another concurso. The grant uses the existing isolated-act permission, inventory, association and page-reference mechanisms.

New end-to-end database tests reconcile both parent and annex, read only the annex's own pages, extract cited page facts, and reject a subsequent text read after annex evidence is revoked. Source revocation, replaced bytes and changed parent evidence continue to block permission. The tests cover both SQLite and PostgreSQL.

## Original-document evidence and its explicit limit

All three private-original checks ran with the retained captures mounted read-only:

- Institution/portal authority excerpts reproduce their original hashes.
- The actual original page-62 link fragments reproduce their rectangles and both direct XYZ destinations to page 67. The new reader finds one source occurrence and the matching target label; that target contains the schedule heading.
- A **conditional segmentation test** uses raw text freshly extracted from original pages 22–69, the actual PDF link receipts and the declarative B4 recipe. It finds the opening act on pages 22–62, ending before the following administrative section, and a separate related annex on pages 67–69. Work is fed to the parser in finite eight-page batches.

That last test supplies accepted text as a parser fixture. It neither creates validation decisions nor claims those original pages satisfy the production validator. It verifies the relationship/boundary implementation given accepted text; it is not an original catalog/grant/facts replay.

The **new B4 recipe only** now accepts the observed whitespace and dash variants (`Nº 1 –` from Poppler and `Nº1-` from OCR). Prior B3 recipe/receipt files are unchanged. Publisher-specific wording remains JSON configuration, not a Python condition.

A fresh CPU-only validator proposal against the original bytes and retained page-22 OCR still returns:

```text
outcome: rejected
reason: numeric_occurrence_missing
sha256: 69b8aa8bf22702137bc85f9451b8b0422a1a757f06618d2726dcbbdb01a56936
physical pages: 69
bytes: 992491
```

The private response is `/private/tmp/dentro-b4-proposal22-20261111.json`. The rejection was preserved. Actual original-source qualification, current-policy publication and the full original edition replay remain unverified/blocked, rather than being marked complete by the conditional test. Those are the later qualification/replay gates; the source must not be counted as covered or enabled on this receipt.

## Verification

Executed sequentially against one disposable PostgreSQL 16 instance using the existing CPU test image. No packages were added.

```text
python -m unittest test_pdf_annex_relationship test_ingestion_annex_inventory \
  test_ingestion_multiline_acts test_page_validation_official_recipe \
  test_ingestion_gazette test_ingestion_gazette_cpu test_ingestion_units

Ran 122 tests in 64.951s

OK
```

There were no skips or expected failures. This includes the private-original checks and SQLite/PostgreSQL cache, supervision, permission, reconciliation and facts regressions. After strengthening the original section-end assertion, the original evidence class was rerun separately:

```text
Ran 3 tests in 0.584s

OK
``` Compilation, recipe parsing and `git diff --check` also pass. This is a focused-suite result, not a full-repository-green claim; the previously reproduced B2 replay-group baseline defect remains outside scope.

## Alternative considered

A dedicated metadata job/service was the strongest alternative. It would require another queue handoff, ownership fence and scheduling lifecycle for a small operation already inside an admitted indexing turn. A single supervised child for cold work, a metadata-only child for legacy cache misses and durable immutable reuse provide accurate execution accounting with fewer moving parts. A source-specific annotation or annex rule was rejected because the same proof must work for other publishers and notices.

## Files changed in this resumed session

- `backend/app/ingestion_gazette_execution.py`: shared execution state and single-launch receipt handling.
- `backend/app/ingestion_gazette_batch.py`: supervised CPU metadata/native child.
- `backend/app/ingestion_gazette_link_cache.py`: versioned cache, packet checks and atomic retention.
- `backend/app/ingestion_gazette_cpu.py`: connect the admitted turn to the new execution object.
- `backend/app/ingestion_gazette.py`: supervised metadata requirement, parser-only copies and fenced cache checkpoint.
- `backend/app/ingestion_annex_index.py`: remove the untracked subprocess path.
- `backend/app/ingestion_schema.py`: additive metadata-cache table/version.
- `backend/app/pdf_internal_links.py`: retain the source page on every classified annotation, including invalid rectangles.
- `backend/tests/test_ingestion_annex_inventory.py`: supervised paths, cache reuse, retry exhaustion, current-policy denial, isolated reconciliation/facts/text.
- `backend/tests/test_ingestion_gazette_cpu.py`: follow the supervised I/O boundary moved to the execution object.
- `backend/tests/test_pdf_annex_relationship.py`: packet identity and unsupported PDF-form regressions.
- `backend/tests/test_page_validation_official_recipe.py`: conditional original parent/annex ranges and exact section boundary.
- `docs/verification/page-validation-v10-b4-reader.json`: disabled, pinned recipe with observed heading-format variants.
- `docs/verification/page-validation-v10-b4-handoff.md`: historical checkpoint status pointing to this receipt.
- This report.
