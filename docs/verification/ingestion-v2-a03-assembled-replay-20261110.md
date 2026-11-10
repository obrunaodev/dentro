# A03 — assembled official PDF cache, partial replay

10 November 2026. Local isolated SQLite fixture; no production changes, GPU inference or live catalog writes. The original 69-page TCE-MG PDF has SHA-256 `69b8aa8bf22702137bc85f9451b8b0422a1a757f06618d2726dcbbdb01a56936`. The PDF, page text and fixture database are private and are not committed.

The previous private cache was copied to `/tmp/dentro-a03-assembled-private` without altering the source. Recorded model responses for pages 10, 11, 16, 17, 19, 24–29, 31, 32, 40, 42, 46, 51, 53, 55 and 56 were replayed through the current vision worker with independent OCR rechecking. Each reported `repair_ready_for_safe_reindex`. Pages 1 and 9 had already been independently accepted in the copied cache, as documented in the earlier handoffs. The resulting cache also contains the earlier native, layout and OCR outputs.

That copied fixture could not safely continue its page 60 CPU job: its original supervisor launch had no confirmed-exit receipt, and its subject remained running. No exit receipt or accepted page was fabricated. Instead, the test imports the digest-bound page cache into a fresh isolated fixture, performs all nine index turns, then runs the remaining layout and OCR jobs. It replays the saved 62 and 65 model responses through the current worker with independent OCR, without a GPU request. The complete fixture has 68 accepted physical pages; page 65 remains rejected with `numeric_evidence_missing`. The index remains `partial`, with no queued/running CPU or vision jobs. The page 65 vision job is dead with `vision_unverified`. All four page 65 stages reject it. The fixture snapshot is `/tmp/dentro-a03-assembled-result/` and contains private document text.

The listing, source authority and act-boundary recipe are synthetic. The 301 act rows and admission jobs are fixture artifacts, not verified official acts. Neither official listing enumeration, correct act and annex ownership, catalog publication, browser behavior nor a complete edition replay is proven. Page 65 must be independently resolved before a safe full-edition reindex; a successful page test alone would not establish the missing real source-to-catalog chain.

The snapshot-producing command returned:

```text
{"stage": "vision", "page": 62, "outcome": "repair_ready_for_safe_reindex"}
{"stage": "vision", "page": 65, "outcome": "vision_unverified"}
{"summary": "fresh_fixture", "index_state": "partial", "unresolved": [65], "pending_cpu": 0, "queued_vision": []}
Ran 1 test in 70.725s

OK
```

The opt-in test requires the private assembled cache and recorded responses. Run from this worktree, with the existing CPU image and read-only model volume:

```sh
docker run --rm --cpus=2 --memory=4g \
  -v "$PWD":/work:ro \
  -v /tmp/dentro-a03-assembled-private/progress.sqlite:/cache.sqlite:ro \
  -v /tmp/dentro-tce-resume-private/vision-output:/records:ro \
  -v /tmp/dentro-tce-20250909.pdf:/sample.pdf:ro \
  -v dentro-ingestion-v2-models:/models:ro -w /work \
  -e PYTHONPATH=backend:backend/tests -e DOCLING_ARTIFACTS_PATH=/models \
  -e CUDA_VISIBLE_DEVICES='' -e DENTRO_OFFICIAL_TCE_PDF=/sample.pdf \
  -e DENTRO_TCE_CACHE_DB=/cache.sqlite -e DENTRO_TCE_VISION_RECORDS=/records \
  -e DENTRO_DOWNLOAD_RESERVE_BYTES=0 dentro-ingestion-v2-cpu:test \
  timeout 1100 python -m unittest \
  test_ingestion_tce_assembled.OfficialTceAssembled.test_fresh_fixture_reuses_prior_page_cache_and_runs_remaining_cpu -v
```

The strongest alternative was to release the inherited stuck turn by editing its receipt or to accept the page 65 model response. Both were rejected because they would invent physical-exit or numeric-completeness evidence. The fresh fixture preserves the safety boundary while establishing a single assembled partial result.
