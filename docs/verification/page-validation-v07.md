# V07 — Gazette indexing and stored-text validation

Date: 2026-11-10. Base `09c94a0`; isolated branch `codex/page-validation-v07` in `/private/tmp/dentro-page-validation-v07`. Started 16:40:18 -03; completed 17:06:17 -03, before the 17:25:18 deadline. This phase changes backend readers and indexing, without deployment or new browser controls. No bare-metal or GPU service was accessed, and no package was added.

## Implemented

Gazette batches now retain their required policy and recheck the selected candidate, decision, text and extraction stage in the checkpoint transaction. Additive schema version 51 stores accepted references in `gazette_page_validation_refs`, keyed by edition index, generation and physical page. Completeness counts only references that still match accepted current selections under the required policy; an old accepted flag is insufficient. The integration schema remains separate from the standalone validation store.

The act parser carries selected candidate/decision/policy identities into its per-page evidence and derived record locators. Source ownership checks revalidate that evidence, and unit reconciliation enforces the recorded identities when present. Existing legacy locators retain their independently established boundary proof, but under an active policy their stage and text hash must also match a currently accepted decision. Readability does not establish an issuer, act boundary or concurso identity.

A pending page does not prevent later native batches from running. The indexing cursor still advances over available bounded batches, retaining unresolved gaps instead of accepting an unvalidated page. Completed indexes checked by `schedule_edition` become partial if their decision references have changed. The saved payload reason is `page_validation_changed`: the previous indexing evidence must be replayed before completeness can be restored. This reason is backend metadata, not a new browser control. Durable automatic dispatch on selection changes remains V08.

Recovery eligibility uses current selected decisions for migrated documents. It also requires evidence that differs from the indexed references: readable pages with unchanged ambiguous act boundaries cannot trigger repeated identical replay. The legacy repair and replay paths remain supported.

Whole-PDF stored-text reads, first-page previews and extraction progress use the same selected revision. Saved association completion cannot conceal missing/rejected current decisions. Isolated units retain their own line boundaries and permission checks. Extraction completion remains separate from act segmentation and catalog categorization.

Chat context retains page decision identities, association generation and unit identity. Its final check rejects replies if any of those change, even when the visible text is identical. Opening-PDF inspection previews also check current decisions and carry their validation dependencies into the stored context. Chat reads stored passages and cannot start unrestricted extraction; the HTTP-handler regression guards both native extraction and controlled-process execution while simulating a decision change during the answer.

## Original PDF and scope of proof

The private original PDF has SHA-256 `69b8aa8bf22702137bc85f9451b8b0422a1a757f06618d2726dcbbdb01a56936`; retained page-65 text has SHA-256 `d579106d4090aee3d8eb53a42a75d7d1f89a93d7882c36271119f2728843a86e`.

The new regression runs the registered validator against those original bytes and the retained transcription, then runs all nine bounded gazette batches through the registered indexing worker using separately provisioned application credentials. It verifies that page 65 is indexed under the actual validator decision and that exactly one page is accepted. The other 68 pages are deliberately unresolved peer fixtures; native extraction is guarded against being invoked again. The official listing/ownership attribution is synthetic. This proves the real decision reaches indexing without pretending the whole edition is verified or segmented.

A separate new regression follows a positively owned synthetic act through indexing, admission, isolated-unit reconciliation, the facts worker and stored text, preserving the same decision identity throughout. V06's original-PDF facts regression is also retained in the verification suite. Page 65's administrative notices do not acquire invented concurso facts. Full official-edition ownership and catalog assertions remain V10.

## Verification

The first compatibility run reported:

```text
python -m unittest test_ingestion_gazette test_ingestion_gazette_cpu test_ingestion_workspace_text test_ingestion_units -q
Ran 65 tests in 55.357s

OK
```

After the new readers and preview checks, the repair/replay suite reported:

```text
python -m unittest test_ingestion_validation_consumers test_ingestion_gazette_repair test_ingestion_gazette_replay test_ingestion_gazette_reverify test_ingestion_act_issuer test_ingestion_validated_pages -q
Ran 261 tests in 283.836s

OK
```

No tests were skipped in that run. These runs used the existing CPU test image and model volume, disabled GPU visibility, and a disposable PostgreSQL container without a published port. Suites ran sequentially to respect the database-wide admission locks. Each invocation had a maximum execution time below ten minutes.

An initial combined run reported two V06 test errors because stale act text is now rejected earlier by the ownership gate with `RouteChanged`, instead of reaching the later locator `ValueError`. The regression now checks the exact earlier ownership rejection; it still verifies that no stale page can be read. The combined suite has one expected SQLite skip for a row-lock-ordering case that requires PostgreSQL; its PostgreSQL counterpart is exercised.

The final combined reader/worker/chat run reported:

```text
python -m unittest test_ingestion_validation_consumers test_ingestion_gazette test_ingestion_gazette_cpu test_ingestion_workspace_text test_ingestion_native_chat_policy test_ingestion_units test_ingestion_validated_pages test_page_validation_readers test_page_validation_store -q
Ran 166 tests in 208.864s

OK (skipped=1)
```

The single skip is the SQLite instance of the PostgreSQL row-lock-ordering case; the PostgreSQL instance passed. Original-PDF and PostgreSQL fixtures were supplied in both combined runs. The final checkpoint-race regressions, added after that combined run, reported:

```text
python -m unittest test_ingestion_validation_consumers.GazetteDecisionSQLite.test_decision_change_after_cache_read_cannot_commit_act_or_page test_ingestion_validation_consumers.GazetteDecisionPostgres.test_decision_change_after_cache_read_cannot_commit_act_or_page -v
Ran 2 tests in 1.647s

OK
```

Both inject a real selected-decision change at the database connection boundary after cache read and verify that no page, act or validation reference commits. No tests were skipped. Python syntax parsing and `git diff --check` passed. The main worktree's 18-path dirty/untracked inventory remained unchanged. The disposable PostgreSQL container and verification network were removed after verification.

## Boundaries and alternative

V07 is consumer adoption. It does not implement the V08 outbox consumer, bulk invalidation/replay dispatch or V09 legacy candidate migration. A missing required decision remains pending rather than being promoted from cached proof metadata. Existing raw acceptance flags are compatibility data; current-policy completeness uses the decision/reference join. The saved state is retracted when checked; immediate asynchronous retraction across every retained index still belongs to V08.

V10–V14 still own the full original-edition, browser, production-copy, release and rollout gates. No production catalog completeness, nationwide coverage or browser-validation claim is made here.

Strongest alternative: let indexing, status and chat each apply their own quality checks to cached text. Rejected because those independent outcomes caused the page-65 inconsistency and would repeat extraction work on reads. Shared selected decisions preserve one quality result while ownership and boundaries remain separate requirements.

## Files

- `backend/app/ingestion_gazette_validation.py`
- `backend/app/ingestion_gazette.py`
- `backend/app/ingestion_gazette_repair.py`
- `backend/app/ingestion_acts.py`
- `backend/app/ingestion_page_cache.py`
- `backend/app/ingestion_record_context.py`
- `backend/app/ingestion_units.py`
- `backend/app/ingestion_workspace_text.py`
- `backend/app/ingestion_workspace_status.py`
- `backend/app/ingestion_lead_proof.py`
- `backend/app/page_validation_schema.py`
- `backend/tests/test_ingestion_validation_consumers.py`
- `backend/tests/test_ingestion_validated_pages.py`
- This receipt.
