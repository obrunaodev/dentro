# V12 PDF workflow: native, layout and OCR

Started 13 November 2026 at 11:10:07 BRT (14:10:07 UTC); deadline 11:55:07 BRT. Branch `codex/v12-pdf-fallbacks`, based on `a143b9a`. Other drafts and existing services were excluded from implementation.

## Scope and root cause

The previous V12 runner required its selected PDF's freshly extracted native text to be accepted. A valid archive identity does not establish native readability. The real retained page selected from the legacy schema-36 snapshot was correctly rejected for `substantial_image_content`; the old runner then failed before exercising extraction fallbacks.

The fix changes the verification runner, not the production validator or quality thresholds. Native failure remains evidence rather than being relabelled as acceptance. No institution, organizer, location or document fingerprint selects a production exception.

## Implemented behavior

`validation_rehearsal()` now delegates to a resumable PDF workflow:

1. Retain the legacy cached candidate and freshly extracted native candidate separately. Cached acceptance flags are stripped, and both pass through the existing restricted page-validation worker.
2. If native text is refused, try the existing CPU layout engine on that physical page. Submit its raw output through the same authoritative worker; extraction itself cannot grant acceptance.
3. If layout extraction fails or its output is refused, try existing CPU OCR. Its output also requires fresh validator verification. Successful layout validation stops the separate OCR extraction step; the independent OCR verification required by policy still applies.
4. After trusted acceptance, submit a deliberately invalid candidate and restore the accepted candidate through new fenced commits. Check monotonically advancing selection/publication revisions and the actual final selection.
5. If no CPU stage passes, fail the verification explicitly, preserving candidate/decision history and extraction failures. No model inference is invoked or falsely reported as scheduled.

`tools/v12_pdf_cpu.py` adapts the existing `layout_batch()` and `ocr_stage()` APIs to the existing bounded page-process protocol. Each extraction is one page, at most 120 seconds, with process-group cleanup. CUDA visibility is disabled, layout is forced to CPU, agent execution is disabled, and model downloads are offline. No package was added.

The mismatch fixture replaces the text with an insufficient transcription. Merely appending a few words to a long layout/OCR candidate could remain within OCR agreement thresholds; a deterministic negative test must not rely on that assumption. This changes only verification input, never the validator's acceptance rules.

## Rejected evidence, retries and previous-phase safeguards

`<verification-output>/pdf-workflow.json` stores the exact document/policy context, source fence, immutable candidate/request IDs, attempt results and failure history. It is an engineering receipt; there is no new browser interface or user approval flag.

- Pending dependencies retain their existing queued job and retry deadline. The runner stops rather than spinning or turning an unavailable dependency into a rejection.
- Worker exceptions release the owned queue lease through the existing retry mechanism; failure history remains in the receipt.
- A completed database commit can be recovered after a receipt interruption. Completed requests are resolved from the database, not trusted from cached outcome flags. Request-generation changes cannot reuse an older outbox event.
- Resuming after an accepted later stage does not rerun an earlier unavailable extractor. If every CPU candidate was refused, a previously unavailable extraction dependency can be retried in a later bounded invocation.
- Other retained validation jobs are not claimed by the canary. Current policy, route fences and the final selected decision are checked, including the earlier validation-policy-downgrade protections.
- Original legacy cache rows remain unchanged, and no V2 resource rows are fabricated.

The strongest alternative was selecting an easier native-readable PDF to satisfy the original assertion. It was rejected because it would leave the actual image-heavy failure and fallback path unverified.

## Original document and real layout evidence

The original public PDF was copied read-only from retained evidence and verified as SHA-256 `0000f8bc9c6d2c0bf7767c0ca4e77b7d9230dd2ddf7e9489f653f2d72410afd8`. Tests exercise its selected physical page 1; they do not certify every page of the file or all catalog documents.

The current runner passes that page through real native extraction, real CPU OCR, the supervised restricted validator, mismatch refusal and restoration on disposable local PostgreSQL schemas. The rejected native result remains in immutable history.

Actual Docling extraction also ran on **iaia**, in a separate container limited to two CPUs and 4 GiB RAM, with existing models mounted read-only, no network and no GPU device requests. Extraction and independent proposal evaluation took 34.826 seconds. The proposal was `unresolved / independent_ocr_not_verified`, which was preserved rather than accepted. Its actual captured layout output was replayed at the external producer boundary into the local restricted-worker workflow; that workflow continued to real OCR and succeeded. Separate tests cover an accepted layout output and a layout output with a wrong number, using a controlled external producer while keeping validator/OCR execution real.

The iaia container exited 0. Service comparison found only the existing daily backup service's automatic restart (67 to 68); this task issued no command to that service. BH Maps, Cisca and other existing services retained their observed states/PIDs. The repaired schema-36 V12 database was not started or modified.

## Verification and remaining release gates

The final regression command covers the new workflow, retained legacy selection, upgrade/rollback checks and the previous policy-loss/bypass regressions:

```text
python -m unittest test_v12_pdf_workflow test_v12_retained_pdf_selection test_page_validation_upgrade_rollback test_validation_requirement_loss -v
```

Final output:

```text
Ran 72 tests in 240.497s

OK
```

No tests were skipped; the original-PDF and recorded-layout inputs were supplied. This includes fifteen new workflow regressions. `git diff --check` passed with no output. Earlier 69- and 71-test runs passed as coverage was expanded; the 72-test run covers the final implementation.

An independent read-only query of the disposable test database recovered the original-PDF witness. It confirmed exact canonical equality between the recorded real Docling payload and its retained layout candidate, zero fabricated V2 resource versions, and this immutable event history:

| Selection generation | Evidence | Trusted outcome |
| --- | --- | --- |
| 1 | Legacy cached text | Unresolved: native evidence changed |
| 2 | Fresh native text | Rejected: substantial image content |
| 3 | Real Docling output | Unresolved: independent OCR not verified |
| 4 | CPU OCR | Accepted |
| 5 | Controlled invalid OCR candidate | Unresolved |
| 6 | Restored original OCR candidate | Accepted; same retained decision as generation 4 |

The current required-policy selection points to generation 6. Earlier refused candidates and decisions remain stored. The sanitized witness, code hashes and test-log fingerprint are in `v12-pdf-fallbacks-20261113.json`.

Private raw logs, the original PDF, actual layout capture and test artifacts are under `/Users/bruno/.local/state/dentro/v12-pdf-fallbacks-20261113`. The iaia CPU component evidence is under `/home/iaia/dentro-validation/v12-pdf-cpu-20261113T141007Z`.

This task does not complete all of V12, certify database integrity, upgrade the repaired production copy, deploy application changes or establish complete concurso coverage. The durable schema-36 copy still requires its preservation comparison, complete integrity/value checks, clean-shutdown physical checksums and eligible-marker approval before the full upgrade/rollback rehearsal. The isolated rehearsal must use this release's corrected tools; the earlier source directory and receipts are not silently overwritten.
