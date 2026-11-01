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

## Incremental publication

Production Compose enables `DENTRO_INCREMENTAL_CATALOG=1`. Collection and classification do not call the full catalog builder or acquire its file lock. They save evidence and invalidate affected concursos. `catalog_dirty` and the corresponding `catalog_project` queue handoff commit in the same transaction as an opportunity change or evidence link. The dispatcher recovers changes arriving while an existing job is running and retries exhausted catalog jobs after a five-minute cooldown.

Two classification threads share a 2-CPU/4-GiB container. Existing database identity checks, revisions and mutation locks remain in place. Classification refreshes only the changed archive rather than every document in its publication. Two separate `catalog-worker` threads, limited together to 2 CPUs/4 GiB, prepare one affected concurso at a time. A newer dirty revision invalidates an in-flight result before it can overwrite a prepared record. Excluded records and reconciled aliases become tombstones in `catalog_records`.

A single `catalog-publisher` uses 1 CPU/1 GiB. It reads a consistent prepared generation from PostgreSQL, writes the verified snapshot and acknowledges only that generation. It never reads PDF page bodies, source observations or contest histories. `DENTRO_CATALOG_PUBLISH_SECONDS` defaults to 30 seconds; publication is scheduled only when prepared content changed. A failure preserves the previous public file and leaves the generation pending. Publication is fenced against expired job ownership and older generations.

On deployment, the previous public snapshot seeds the prepared table so the website stays populated during initial preparation. The dispatcher invalidates current records once at bootstrap and again when the calendar day changes, keeping the rolling window and time-dependent status current. History scheduling and individual catalog lookups use prepared records in this mode. Development without the flag retains synchronous helpers for isolated local usage and tests.

The administrator review response includes `catalog_pending` when work remains; the browser explains that the review was saved and catalog publication is queued. Timings currently have no browser dashboard: container logs emit `job_timing` with `job_kind`, `ready_wait_seconds`, `processing_seconds` and `outcome`. Classification, record preparation and snapshot publication have distinct job kinds, so queue waiting is no longer mistaken for text-classification time.

No Redis, new package, GPU runtime change or additional host is required. Merely adding classifier threads while keeping synchronous full exports was rejected because those threads would still compete for the same publication lock.

### Live rollout verification — 2026-11-01

The initial rollout exposed a slow invalidation query: a generic JSON-path expression did not match the existing PostgreSQL URL index. The corrected query first resolves publication origin IDs using the exact indexed URL expression, then finds linked concursos. `EXPLAIN ANALYZE` on the live corpus used `source_observation_url` and completed in 6.082 ms. The affected statements were cancelled and their source transactions rolled back before the three writing worker services were updated; durable jobs retained their retry and lease-recovery behavior.

Observed production samples after correction were 1.768–8.404 seconds for document classification, 0.105–4.709 seconds for individual catalog preparation, and 0.044–0.050 seconds for snapshot publication. These are samples, not throughput guarantees or a full-backlog ETA. The local personalized catalog responded in 0.164 seconds, and both extraction workers logged new CUDA layout batches. Other projects retained their running states and process IDs; BH Maps and the intentionally stopped CPU extraction workers stayed stopped. CPU power limits and GPU settings were not modified.

All schema additions are compatible with the previous release. The private pre-deployment environment backup retains the old image pins. If rolling back to a release that does not emit invalidations, then enabling this pipeline again later requires clearing `catalog_state.calendar_day` to an empty string once so the dispatcher refreshes all current public records and cached removals. No table or original document needs to be deleted.

## Shared linked-document downloads

`linked_resources` identifies a request by source and normalized HTTPS URL. Normalization removes fragments and the default port, normalizes host case and path escapes, and preserves path case, query order and repeated query parameters. Different sources do not inherit each other's permissions. `linked_resource_origins` retains the publication, parent document, original observation and notice identity separately, including different notices published on the same page.

One `document_links` job fetches and parses the resource. Its leased transaction stores the result and creates `document_link_attach` jobs for the recorded publication origins. An origin arriving after that transaction receives an attachment job from the stored resource. Attachments revalidate their own source, observed link and publisher chain before entering the extraction registry. A newer collection clock bypasses the shared result cache, and results also expire after 24 hours. Fetch and origin registration use the same resource-before-job lock order. Failed or expired owners cannot publish fetched results.

Concurso navigation remains available, including direct year archives. Unrelated award, procurement, conference and cooperation links are excluded. Navigation/footer text no longer becomes document body text, and their links require an explicit concurso caption. Explicit old concurso ancestor paths exclude child pages even when those children are named only `editais` or `provas-e-gabaritos`. Subscribed history and current Diário Oficial acts retain their existing exceptions. Publisher permission graphs are reused through a bounded cache keyed by immutable evidence, so different authority evidence cannot reuse a previous approval.

The operational migration is `python -m app.migrate_document_links` (preview) or `python -m app.migrate_document_links --apply`. Stop the download worker before applying it. It atomically registers each eligible legacy origin and cancels that old job with an explanatory `last_error`; excluded jobs are also cancelled with a recorded reason. It does not delete jobs, source observations or archives, and repeated runs do not duplicate resources. Source-authority verification still happens before a shared download or attachment is processed. These tables and timings currently have no dedicated browser screen.

A URL-only queue key without a separate origin table was rejected because it would discard the other publications that linked to the same document. Raising download concurrency alone would retain both the duplicate work and the irrelevant navigation.

For rollback, stop the new download consumer, restore the previous runtime image pins, and return only legacy `documentlink:` jobs cancelled by this migration to `queued` with attempts reset and leases cleared. Their retained payloads contain the original observation and parent. Leave the new tables and archived content in place; older releases ignore them. Shared attachment jobs remain durable for a later redeployment of the new consumer.

### URL migration verification — 2026-11-01

The live migration retained 8,973 legacy jobs as cancelled audit records: 4,620 failed the current relevance/date/source rules, and 4,353 were consolidated into 253 shared URL resources with 457 separate publication relationships. There were no remaining queued or running legacy `documentlink:` jobs at verification. Later scans continue adding newly discovered URLs, so 253 describes the migrated workload rather than a fixed total for the catalog.

Release `9fec785` runs on the collection and download services. A live shared fetch completed in 1.029 seconds and its attachment in 4.936 seconds; source-link scan samples were approximately 1.2–1.7 seconds. The isolated CNU page read completed in 0.407 seconds. These are measured samples, not completion guarantees. The rolling source/notice checks reject strategic-planning and institutional-report descendants even when the original observation title is “Concursos”.

Verification passed 55 pipeline/resource/migration tests across SQLite and isolated PostgreSQL, including ten rounds of four simultaneous URL registrations and a real shared-content organizer handoff. All 238 other collector tests passed. One existing download-limit test was excluded only after reproducing its missing fake-response `status` attribute on the previous release. The local catalog returned HTTP 200. The 50 other pre-existing containers retained their states and PIDs; the temporary isolated test database was stopped after testing. No shared GPU runtime, clock or power setting changed.
