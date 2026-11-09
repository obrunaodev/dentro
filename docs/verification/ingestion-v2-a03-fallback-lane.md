# A03 — bounded gazette page repair

9 November 2026. Local implementation only; no deployment or live queue changes. The agent's isolated worktree began at `5f064e9` around 19:12 São Paulo; deadline 19:57:44. No GPU workload was run and no other project's service state was changed.

Rejected native pages now request one bounded repair at a time per edition: Docling layout, then Tesseract OCR, then the existing Qwen vision gateway only if both CPU stages are rejected or explicitly unavailable. Each page remains in the shared versioned cache with validation, source context and current ownership checks. Later native pages and a separate CPU repair lane do not wait on the vision worker. Missing model configuration or disabled vision yields without spending attempts. The model output must pass the existing independent OCR/numeric checks. Unverified vision is a dead job with `last_error=vision_unverified`; the existing admin jobs API may explicitly retry it, preserving previous attempt evidence. Dead/exhausted pages do not prevent later page repairs. A page whose layout or OCR stage exhausts retries after repeated timeouts or malformed output remains a visible dead job; it does not automatically advance to the next stage. An administrator can retry the job through the existing jobs API. Automatic escalation after verified bounded exhaustion remains unimplemented.

A cursor-bounded sweep finds previously indexed partial editions selected by current users and applies current route/reader/record/raw checks. Repairs retain bounded CPU turns and independent process-supervisor exit fencing. Existing accepted page caches are reused; stale source epochs and superseded edition generations cannot commit. The physical job cannot advance on unconfirmed exit, timeout or malformed output. Failed stages do not fabricate a valid page. Same-edition cursor advancement is allowed, while CPU page evidence is pinned and rechecked after vision inference.

Recovered pages do not by themselves replace previously indexed acts. Automatic reindex is narrowly enabled only for a finished partial edition with every page now accepted and no existing act rows. In all other cases the edition remains partial: safe invalidation, bounded reprojection and replay for prior act evidence are **not implemented**. Unreadable dates may also require a separate bounded discovery recovery. No claim is made that A03 or national source coverage is complete.

## Verification

Prepared runtime `dentro-ingestion-v2:test`, isolated PostgreSQL on Docker network `dentro-ingestion-v2-test`, `DENTRO_DOWNLOAD_RESERVE_BYTES=0` in tests only. An earlier pair of simultaneous test runs using a 64 MiB temporary PostgreSQL shared-memory allocation failed with `psycopg.errors.DiskFull` and subsequent recovery mode; after replacing only that disposable container with a 512 MiB allocation and running sequentially, the combined test suite at commit `6089dcf` reported:

```text
Ran 163 tests in 115.483s

OK
```

The last change `b20944a` additionally prevents malformed successful output from skipping to the next stage. Its SQLite and PostgreSQL cases for malformed output and confirmed missing CPU dependencies reported:

```text
Ran 6 tests in 4.775s

OK
```

Using the existing CPU-only image `dentro-ingestion-v2-cpu:test` and read-only local Docling model volume, a bounded worker canary used the official 69-page TCE-MG edition `https://doc.tce.mg.gov.br/Home/ViewDiario/2025_09_09_Diario.pdf`, SHA-256 `69b8aa8bf22702137bc85f9451b8b0422a1a757f06618d2726dcbbdb01a56936`. Its listing and act-boundary recipe were synthetic; this tests the official PDF bytes and worker path, not official listing coverage or full edition categorization. Native indexing advanced to its next batch. Page 1 failed layout and OCR and waited for vision; page 2 failed native validation (`table_or_column_layout`), failed layout (`numeric_evidence_missing`), and passed OCR (`automatic_quality_checks_passed`). Vision was disabled in the test. No model inference was run. The canary including inherited fixture tests reported:

```text
Ran 19 tests in 42.660s

OK
```

The strongest alternative is immediate full reindex whenever a page improves. It was rejected because an edition with existing acts may have published facts whose ownership or boundaries change; without a durable invalidation and publication fence, replay can leave stale facts visible or affect independent evidence.
