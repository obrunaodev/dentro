# D4 CPU OCR budget · 2026-11-17

The combined D4 replay stopped at the disposable client's 300-second limit. A separate repeat of the mixed-region case failed before executing any test, inside setup for `scanned_official_act.pdf`. Tesseract exceeded the 45-second page budget. The overlapping region assertions had not run in that repeat.

I rendered that scan once at 200 DPI in the pinned, one-CPU Linux worker image. I ran the same Portuguese/English Tesseract recognition command four times, alternating the thread limit with a clean environment. All four returned 10,604 bytes with SHA-256 `55d24233e34a94d5f440d818879115296875c23b34c0389c51fe652e942a50c5`.

| Execution | First sample | Second sample |
|---|---:|---:|
| Default OpenMP | 5.693 s | 4.266 s |
| One OpenMP thread | 2.071 s | 2.107 s |

The worker now applies the single-thread limit only to Tesseract recognition, both for the full page and the uncovered or masked region. Page workers supply concurrency. The page deadline, recognition settings, retry budget, accepted evidence rules and GPU access stay the same. Extending the timeout would permit a slower command to occupy the worker longer.

The isolated PostgreSQL, S3 and CPU integration invocation ran `rebuild.native.test_ocr`, `rebuild.native.test_uncovered` and `VisionReadinessTests.test_e_mixed_body_ignores_unrelated_header_masks_but_selected_overlap_is_structural`. It reported `Ran 19 tests in 127.720s` and `OK`. A regression checks the thread limit at the actual process launch and still requires the real OCR words. The mixed-region test verifies an unrelated mask does not block local evidence, while an overlapping mask holds it. The benchmark is specific to this CPU image and scan. Live iaia throughput and the real Qwen gate still require their own evidence.

The next readiness run passed all 13 tests in 61.922 seconds. The dispatch/review repeat had a crash-case test-client deadline failure. Its focused repeat instead hit a separate concrete cleanup defect while setting up OCR. A Tesseract process that did not exit within the one-second post-cancel wait exposed a raw `subprocess.TimeoutExpired`. The OCR job recognizes typed native errors and releases its lease through the recorded failure path. The adapter now translates that cleanup failure and closes both pipes even if the process wait times out. An independent pinned Linux run of Poppler and OCR adapter tests returned `Ran 18 tests in 7.355s` and `OK`. Its new regression exercises the cleanup timeout on a real cancelled test process with a controlled wait boundary. This fixes error classification. The fully combined dispatch/review run is still open.

The focused real PostgreSQL crash/restart test then reported `Ran 1 test in 19.774s` and `OK`. It verifies an interrupted command on each side of the attempt-charge boundary using the local trusted gateway fixture.
