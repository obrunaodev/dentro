# Vision extraction recovery

Only the vision worker needs the updated runtime image. GPU admission, model settings,
CPU/GPU extraction workers and other projects remain unchanged.
`DENTRO_VISION_IMAGE` pins its image independently of `DENTRO_IMAGE`.

## Failure policy

- Connection refusal, disconnects, timeouts and HTTP 408/429/500/502/503/504 defer
  the page for 120 seconds without spending its document retry allowance.
- Invalid JSON, missing response fields, truncated completions and oversized
  responses consume the existing five-attempt limit with the queue's backoff.
- A well-formed transcription still needs independent OCR and numeric validation.
  A failed quality check remains rejected; retrying cannot make unsupported text official.
- Exhausted malformed responses retain the PDF and a rejected vision version with
  reason `vision_response_retries_exhausted`. They require an explicit recovery action.

The queue stores availability errors in `worker_jobs.last_error`, including connection
exception types and operating-system error numbers when available. Response errors
describe the failed JSON boundary without logging document text or image data.
These diagnostics and recovery controls are backend operations, not browser controls.

## Existing failures

Explicitly requeue dead `document_vision` jobs whose page evidence has reason
`vision_retries_exhausted`, and completed jobs whose vision evidence has reason
`JSONDecodeError` or detail `Invalid vision transcription`. Restrict recovery to the
current validation policy and inactive jobs. Save the affected job rows before changing
queue state. Do not change accepted page versions or independently rejected transcriptions.

On recovery, the worker replaces the legacy rejected result only after obtaining a new
result, preserving the previous evidence under `transport_failures` or `response_failures`.
A failed network request leaves the existing evidence intact while the job waits.
Once a quarantined document recovers, its extraction row becomes eligible again for
the existing validated-document classification handoff.

Restart only `vision-worker` with `--no-deps`; the shared model and inference gateway
must keep running. Rollback restores that worker's previous image. Queue recovery is
additive: original PDFs, accepted text and prior failure evidence remain stored.

## Decision

Increasing the retry limit for every error was rejected: an outage would still exhaust
it, while persistent malformed responses would waste more inference time. Availability
deferrals and bounded response retries represent different failure conditions.
