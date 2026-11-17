# D4 admission boundary assessment · 2026-11-17

**Read-only engineering assessment, not an implemented D4 gate.** A Sol 6.1 Ultra
developer read the existing provider and lease paths; the independent Sol 6.1
Ultra reviewer challenged the proposal, and the parent checked the cited code.
No model, existing container or service was started or stopped for this review.

## Demonstrated boundary

`extraction.execution.acquire()` increments attempts before execution. The pixel
worker calls it before `PixelVisionProvider.transcribe()`. The latter can return
`unavailable` because its trusted caller did not admit the runtime, or because a
transport failed. The current worker preserves the failed response and releases
the lease, but retains that consumed attempt. Three such calls exhaust the key.
Its SQL `busy` result describes an existing job lease, not GPU capacity.

Those mechanics were appropriate for the earlier bounded provider experiment;
they do not yet satisfy D4's requirement to wait for a busy GPU without treating
waiting as failed image interpretation. Successful rendering likewise provides
no proof that the model is admitted or that its answer is accurate.

## Smallest proposed integration

- Keep one existing global execution lease; add a pixel-only reservation and
  token-fenced dispatch step. CPU/native/OCR attempt accounting remains unchanged.
- Persist a bounded wait reason and due time when owned admission control proves
  that this exact request/profile/lease has not started. A restart must not hammer
  a busy endpoint or consume model attempts merely by waiting.
- Commit the model-attempt charge immediately before network dispatch. A crash
  after that commit remains attempted/unknown, even if actual generation cannot
  subsequently be proved. Never refund an ordinary HTTP 503 or disconnect.
- Preserve exact source/page/crop/profile bindings, source/policy checks and
  pixel-only inputs. Require current relevant deterministic recovery evidence
  before dispatch; no caller-provided acceptance or completeness flag suffices.
- Retain unreadable, refused, unavailable and unknown outcomes distinctly.
  Factual operator review must cite evidence and may later be superseded by an
  official correction. Waiting for capacity is not a factual rejection.

Strongest simpler alternative: check apparent GPU idleness before calling the
existing worker. Rejected because availability can change before dispatch and a
sample provides neither an atomic permit nor durable backoff. A standalone second
queue/broker is also unnecessary for the proposed lease mechanics.

## Acceptance still required

Use the existing pinned CPU image, a local HTTP boundary fixture, real rendering
and isolated PostgreSQL to verify: positively refused admission means zero chat
requests and zero model attempts; persisted backoff survives restart; aliases
coalesce; admitted work dispatches once; crashes before and after dispatch keep
correct accounting; stale source/policy/token cannot publish; and unrelated CPU
work can continue. Generic transport failure must not claim a no-start receipt.
These tests would verify mechanics, not Qwen extraction accuracy.

Actual qualification still requires a safe current Qwen endpoint, pinned runtime/
model/projector identity, measured crop/output memory and time bounds, and an
atomic admission arrangement that accounts for every GPU consumer. The earlier
read-only host check found BH Maps using both GPUs, stopped Qwen services, and a
hot CPU (last measured 88°C). These are historical observations from this run,
not a fresh capacity guarantee. The user requires other running services to stay
unchanged, so no inference trial was run for this assessment. D3.4 integration
and D4 implementation/qualification remain separately tracked in the ledger.
