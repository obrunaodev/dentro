# Collection integrity and GPU execution

## Extraction

Native PDF text extraction runs on CPU first. Only unresolved pages advance through layout recognition, OCR and visual transcription. Dedicated GPU workers set `DENTRO_LAYOUT_BUSY_POLICY=defer`: when inference holds both GPUs, they retain their FIFO place for up to ten minutes, then return the job to PostgreSQL for another attempt after 30 seconds without consuming a failure attempt. They do not initialize CPU layout models as a substitute. Explicit CPU workers retain the existing CPU behavior.

The physical-device locks allow layout extraction on different GPUs concurrently. Qwen retains exclusive admission across both cards. Model weights move back to CPU and CUDA buffers are released after each layout batch. No GPU clocks or unrelated service configurations change.

## Publisher inventories

New collection runs commit `collection_manifests` and `collection_resources` in the same transaction as the source run, retry records and pagination checkpoint. Resource IDs derive from URLs, independently of a user's query configuration. Parent URLs retain the observed publication-to-attachment relationship; content hashes identify file revisions. A missing resource in a failed or partial run never deletes previous evidence or changes a concurso to finalized.

Each manifest describes only the resources observed in that batch. It records the requested interval, listing completion, expected attachments and pending download URLs. Existing archived listing batches, discovery cursors and PostgreSQL jobs resume unfinished work. This inventory does not prove that every institution or publication has been discovered.

The administrator's **Verificar fontes** screen shows resource and pending-download counts for new runs. Full resource graphs are available only through the authenticated administrator endpoint `GET /api/admin/source-runs/{run_id}/inventory`; there is no graph browser yet. Runs created before this change return 404 until a new collection produces a manifest.

The listing reader accepts the configured five-year window. It preserves the current cursor when a publisher repeats a page, returns an empty page before its advertised total, or omits a required continuation. Raw page hashes, advertised totals and continuation cursors remain in the source-run evidence. A terminal response without an advertised total is still limited by that publisher's pagination behavior.

## HTTP revisions

Public GET responses retain the final URL, status, ETag, Last-Modified, content type, check times and SHA-256. Conditional requests reuse cached bytes only after verifying their hash. A full GET is forced at least every 24 hours, even when a publisher incorrectly retains its ETag after replacing an edital at the same URL. An unavailable origin remains a retryable failure; cached content is not presented as a successful fresh fetch.

HTTP cache metadata is disposable local storage under `http-cache`; bodies share the existing content-addressed archive. Official document response metadata also enters the persisted document evidence. Authenticated requests, anonymous cookie sessions, POST responses and responses forbidding storage do not use conditional caching. Existing origin and official-authority restrictions still apply.

## Catalog generations

A changed public catalog is written to an immutable `catalog.<snapshot_id>.json` file and its content hash is verified before replacing `catalog.json`. The snapshot records its item count and previous generation. Readers therefore see a complete published generation; a failed replacement preserves the previous catalog. Private uploads and profiles remain excluded. The last 20 generations are retained by default (`DENTRO_CATALOG_GENERATIONS`, minimum two); pruning runs only after the public replacement succeeds. Existing snapshots without generation metadata remain readable and are upgraded on the next publication call, even when their public items are unchanged.

PostgreSQL remains the operational database and job queue. A separate message broker or DuckLake migration would add infrastructure without addressing these collection checks.
