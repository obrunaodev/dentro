# V10-B3 — Bounded multiline headings and section endings

B3's parser and checkpoint integration are implemented locally. No production source, service or GPU configuration changed. The official reader remains disabled and unqualified. This is not a completed real-edition replay or a coverage claim.

## Implementation

The existing single-line parser remains unchanged unless a source configures `heading_start_pattern`. In that mode, a small heading buffer survives finite page batches and accepts only a full match of the configured `start_pattern`. It preserves each original physical page, line, selected extraction stage, text hash and any candidate/decision/policy identifiers. It never joins arbitrary columns or searches backward through the edition.

The buffer defaults to eight nonblank, nonignored lines; configuration can select two through twelve. The joined heading is capped at 4,096 characters. A conflicting new heading, skipped/repeated/unreadable page, incomplete ending or exceeded limit produces an unresolved act and an explicit gap with its original location. Rejected headings retain bounded excerpts and page evidence in `gazette_index_acts`; they are not silently discarded. A changed recipe cannot resume an old pending heading.

`identity_template` composes an identifier from literal named regex captures, for example `{id}/{year}` when the date appears later in the heading. Arbitrary field access, conversions and format specifications are rejected. This preserves the heading's year instead of treating its truncated number as a complete identity. Issuer conflicts in body evidence still prevent confirmation.

`section_end_pattern` closes the preceding act before the matched section line. The following administrative content is excluded. The complete page hash remains part of the act's evidence, so changes to a same-page closing boundary also invalidate that proof. If the closing marker is on a new otherwise unowned page, the act remains unresolved with `external_section_boundary`: the current unit contract cannot safely represent that additional external dependency. There is no page-wide ownership fallback.

Before the database commits a continuation, the gazette checkpoint checks the prior pending heading's selected page evidence using the same current-policy fence already used for an open act. A removed validation policy cannot be bypassed by the pending buffer. The rejected transaction does not advance the page cursor or publish a candidate.

## Publisher recipe and endpoint evidence

`page-validation-v10-b3-reader.json` is a separate disabled overlay pinned to the unchanged B2 recipe. All publisher names and heading/section wording live in that JSON, not in parser conditions. It recognizes the original seven-line opening heading on page 22, retaining its identifier/year and excluding the preceding audit. It recognizes the next administrative section on page 62 and excludes it from the preceding act.

Regression fixtures use those observed heading and closing strings to test segmentation; fixture acceptance is explicitly not a PDF validation receipt. The original PDF was independently rechecked through the existing CPU validation child against its pinned SHA-256:

`69b8aa8bf22702137bc85f9451b8b0422a1a757f06618d2726dcbbdb01a56936`

- Page 22, retained OCR: `outcome=rejected`, `reason=numeric_occurrence_missing`; independent word agreement 1.0 and OCR confidence 95.31. Readable text alone does not satisfy the numeric occurrence check.
- Page 62, retained Qwen output: `outcome=accepted`, `reason=automatic_quality_checks_passed`; independent word agreement 0.9660493827160493 and OCR confidence 93.59.

These are fresh **proposals**, not committed worker decisions. Private inputs/results are under `/private/tmp/dentro-b3-evidence`; no original document text or personal data is added here. No model or GPU was invoked. Page 22's rejection was not weakened, edited away or treated as acceptance. Diagnosing its exact missing numeric occurrence belongs to the subsequent original-PDF validation gate; it prevents current real-edition qualification.

## Verification

The targeted run covers the new parser/configuration tests, the original source recipe, SQLite/PostgreSQL gazette checkpoints and supervised CPU indexing. It checks split headings across batches, exact locators, ignored journal headers, issuer agreement/conflict, year identity, bounded/incomplete/conflicting headings, skipped/repeated/unreadable pages, safe templates, section exclusion, external-boundary uncertainty and rejection of stale pending proof.

Final targeted result:

```text
Ran 75 tests in 38.648s

OK (skipped=2, expected failures=2)
```

Compilation and `git diff --check` pass. The only expected failures are the two unchanged B4 annex-ownership release gates. Two tests are skipped by their existing environment guards.

An expanded run also exercised gazette replay and large-group tests. It exposed `LargeGroupPostgres.test_paused_group_cannot_starve_other_group_releases`, with `AssertionError: 32 != 0`. Running that exact test against the clean, read-only B2 worktree at `cbdbaec1a6d1357a19b33556be049a83df634b08` reproduced it:

```text
Ran 1 test in 2.218s

FAILED (failures=1)
```

This baseline defect is outside B3 and was not changed. No full-repository-green claim is made.

## Alternative considered

Joining whole pages before matching headings would require less parser state, but would lose physical line ownership and could attach the audit or the next section to the edital. A bounded explicit heading state preserves the source's evidence and fails unresolved when that evidence is insufficient.

## Files

- `backend/app/ingestion_acts.py`: bounded heading state, safe identity composition and section endings.
- `backend/app/ingestion_gazette.py`: pending-heading page-validation fence at commit.
- `backend/collectors/source_config.py`: declarative heading, section and template validation.
- `backend/tests/test_ingestion_multiline_acts.py`: parser/configuration and observed publisher-heading regressions.
- `backend/tests/test_ingestion_gazette.py`: database-backed heading resume and stale-proof rejection.
- `backend/tests/test_page_validation_official_recipe.py`: multiline release gate now passes without an expected-failure marker.
- `docs/verification/page-validation-v10-b3-reader.json`: disabled publisher recipe overlay.
- This report.
