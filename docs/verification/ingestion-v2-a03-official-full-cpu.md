# A03 — official 69-page bounded CPU sweep and Qwen page canary

9 November 2026. Worktree `codex/a03-full-edition`, isolated from production. The PDF was the original official public 9 September 2025 TCE-MG edition, SHA-256 `69b8aa8bf22702137bc85f9451b8b0422a1a757f06618d2726dcbbdb01a56936`, 69 physical pages. The PDF and transcribed page text are not committed.

## Actual worker sweep

The test `test_ingestion_tce_full_cpu.OfficialTceFullCpu.test_official_edition_bounded_cpu_worker_sweep` used the real 69-page PDF bytes and the existing gazette native, layout and OCR workers in an isolated SQLite fixture. The source registry, URL, listing and act-boundary recipe were synthetic: this is not proof of the official listing source, act identities, complete concurso ownership, annex relationship or catalog result. No GPU was used by this sweep. The container had two CPUs, 4 GiB RAM, an existing CPU Docling model volume and a 20-minute internal time budget; vision was disabled in the sweep. Native processing finished all nine finite turns.

After native indexing, 9 of 69 pages had passed native quality checks and 60 required fallback. All 60 were attempted with existing Docling layout and Tesseract OCR; layout rejected all 60, OCR accepted 36 and rejected 24. While the CPU sweep was running, page 1's Qwen result described below was replayed through the isolated vision worker using a local recorded-response HTTP fixture. The worker independently checked it again, stored it accepted, and queued another vision-needed page. At the end, 9 native + 36 OCR + 1 vision = 46 accepted pages, with **23 physical pages still unresolved**:

```text
9, 10, 11, 16, 17, 19, 24, 25, 26, 27, 28, 29,
31, 32, 40, 42, 46, 51, 53, 55, 56, 62, 65
```

There were no queued/running CPU repair jobs; the edition remained `partial`. One vision job had completed for page 1 and the next was queued; vision work is deliberately bounded one active page per edition. This is the expected safe result while Qwen is unavailable for the remaining pages. The test's `OK` means the partial disposition and finite CPU sweep were verified, **not** that 69 pages were completely recovered or cataloged.

```text
Ran 1 test in 1066.739s

OK
```

The process output contained stage, page number, status and counts only; it did not print transcribed content. The test used the original code at execution time except for later adding a separate recorded-response test and loosening an overstrict all-pages-recovered state assertion. The full sweep did not exercise an active real publisher or authenticated catalog API.

## Qwen last-resort page test

The user had previously authorized stopping BH Maps; the parent explicitly authorized this bounded canary. Before the test, `bh-map-qwen-worker` was running and it was the only GPU compute process. A first isolated client attempt failed before model inference because the image's `/app/backend/app` directory was root-only. The cleanup trap restored BH Maps to running. The client was corrected and the canary repeated: BH Maps was stopped, the GPU was checked for other compute processes, and disposable containers on a separate internal network ran the existing `dentro-ollama:0.40.13` model and Dentro inference gateway under the shared GPU admission lock, with CDI restricted to GPU 0. Existing Dentro and Cisca model/gateway containers remained stopped. No driver, clock or shared runtime setting changed.

Original page 1 had previously failed native, layout and OCR quality checks. The existing `qwen3.8:27b-q4_K_M` vision model produced an independently OCR-verified transcription that also passed page quality:

```json
{"page":1,"accepted":true,"reason":"automatic_quality_checks_passed","independent_verification":true,"elapsed_seconds":101.55}
```

Peak sampled GPU 0 memory was approximately 17,720 MiB, GPU 0 temperature 53 °C; GPU 1 was idle during the isolated inference. The one-request canary exited with `CANARY_FINAL_STATUS=0`, the disposable model/client/gateway and network were stopped, and the original BH Maps container was restored to `running`. A subsequent `nvidia-smi` showed its new compute process, but this observation does not prove training progress or checkpoint continuity.

The actual model output was saved in `/tmp/dentro-tce-full-private/page1-vision.json` with mode 0600. It was then supplied through a loopback-only HTTP fixture to the current gazette vision worker. That is a **recorded Qwen response replay**, not another live model call. The worker re-ran its independent OCR verification, persisted the accepted vision page, and queued the next page; it did not make the edition complete. The reproducible second test `test_original_qwen_response_reaches_gazette_worker_after_cpu` repeated this sequence from fresh native/layout/OCR work and returned:

```text
Ran 1 test in 26.100s

OK
```

A direct query of the worker-produced cache additionally confirmed that page 22's accepted OCR isolates edital 1/2025 from the unrelated prior municipal audit, and page 67's native extraction yields dated, page-cited registration opening/deadline. The page-22 boundary and page-67 annex are not yet proven to belong to the same admitted act by a complete workflow.

## Reproduce

Provide the original public PDF as a read-only bind mount and use the existing image and model volume; do not run inherited class tests accidentally when a real sample is enabled. For the bounded CPU sweep:

```sh
docker run --rm --cpus=2 --memory=4g \\
  -v /private/tmp/dentro-a03-full-edition:/work:ro \\
  -v /tmp/dentro-tce-20250909.pdf:/sample.pdf:ro \\
  -v dentro-ingestion-v2-models:/models:ro -w /work \\
  -e PYTHONPATH=backend:backend/tests -e DOCLING_ARTIFACTS_PATH=/models \\
  -e CUDA_VISIBLE_DEVICES='' -e DENTRO_OFFICIAL_TCE_PDF=/sample.pdf \\
  -e DENTRO_TCE_SWEEP_SECONDS=1200 -e DENTRO_DOWNLOAD_RESERVE_BYTES=0 \\
  dentro-ingestion-v2-cpu:test timeout 1450 python -m unittest \\
  test_ingestion_tce_full_cpu.OfficialTceFullCpu.test_official_edition_bounded_cpu_worker_sweep -v
```

For the recorded-response test, additionally bind the private vision JSON read-only as `/record.json`, set `DENTRO_RECORDED_TCE_VISION=/record.json`, and run the second dotted test name. The private JSON may contain names and other text from a public document: do not commit it or print it to logs.

## Remaining gate

The full edition still has 23 pages needing independently verified Qwen or another valid recovery. Existing source/record/act decisions require the safe replay work being developed separately. Until every required page and act boundary is resolved and the annex-to-edital relationship is proven by the real workflow, no end-to-end catalog pass, current status, nationwide coverage or ETA can be claimed. Do not bypass validation by treating the entire PDF as one act or by blindly accepting model output.
