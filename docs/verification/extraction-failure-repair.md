# Extraction failures — investigation and repair

Baseline `502b33a`; initially clean `codex/v12-pdf-fallbacks` worktree. Started 2026-11-13 23:07:42 UTC; deadline 23:52:42 UTC. Scope: investigate the six extraction failures inherited by P05, fix demonstrated defects and verify affected paths. P06 and running application services are excluded.

## What the six failures meant

There were three failing cases inherited into SQLite and PostgreSQL, rather than six independent runtime bugs.

| Cases | Finding | Repair |
| --- | --- | --- |
| Worker extracts before chat, on both databases | Expected immediate complete extraction from a two-page PDF. Page 1 contains only `FIRST PAGE: ANALISTA TECNOLOGIA DA INFORMACAO`; the existing quality check correctly rejects its sparse native layer. Page 2 passes. | Assert partial progress, exactly page 1 unresolved, only approved page 2 available to consultation, and another extraction turn scheduled. |
| Explicit history reactivates an archive, on both databases | Reopening the archive does not bypass page validation; its first extraction turn has the same sparse page. | Assert successful reactivation with partial progress, rather than treating history subscription as permission to accept unverified text. |
| Recovered text reclassifies once, on both databases | A second extraction turn calls Docling. Its initialization raises `RuntimeError` when `/models` has no required model assets. That exception escaped the optional-runtime boundary and stopped work before OCR. The test also assumed classification still happened inside extraction and omitted its known document checksum. | Normalize initialization failures to `ExtractionError`, retain the failed layout evidence, and allow the next CPU OCR stage. Drive the test through bounded extraction turns and the real separate classification job; supply the checksum computed from the actual fixture bytes. |

The diagnostic first-pass result was `extracted_partial`, with one of two pages readable and page 1 unresolved. Its native validation reason was `sparse_native_layer`; page 2 was accepted. No acceptance threshold was relaxed to make these tests pass.

## Runtime change

`layout_engine._converter` now catches `RuntimeError` and `OSError` around third-party converter construction and pipeline initialization. It raises an `ExtractionError` containing the exception type and a bounded diagnostic, with the original exception retained as its cause. The existing pipeline then records an unsuccessful layout candidate and proceeds to OCR; originals, successful pages and the archive remain stored.

This boundary is deliberately inside the model initializer. GPU admission remains outside it: a busy GPU still raises `GPUBusy` and defers work without being misclassified as a failed document page. Invalid page ranges, device selection and thread bounds are not weakened. No model, driver, package, clock or runtime configuration was installed or changed.

Strongest alternative: catch runtime exceptions around the entire layout stage. Rejected because that scope could turn GPU capacity deferral or unrelated execution errors into document failures. Lowering the sparse-text threshold was also rejected: it would accept the page without the independent evidence the pipeline requires.

## Regression tests and fixture corrections

Three new cases verify that:

- Model initialization `RuntimeError`, missing assets and model read failures become extraction errors with their original causes; failed initialization does not enter the converter cache.
- A held GPU admission lock still defers before model loading. This uses an isolated file lock, not CUDA execution.
- A real sparse PDF preserves both native candidates, records a rejected layout candidate with its diagnostic, sends only page 1 to real Tesseract OCR, reaches complete extraction, retains the original archive and creates no vision job.

The extraction fixture now declares its actual SHA-256 and explicitly selects the inline progressive extraction/publication configuration it tests. Staged layout and separate OCR have their own suite; inherited machine environment no longer chooses those branches accidentally. The recovery test processes up to four bounded stages, waits for verified complete extraction, then runs the coalesced classification job and checks that a single reclassification preserves the original publication date and both pages.

The broader pipeline run uncovered two additional stale fixture errors. The adjacent-page batching test supplied `unused.pdf`, while layout recovery now reads the original to preserve signature evidence. It now archives a real four-page PDF and uses its real path and checksum. Its assertions remain: one conversion for adjacent pages 1–2, leaving nonadjacent page 4 for later work, with exactly two layout checkpoints. No source-file existence check was removed or bypassed.

## Verification and preservation

The initial repaired extraction selection passed all 34 cases. The focused initialization/fallback/quality/configuration selection passed 46 cases. The first broader run passed 136 of 138 and exposed the two obsolete `unused.pdf` cases described above. The final complete selection reruns:

```text
test_extraction_jobs
test_layout_runtime_failures
test_document_pipeline
test_layout_jobs
test_layout_text.LayoutConfigurationTest
```

This includes both database adapters, CPU fallback, staged layout, lease expiry, cached evidence, classification handoff, OCR/vision sequencing, quarantine, retries and GPU-capacity deferral. Real Docling model inference is not qualified by this test image, which lacks model assets; unavailable-runtime handling and real CPU OCR are exercised instead.

Only the preexisting disposable local PostgreSQL/client containers were used, with no GPU access, external network route or new packages/images. No live data, iaia service, other application container, old draft or earlier receipt was changed. Private raw logs and source hashes are under `/Users/bruno/.local/state/dentro/extraction-repair-20261113`. This is a local implementation/verification repair, not a deployment or a broader release approval.

## Final result

```text
Ran 138 tests in 131.682s

OK
```

Zero failures, errors or skips. Final application/test hashes match the frozen run. `git diff --check` and Python syntax checks pass. The client exited 0 and the disposable PostgreSQL database stopped cleanly. All six original failing extraction cases now pass, as do the two additional batching fixture cases. Completed within the 45-minute limit. P06 was not started, and no running application service or previous draft was changed.
