# Page 22 — Ordinal-sign numeric boundaries

**Fixed locally and verified; not deployed.** The unchanged original page-22 OCR now passes a fresh independent CPU validation and commits through the restricted PostgreSQL validator worker. The fix is a shared numeric-token boundary rule, with no page, institution, banca, document-number or location exception. No original text, numeric value, threshold, decision authority or count requirement was changed.

Work is isolated on `codex/page22-numeric-validation` at `/private/tmp/dentro-page22-numeric-validation`, based on B4 `5e6dd22`. The session began 2026-11-11 16:50:34 UTC (13:50:34 America/Sao_Paulo) and finished within the 45-minute limit. The main workspace's 18 unrelated drafts are untouched. No bare-metal service or GPU was used, no new model inference ran, and no package was added.

## Reproduced cause

The native PDF says `EDITAL Nº 1`; the retained OCR says `EDITAL Nº1`. Both contain the same digit. Python classifies `º` as a Unicode word character. The old `\b` boundary therefore does not match between `º` and `1`, even though it matches before the spaced native `1`.

The actual original inputs gave these counts:

| Comparison | Native occurrences of `1` | OCR occurrences of `1` | Missing occurrences |
| --- | ---: | ---: | --- |
| Previous tokenizer | 3 | 2 | `1` once |
| Corrected tokenizer | 3 | 3 | None |

The basic set-based quality check could still see `1` elsewhere in the OCR. The stricter occurrence-count comparison then correctly enforced its rule, but operated on an incorrect token list and returned `numeric_occurrence_missing`. This was a tokenizer error, not a missing digit in the OCR, GPU bottleneck or need for another model.

## General fix

`document_quality.NUMBER` now treats masculine/feminine ordinal signs (`º`, `ª`) as numeric separators. It handles attached number designators such as `Nº17` and ordinal suffixes such as `1º` without requiring whitespace. Ordinary punctuation, dates, amounts, hierarchical numeric strings and unrelated alphanumeric identifiers preserve their tested behavior.

The same compiled rule serves ordinary numeric quality checks, the stricter occurrence comparison and positional URL proof checks. Its previous import through `positional_url_evidence.NUMBER` remains available, while validation now imports the rule directly from its owner.

The fix does not normalize or rewrite saved OCR/PDF text. It does not replace occurrence counts with sets, trust a model's claims or add a known-page exception. Actual omissions and changes still fail, including removal/change of the original attached edital number when that same digit appears elsewhere on the page.

## Original evidence and trusted commit

Pinned original PDF:

```text
sha256: 69b8aa8bf22702137bc85f9451b8b0422a1a757f06618d2726dcbbdb01a56936
physical pages: 69
bytes: 992491
page: 22
native text sha256: 324e826192498f2f426b456dbb70f95315f79bb5756ee899d9d8ec85e828e1bc
OCR text sha256: da98770a9fa01601b4a1bffe13609e2189b81c9645d456ec77a86b8f02f20b8d
```

Fresh CPU validation of those unchanged inputs returned:

```text
outcome: accepted
reason: automatic_quality_checks_passed
independent word agreement: 1.0
independent OCR confidence: 95.31
missing independent numeric groups: []
```

The standalone proposal is private at `/private/tmp/dentro-page22-numeric-proposal.json`. Private pinned test inputs are at `/private/tmp/dentro-page22-numeric-evidence`; original captures remain read-only at `/private/tmp/dentro-v10-b-evidence`. No full original text or personal data is committed with this report.

The PostgreSQL regression queues the real OCR candidate and runs the supervised worker using the existing restricted validator login. It checks that the resolver selects an accepted decision under the current policy and that the selected candidate text still has the original OCR SHA-256. The test does not insert an accepted decision directly, bypass worker permissions or create production catalog rows.

The existing runtime policy fingerprint already includes all three changed validation files. Its validator revision changes automatically:

```text
previous: e73fd040c5bb6c9b0191dddb245dac61d83fc4c857b2c6132c517dec5f863775
fixed:    44384180cabf37d51fc12c32a86da2ccda0ffe6659f412b108d37e02981b1432
```

The tool/options fingerprint and dependency contract remain unchanged. Normal current-policy ingestion consequently requests fresh decisions under the new revision; this work does not edit historical decisions or relabel old rejections in place.

## Regression results

Focused token, original-page, proposal and URL-proof checks:

```text
Ran 32 tests in 24.248s

OK
```

The original page-22 restricted-worker commit check:

```text
Ran 1 test in 7.730s

OK
```

Full focused regression run, using the existing CPU test image and one disposable PostgreSQL 16 instance:

```text
python -m unittest test_numeric_ordinal_boundaries test_page22_numeric_original \
  test_page_validation_proposal test_positional_url_evidence test_page_validation_cpu \
  test_page_validation_store test_page_validation_jobs test_page_validation_readers

Ran 112 tests in 89.673s

OK
```

No tests were skipped and no expected failures were present. The original page-22 and original page-65 checks ran with fresh OCR. Tests preserve rejection of missing repeated values, altered numbers/dates/URLs, forged evidence, changed original bytes, policy mismatch and unauthorized decision writes. Added tests cover attached/spaced ordinal forms, suffix values, ordinary identifiers, the exact private input hashes, unchanged-original acceptance and original-number removal/change.

Compilation and `git diff --check` pass. This is a focused validation-suite result, not a full catalog, source qualification, browser or 69-page replay claim. The change clears the diagnosed page-22 numeric blocker locally; later source qualification/replay and deployment remain separate gates.

## Alternative considered

A set-only comparison would hide this rejection but would also allow a genuine repeated number to disappear. Keeping occurrence counts and correcting their lexical boundaries preserves that safeguard. Inserting spaces into stored OCR would change immutable candidate text unnecessarily; understanding the format in the shared tokenizer preserves original evidence.

## Files changed

- `backend/app/document_quality.py`: shared ordinal-aware numeric rule and basic numeric checks.
- `backend/app/page_validation_proposal.py`: use the shared numeric rule for occurrence checks.
- `backend/app/positional_url_evidence.py`: use the same rule for positional-proof comparisons.
- `backend/tests/test_numeric_ordinal_boundaries.py`: generic positive/negative numeric boundary regressions.
- `backend/tests/test_page22_numeric_original.py`: original unchanged OCR acceptance and altered-number rejection.
- `backend/tests/test_page_validation_jobs.py`: generic retained-evidence fixture support and real restricted-worker commit regression.
- This report.
