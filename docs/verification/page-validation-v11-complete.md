# V11 — API and browser validation

Status: implemented and verified locally in the isolated `codex/page-validation-v11` worktree, based on R05 (`4b3d748`). No production deployment or GPU work was performed. Other drafts in the main checkout were not edited.

Started 2026-11-11 22:15:05 UTC, with a 23:00:05 UTC deadline. The receipt records the actual verification time and code hashes.

## Changes

- Discovery documents expose current-policy accepted, rejected, unresolved and pending page counts, failed page numbers and a content revision. Shared physical pages are counted once across units.
- Extraction waiting, validation waiting, rejection, inconclusive validation, unresolved origin/boundaries and pending projection have separate explanations.
- Retry information comes from recorded current jobs. Superseded requests do not imply a retry. A conference timestamp is shown only for a completed current decision; missing timestamps are disclosed.
- Current request lookups use indexed validation target slots in batches of 128, rather than scanning the archive's request history on every refresh.
- Open discovery details, published details and official libraries refresh through their APIs every five seconds after the preceding request completes. Cleanup prevents overlapping refresh chains and applies no full-page reload.
- Published details now call the detail API instead of trusting the browser's stored catalog entry. Closing or opening another detail invalidates an outstanding opening request.
- Evidence changes clear an answer and reject a late answer from the old context. Discovery chat retains the unsent question. Library refreshes preserve a user's document selection while removing unavailable selections.

## Replay diagnostics and access boundary

The normal detail response remains blocked during replay. A new authenticated `GET /api/discoveries/{identity}/progress` response permits only source URLs and document-validation metadata, checked against the account's configured scope or its saved records. It always reports `content_available: false` and `profile_analysis_allowed: false`.

This closes an acceptance gap found during the browser test: previously, blocking the whole detail also hid which page had failed. The browser can now keep page 1's rejection visible, with source, reason, timestamp and actual retry state, while removing the preview, facts and chat. The status-only endpoint cannot authorize evidence use.

The “Tentar novamente” button refreshes the status/detail request; it does not silently reschedule extraction. A scheduled processing retry is announced only when an actual queue entry exists.

## Acceptance results

| Gate | Evidence |
| --- | --- |
| API/browser accepted counts agree | Live HTTP API and Chrome both showed 3 accepted / 3 total. |
| API/browser unresolved counts agree | Both showed 2 accepted, 1 unresolved, page 2; the UI explained inconclusive validation. |
| Rejected-to-accepted update without reload | Chrome changed from 2/3 accepted with page 1 rejected to 3/3 accepted; the typed catalog filter remained intact. |
| Failure remains visible during actual replay | A retained rejection event produced HTTP 409 on normal detail, HTTP 200 on status-only diagnostics and a visible page-1 rejection. Preview and chat were absent. |
| Stale answer withdrawn | A controlled chat reply disappeared after the evidence revision changed; the typed question remained. A replay subsequently removed the chat context. |
| Published detail withdrawn | An open published-concurso detail and its library disappeared after replay; the catalog displayed its revalidation notice. |
| Scope preserved | Account scope survived browser reload; before/after HTTP preferences matched byte-for-byte. A regression test denied diagnostics after changing the account to a nonmatching branch. |
| Stale reads and writes blocked | Existing replay tests passed for catalog, detail, documents, chat, saved/history, profile eligibility and administrative review; publication/read races were rerun. |
| No-store | Live successful detail/status responses and blocked 409 responses carried `Cache-Control: no-store`; existing success, contention, error and unsafe-origin tests passed. |
| Dynamic behavior | No institution, organizer, locality or concurso-specific production rule was added. |

## Verification

Backend command, executed in the existing CPU image with SQLite and disposable PostgreSQL schemas:

```text
python -m unittest test_document_validation_status test_ingestion_replay_guard test_ingestion_workspace_text test_api_cache_policy test_catalog_views_api test_ingestion_auxiliary_api -q
```

Final output and hashes are recorded in `page-validation-v11-receipt.json`. Frontend verification used the existing installed dependencies: Node's complete test suite, TypeScript `tsc -p frontend/tsconfig.json`, and the Vite production build. No package or lockfile changes were required.

Browser verification used an actual Chrome tab at `http://localhost:5181`, backed by the isolated API at `127.0.0.1:18736`. It was not inferred from API tests. Inputs were a generated three-page PDF, real repository/admission/extraction helpers, and controlled immutable decision transitions. The chat model boundary was stubbed so no GPU service was started. This validates browser/API behavior, not OCR accuracy or model quality; R05's original-edition extraction proof remains separate.

Local raw evidence: `/private/tmp/dentro-v11-proof/`, including HTTP headers/bodies, DOM snapshots, browser screenshots and test logs. Temporary browser/API processes were used only for verification. The original user tab and shared GPU workloads were not modified.

![Validated pages in the isolated browser fixture](v11/accepted.png)

![Failed page remains visible while evidence access is blocked](v11/replay-status.png)

## Limits and decisions

The strongest alternative was server-pushed updates. Bounded polling was chosen because it uses the existing HTTP and authentication boundaries without introducing a new event-delivery service in V11. Updates take up to five seconds plus request time; they are not instantaneous.

The local SQLite fixture briefly encountered startup write contention during concurrent initial browser requests; later requests recovered. This was not treated as an extraction or coverage failure. PostgreSQL verification used the existing isolated 512-MiB-shared-memory test container, with no production database changes.

This release is local and committed separately. Production-copy upgrade/rollback and deployment were outside V11. It does not claim nationwide coverage, that every failed PDF is repaired, or that the ingestion architecture is fully deployed.

## Final command output

```text
Ran 74 tests in 80.830s

OK
```

```text
# tests 87
# suites 0
# pass 87
# fail 0
# cancelled 0
# skipped 0
# todo 0
```

TypeScript completed with exit code 0 and no diagnostics. Vite completed with exit code 0; its exact output is retained in the receipt.

## Files changed

- Backend: `app/document_validation_status.py`, `app/ingestion_workspace_status.py`, `app/workspace_validation_progress.py`, `app/main.py` under `backend/`.
- Browser: `src/api.ts`, `src/discoveries.tsx`, `src/document-validation-progress.tsx`, `src/main.tsx`, `src/official-library.tsx` under `frontend/`.
- Tests: `backend/tests/test_document_validation_status.py`, `frontend/test/catalog.test.cjs`, `frontend/test/document-validation.test.cjs`.
- Evidence: this report, `page-validation-v11-receipt.json`, `v11/accepted.png`, `v11/replay-status.png` under `docs/verification/`.
