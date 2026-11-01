# Processing throughput

The pipeline keeps native text, layout, OCR and vision checkpoints in PostgreSQL.
Only independently validated text can reach classification. These changes schedule
the same work more efficiently; they do not relax IT, authority or lifecycle rules.

## Layout and numeric evidence

Adjacent unresolved pages use one Docling conversion, up to
`DENTRO_EXTRACTION_PAGE_BATCH` (maximum 16). Admission and CPU/GPU model transfers
happen once for that conversion. Accepted pages and gaps end a contiguous batch.

Docling Markdown excludes page furniture. Export revision 2 appends the actual
extracted header/footer text, retaining structured blocks and all numeric checks.
Legacy layout results rejected for missing numbers can be upgraded once. Their
previous payload and validation remain under `previous_layout`. No accepted page
is reprocessed and no global validation-policy reset is required.

The initial audit sampled 200 rejected layout pages. 191 had legacy block counts
instead of full block evidence. In five of the remaining nine, the omitted numbers
were present in structured blocks. Other missing numbers remain genuine unresolved
evidence until extraction proves otherwise.

## CPU OCR

`DENTRO_SEPARATE_OCR=1` routes failed layout pages to durable `document_ocr` jobs.
The `ocr-worker` has two consumer threads, a two-CPU limit, 2 GiB RAM and one
Tesseract thread per operation. It has no GPU devices. `waiting_ocr` extraction rows
are not repeatedly dispatched to GPU workers. OCR can hand failures to vision or
return a recovered document to the classification handoff.
CPU rendering and recognition occur outside the document lock. The worker reacquires
the lock, checks that OCR is still needed and fences its write before updating the
shared checkpoint and cache, allowing two pages of one PDF to run concurrently.

This control and the queue diagnostics are backend operations, with no new browser
controls. Canonical processing remains `processing` while OCR is outstanding.

## Bounded inference reuse

`DENTRO_VISION_BATCH_PAGES=2` groups newly scheduled vision pages in pairs.
The internal `/api/chat-batch` endpoint accepts at most two requests for the same
model. It keeps the model loaded only while holding the existing exclusive GPU
lease, stops starting requests after its 90-second budget and explicitly unloads
models before releasing admission. An upstream call timeout is not a hard cancellation
of the model; unloading still completes before another cooperating consumer enters.
SIGTERM stops new work and drains active handlers before process exit; the gateway
has a 180-second container grace period and a separate `DENTRO_INFERENCE_IMAGE` pin.

Each page retains independent validation. Successful checkpoints survive another
page's malformed response or service outage. Retries omit completed pages. Existing
single-page jobs and `/api/chat` clients remain compatible. These are internal APIs,
not new public endpoints.

Vision requests provide a required `text`/`uncertain` JSON schema through Ollama's
documented [structured-output format](https://docs.ollama.com/capabilities/structured-outputs).
The schema constrains response shape; it does not establish transcription accuracy.

## Catalog-first scheduling

`DENTRO_PRIORITIZE_CATALOG=1` puts ordinary opening notices, authorizations,
amendments and later acts into `catalog_extraction`. Explicit historical research
uses the ordinary extraction lane. Every fourth claim yields to the existing
oldest-job policy, preserving progress for archive work and scan jobs.

These classes prioritize evidence for determining eligibility; they do not assert
that a document describes a currently open concurso.

## Verification and rollout

`tools/benchmark_extraction.py` measures operator-selected PDFs without reading or
writing the production database. GPU benchmarks use the shared admission directory.
Use unchanged clocks, thermal limits, models and document-engine dependencies.

The cold-cache OCR benchmark processed four identical-content pages in 14.26 seconds
with one worker and 6.63 seconds with two, with identical text and 95.4 confidence.
This small-fixture result is not a whole-catalog speedup or a new completion ETA.

On the four-page GPU fixture, warmed individual calls took 322.01 seconds including
314.04 seconds of admission waiting. A four-page call took 93.10 seconds including
86.20 seconds of admission waiting. Actual conversion time fell from 7.97 to 6.90
seconds. Both runs accepted the same two of four pages under unchanged quality checks.
The wall-time improvement reflects contention as well as batching, not just GPU speed.

The two-request AI benchmark used a 512-token prediction cap. Model time fell from
32.47 to 20.57 seconds; model-loading time fell from 17.46 to 8.86 seconds. Both runs
returned two correctly shaped responses. A separate real schema-constrained fixture
response also passed independent OCR corroboration. These samples do not establish
accuracy across the corpus.

Deploy the runtime, both GPU extraction workers, scheduler, vision worker, inference
gateway and OCR worker together. Preserve original archives and prior page evidence.
Before rollout, snapshot affected queue rows, extraction statuses, container states
and image settings. Do not restart Cisca, BH Maps, Docker or the NVIDIA runtime.

For rollback, stop producers of split OCR work, restore image/configuration settings,
and return outstanding `waiting_ocr` documents to ordinary extraction. Restore queued
catalog jobs to kind `extraction` if reverting to workers that do not recognize the
new lane. Retain all accepted pages and immutable originals.

`tools/rebalance_extraction.py` previews legacy layout recovery and pairing of queued,
unattempted vision jobs. Applying it requires `--apply --receipt <private-path>`.
It locks only idle rows, preserves original job/status snapshots before committing,
and leaves attempted/running jobs and accepted page evidence unchanged. The current
runtime provides its PostgreSQL connection through `DATABASE_URL`.

Increasing worker counts alone was rejected: it would add GPU contention and
duplicate model transfers. Lowering numeric-validation thresholds was also rejected
because missing salary, date or vacancy numbers must remain observable failures.

## Independent CPU and GPU stages

With `DENTRO_STAGED_LAYOUT=1`, four `preparation-worker` replicas run one CPU job
each (one CPU and 2 GiB per replica). Separate processes let Python PDF parsing
use multiple cores without sharing the interpreter lock. Native extraction and preparation produce a PDF containing only the
next contiguous unresolved batch, at most four pages in the deployed configuration.
This worker never initializes Docling or waits for GPU admission.

`document_layout` jobs reference prepared PDFs in `/data/stage-spool`, identified
by immutable batch keys and SHA-256 checksums. The two GPU workers consume only this
lane and use the existing cooperative GPU locks. Waiting for admission occupies
only a dedicated GPU consumer, never a CPU preparation slot. They release GPU admission before saving output or scheduling CPU validation.
Docling itself still performs CPU parsing and OCR inside conversion; this does not
claim that its internals are GPU-only.

`stage-validation-worker` runs two CPU jobs (two-CPU, 2 GiB limit), checks original
page boundaries and unchanged numeric rules, commits page evidence, and atomically
queues `document_resume` for the preparation workers. These continuations are
claimed before new catalog/bulk work so old input jobs cannot strand completed GPU
results behind a full queue. Citations are remapped from
subset page numbers to original PDF page numbers. Accepted checkpoints survive a
restart; retries after successful cleanup use those checkpoints. Only successful
validation removes the temporary PDF and raw result. Failed batches retain both
for engineering recovery; original downloaded PDFs are unchanged.

`DENTRO_LAYOUT_QUEUE_LIMIT=32` bounds downstream work units: each queued/running/dead
GPU job reserves two units, including its future validation job; each validation
job uses one. PostgreSQL serializes producer admission with a transaction advisory
lock. `DENTRO_STAGE_RESERVE_BYTES` defaults to 5 GiB of free disk. Full queues defer
preparation without spending attempts. Dead jobs retain their reservation until
recovered or explicitly retired. These controls are internal, with no browser UI.
The flags apply to all workers that advance document state; use the `staged` Compose
profile for the new CPU services, alongside the existing `gpu` profile and override.

Deploy updated scheduler, OCR and vision workers as well as preparation, validation
and both layout consumers. Existing extraction jobs keep their identities and move
to CPU consumers without resetting attempts or accepted evidence. `waiting_layout`
prevents the scheduler from repeatedly dispatching a PDF whose GPU batch is pending.

For rollback, first stop preparation and drain layout/validation queues with the
new workers. Then stop the new CPU services, restore previous images and GPU worker
commands, and set the staged flag to zero. If draining is impossible, retain spool
files and queue receipts, retire only idle staged jobs, and explicitly return their
`waiting_layout` documents to extraction; never delete accepted page evidence.

The strongest alternative is a worker owning the whole PDF. It avoids handoffs but
holds a CPU processing slot during GPU waits. The staged design adds durable handoffs
to let CPU preparation and GPU execution overlap; actual speedup must be measured
with comparable documents rather than inferred from utilization percentages.
