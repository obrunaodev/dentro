# Progressive document processing

Collection and extraction run concurrently. Collection archives authorized bytes and enqueues full PDFs instead of running OCR in its request path. Existing structured HTML/JSON and isolated-act or selected-page readers retain their publication-boundary handling. Extraction of full PDFs is independent of chat and source enumeration. IT classification remains after document processing, not a pre-download role filter.

## Storage and provenance

`source-archive/.objects/<sha256>` holds immutable bytes. Source archive keys remain compatible aliases, hard-linked on the same filesystem. Identical new downloads from different URLs share one physical object; existing historical files are retained. `document_origins` preserves source file keys, download URLs and publication URLs. A URL is not a backup and a changed response produces a different hash.

`document_page_versions` stores native, layout, OCR and vision candidates and their individual checks, by content hash, physical page and policy version. Rejected candidates are retained too. `document_processing` holds the document's current validation state. PostgreSQL is the canonical page evidence store; the compressed text cache can be rebuilt from it. Legacy observation snapshots remain intact for provenance.

Rendered PNG/JPEG files live in temporary directories and are removed when their stage exits. Original PDFs are never deleted automatically. This change does not discard unresolved files or migrate old disk archives destructively.

## Extraction stages

1. Native extraction reads the PDF without OCR or document models. A second PDF parser checks numeric coverage and detects substantial image regions. Blank content streams are accounted for explicitly. Sparse text, damaged encoding and apparent tables/columns require escalation.
2. Layout extraction processes only unresolved physical pages and preserves table/block coordinates. Existing hash-bound layout output may be reused after checks against native evidence.
3. CPU OCR runs only on pages still unresolved, with confidence and numeric-preservation checks.
4. Vision transcription runs through the shared inference gateway in the separate, single-consumer `vision-worker`. It must be corroborated by independent OCR, including numeric tokens. A model's confidence or self-review cannot establish correctness.

Each ordinary extraction job advances at most `DENTRO_EXTRACTION_PAGE_BATCH` pages by one stage. Successful stages are not repeated after a restart. Vision waits do not occupy ordinary extraction workers. Gateway HTTP 503 admission failures defer vision work without consuming its retry allowance. Other I/O failures retain bounded queue retries.

Validation commits classification and semantic-index handoff jobs in the same PostgreSQL transaction as the extraction registry update. `publication-worker` consumes classification; `index-worker` consumes semantic indexing. Neither operation occupies a PDF extraction slot. Classification locates source observations through indexed document hashes and run IDs instead of searching every archived JSON body. Storing validated publication observations also commits link-discovery jobs atomically, so a crash cannot leave a stored publication without its follow-up work.

Source runs record `materialized_at` only after document registration, institution discovery and catalog publication finish. Retrying an interrupted classification resumes these effects from the stored observations without duplicating the source run. Classification identities also include the extraction-policy version so a later quality-policy upgrade is not suppressed by an older assessment marker.

`validated` means every physical page passed the versioned automatic checks; it is not a guarantee of perfect transcription. Catalog fields still require the existing document identity, jurisdiction, employment-regime and cited-role evidence checks. Missing fields can be genuinely unspecified and do not automatically demand more OCR.

## States and recovery

| State | Meaning and handling |
| --- | --- |
| `processing` | An unresolved page has another ordinary extraction stage available. Workers resume it. |
| `waiting_vision` | Ordinary stages are exhausted; a separate vision job is pending or retrying. Other extraction continues. |
| `validated` | All pages passed automatic checks. Reclassification and semantic indexing may proceed. |
| `quarantined` | All available stages were tried and some pages failed checks. The original and candidates remain stored; automatic extraction does not loop indefinitely. Engineering inspects the recorded checks. |

The browser shows quarantine, vision-wait and download-pause counts. Detailed retained-document checks are backend-only at authenticated `GET /api/admin/document-processing?state=quarantined` (also `processing`, `waiting_vision`, `validated`), limited to 20 documents and 100 page checks per document. No discard button is introduced. When an extraction defect is fixed, a deliberate quality-policy version change creates new job identities and keeps earlier candidate evidence and failed jobs intact. Unrelated source-discovery failures are not erased by this pipeline.

After repairing infrastructure, an engineer can explicitly retry exhausted vision transport jobs. Their current failure marker permits another request; the replacement result retains previous transport-failure checks in `payload.transport_failures`. A rejected model transcription is not retried this way, and recovery does not bypass page-quality verification.

Versioned extraction keys revalidate existing archives in bounded batches. Classification version 12 gates archived full PDFs on completed quality validation when `DENTRO_REQUIRE_VALIDATED_PDF=1`. Partial reassessments preserve established catalog cards under the existing publication policy. Scope-bound isolated acts and selected gazette pages retain their established readers; they are not expanded into unrelated full editions.

## Download backpressure

`DENTRO_MAX_PENDING_DOCUMENTS` defaults to 5,000 registry entries. `DENTRO_DOWNLOAD_RESERVE_BYTES` defaults to 2 GiB. Pending, partial and quarantined files count toward the backlog. Collection/history/follow-up workers defer under pressure, preserve checkpoints and return their claimed attempt to the retry budget. They resume when capacity becomes available. The archive writer also checks remaining disk capacity before committing a new object; bounded concurrent batches can briefly exceed the soft document-count threshold.

Links inside deferred PDFs are discovered after validation using the existing official publisher/organizer authority rules. The separate `download-worker` consumes durable `document_links` jobs, rechecking the stored parent, observed URL and active source subscription before fetching the child. New files reenter extraction; HTML children retain their scoped parser. This prevents deferral from silently losing organizer or amendment links or waiting behind source-enumeration work.

## Coverage read model

The dedicated `metrics-worker` builds `coverage_snapshots` periodically through the PostgreSQL queue. `DENTRO_STORED_COVERAGE=1` makes HTTP reads use the last completed snapshot rather than rescan all observation bodies. The UI displays its timestamp; before the first snapshot it says the summary is being prepared. Extraction counts are read separately. A failed metrics job leaves the previous snapshot intact.

The existing PostgreSQL queue and disk archive were retained instead of introducing Redis or deleting validated originals: neither alternative improves evidence recoverability. New services and gates are configured in Compose; no additional Python packages or models are required.
