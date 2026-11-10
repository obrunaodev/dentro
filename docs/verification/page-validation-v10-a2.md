# V10-A2 — Model and cached-transcription validation handoff

## Scope and isolation

Started 2026-11-10 at 19:46:29 -03, with a 20:31:29 -03 deadline.

**Status: V10-A2 implemented and locally verified.** Release verification completed at 20:18:48 -03, inside the 45-minute limit. It is not deployed.

Implementation is isolated in `/private/tmp/dentro-page-validation-v10-a2`, branch `codex/page-validation-v10-a2`, based on A1 commit `67c6d8f`. The main workspace's drafts are not included or edited. No deployment, SSH access, bare-metal GPU work, model download, package installation or service-state change is part of this task.

This is a backend change. It adds no browser screen for model history or validation decisions. Existing worker-job administration remains the way to request an explicit retry.

## Implemented behavior

1. Current-policy Diário model repair and owned whole-resource model repair hand literal model text to the existing restricted CPU validator. Model responses cannot write authoritative page decisions.
2. Retained transcriptions are reused before inference. A legacy `accepted` Boolean, `independent_verification` claim, verifier revision, repair history or embedded proof cannot select a page.
3. The immutable candidate contains the page number, text, model name, uncertainty and optional region count. The complete original legacy payload/check and each new model payload/check are retained separately in append-only history, preserving the previous cache observation timestamp.
4. Cache replacement, candidate retention, validation-request creation and producer acknowledgement share one transaction. A failed final acknowledgement rolls all of them back.
5. The association scheduler now visits `waiting_agent_verification` as well as `waiting_page_validation`. It queues one model page at a time and keeps the parent parked while that work is active. An existing current accepted decision resumes the normal CPU association workflow without a model call.
6. Retained CPU stages are submitted for real validation before fresh inference is eligible. A scheduler turn can submit only one such CPU page; it cannot expand an edition into thousands of validation jobs in one transaction.
7. Fresh inference requires retained native/layout/OCR stages and a completed current-policy CPU failure. Genuine unresolved evidence dependencies cannot be bypassed by Qwen.
8. The model producer reads no authoritative result from its own response. The existing validator independently reads the original digest-pinned PDF, collects OCR/positional evidence and commits its decision under the restricted database role.
9. A bounded dispatcher reflects the real validator outcome onto the producer job. Rejected text remains retained; a failed producer becomes `dead`, rather than silently disappearing or publishing its text.
10. Missing agent/URL/model configuration defers the existing job without consuming an attempt. Transport and malformed-response failures retain the existing finite queue budget.

## Retry and duplicate-work rules

- Stable per-association/edition generation and page keys prevent scheduler sweeps from reviving exhausted jobs.
- Cache-only work is distinguished from fresh inference. An automatic cache check never turns into GPU inference after a rejection.
- Explicit retry of the new model jobs preserves `explicit_vision_retry`; it performs fresh inference rather than silently reusing the rejected cache.
- Existing legacy cached-reverification jobs retain their existing cache-only retry semantics.
- With `DENTRO_VISION_VERIFY_REGIONS=1`, a failed fresh response can be retried using one, two and four image regions. This includes a cache job only after an operator explicitly requests fresh inference. These attempts retain the same producer budget; four regions is the end of automatic refinement.
- An identical selected model candidate is not resubmitted merely because the raw cache also contains legacy metadata. This closes a redundant cache-job cycle found by the crop-retry test.
- A late result delivery cannot overwrite a producer already queued or running for an explicit retry.
- Source authority/ownership, route epochs, resource generation, policy and queue lease are checked before the handoff; fresh inference checks the pinned input and raw page evidence again after its network call.
- Changed PDF bytes cannot produce a selection: the trusted validator requires the archived content to match its immutable digest. Missing/corrupted archive evidence remains a dependency wait.

`dead` here is an existing PostgreSQL worker-job state: the automatic allowance is over or validation rejected the result. It does not delete the PDF, raw model response, candidate or decision. Engineering can inspect the recorded reason; an explicit retry uses the existing job-retry operation.

## Database and worker integration

Schema version 55 adds:

- `page_validation_model_history`: original serialized model payloads and raw checks, keyed by their content and document/page identity. The application role may append/read but may not update/delete/truncate this history.
- `page_validation_model_deliveries`: one producer-to-validation-request pointer and delivery marker. It connects a real validator result to the producer's status, without granting decision-writing privileges to the application.

The existing vision worker now claims `ingestion_resource_vision` in addition to the existing vision kinds. Current-policy gazette jobs use the new handoff; explicit legacy mode keeps the compatibility implementation. The normal dispatcher drains model result deliveries before association recovery.

Producer and validator images must expose the same code/toolchain policy identity when this is deployed. This task does not activate new images or database permissions in production.

## Validation evidence

The new suite runs in the existing `dentro-ingestion-v2-cpu:test` image, with two CPU cores and 4 GiB RAM, against disposable PostgreSQL 16. It includes both SQLite compatibility and restricted-role PostgreSQL cases. The original PDF and saved response are mounted read-only.

Command: `python -m unittest test_page_validation_model -q`

```text
Ran 33 tests in 141.558s

OK
```

A final targeted check after preserving original history timestamps reruns the literal-handoff/history test on both databases plus the PostgreSQL append-only permission test:

```text
Ran 3 tests in 11.093s

OK
```

The final retry-guard check covers explicit cached-model crop refinement and automatic cache-only rejection on both databases:

```text
Ran 4 tests in 36.258s

OK
```

Broad compatibility command:

```text
python -m unittest test_page_validation_ingress test_page_validation_jobs test_page_validation_delivery test_page_validation_migration test_page_validation_readers test_ingestion_gazette_repair test_ingestion_gazette_reverify test_document_pipeline test_vision_regions test_vision_responses test_job_queue -q
```

Result:

```text
Ran 435 tests in 488.945s

OK (skipped=2)
```

The two skips are optional original-PDF compatibility checks whose fixture environment was not supplied to the broad command. The original PDF and saved response were supplied to the separate model-ingress suite above, including both SQLite and PostgreSQL runs. Python compilation and `git diff --check` pass with no output.

The retained original Diário PDF used for page 65 has SHA-256:

`69b8aa8bf22702137bc85f9451b8b0422a1a757f06618d2726dcbbdb01a56936`

The fixture passes the saved original model response through the production resource scheduler, producer handoff and restricted PostgreSQL validator. It inserts no request or decision manually. Acceptance requires `url_continuation_verified`, fresh `independent_ocr` and `url_continuation_proof` in the committed decision.

Other regression cases cover forged acceptance claims, real positive/negative cache validation, fresh model dispatch, finite crop/response retries, accepted-selection reuse, no duplicate requests, preserved rejected history, rollback of an interrupted checkpoint, expired lease, permission revocation during inference, policy change during inference, corrupted PDF bytes, malformed model responses and application-role history permissions.

The new tests use real archived PDFs, PostgreSQL and supervised CPU validation. Fresh-model tests replace only the model's network I/O; they render actual page images. No live GPU inference is used or needed to validate these retained samples.

The first broad test command included the nonexistent module `test_document_stages`; it reported an import error, not a product assertion failure. The corrected command uses the existing `test_document_pipeline`, `test_vision_regions` and `test_vision_responses` modules. Only the corrected completed run is the release gate.

## Architecture choice and remaining boundaries

The strongest alternative was to validate synchronously inside the model worker. The queued handoff was retained because it keeps authoritative writes in the restricted validator and uses the existing supervised CPU pool instead of duplicating OCR/proof work in the GPU producer.

Private uploads and the explicitly legacy document-processing protocol remain their compatibility lane; no official source permission is fabricated for them. Current-policy public whole resources and gazette model repairs use the new path described here.

The A2-specific release tests pass. This does not establish the separate official source/act/annex ownership recipe, the full 69-page vertical catalog replay, browser verification or production deployment. No claim of nationwide completeness is made.

## Files

- `backend/app/page_validation_model.py`: atomic model handoff, retained policy lookup, history and bounded result delivery.
- `backend/app/ingestion_model_pages.py`: current-policy gazette cache/inference adapter and shared CPU/dependency gates.
- `backend/app/ingestion_model_schedule.py`: bounded, decision-aware model scheduling.
- `backend/app/ingestion_resource_model.py`: owned-resource source/generation-fenced model producer.
- `backend/app/document_stages.py`: literal-only transcription using the existing model HTTP/rendering protocol.
- `backend/app/ingestion_gazette_repair.py`: current-policy routing and policy-pinned cached task identities.
- `backend/app/page_validation_ingress.py`: internal vision candidate retention and request-ID return.
- `backend/app/page_validation_schema.py`: schema 55 history/delivery tables.
- `backend/app/ingestion_work.py`, `backend/app/ingestion_repair_cursor.py`: waiting-model recovery.
- `backend/app/dispatcher.py`, `backend/app/worker.py`, `backend/app/job_queue.py`: result delivery, handler registration and explicit retries.
- `deploy/sql/page-validation-roles.sql`: append-only model-history permissions.
- `backend/tests/test_page_validation_model.py`: production-path and PostgreSQL regressions.
- This verification report.
