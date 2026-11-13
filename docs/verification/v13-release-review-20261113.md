# V13 release review — 13 November 2026

Reviewed release: `c7f5144b90653ba0cca55f463dbef2a69dc82cb5`. Started at 14:18:11 BRT, with a 30-minute limit ending at 14:48:11 BRT. Method: separate source/evidence inspection and fresh sandbox reproduction, rather than relying on phase completion labels. No separate subagent, deployment, bare-metal connection, live application/database access, PostgreSQL startup, GPU work or package installation was used.

**Decision: NOT APPROVED FOR V14.** One confirmed release-blocking reader bypass remains. This review is complete; code repair is intentionally not included.

## P1 — R13-01: legacy stored/cache readers ignore current decisions

`backend/app/document_pipeline.py:411` (`stored_document`) reads `document_page_versions.validation.accepted` directly at line 424, without `required_policy()` or authoritative page resolution. It can also report an obsolete whole-document `validated` state. `backend/app/pdf_refresh.py:83` reads a disk cache first, and lines 84–93 reconstruct that cache through the same unguarded reader when absent. Neither path verifies current selection/policy before returning its text.

This is reachable application code, not just a test helper. `document_facts.seed_document_facts()` calls `stored_document()` and queues classification based on the returned accepted flags. `extraction_jobs.reassess_archive()` refreshes authorized documents and records a new classification run; `index_archive()` also uses refreshed text. Repository observation refreshes call the same PDF bridge. Official URL authorization does not establish that the page's current text was accepted.

The sandbox used the existing real repository/admission/extraction fixture, rejected page 1, left a stale accepted cache containing `UNVERIFIED CACHE TEXT`, and removed the requirement row. The normal trusted reader correctly failed closed. `stored_document()` and `refresh_pdf_text()` nevertheless returned that text. Restoring the active policy did not close the bypass: the trusted owned reader excluded page 1, while `stored_document()` still returned it.

Actual reproduction output:

```json
{"trusted_reader_blocks": true, "stored_document_exposes_rejected_text": true, "refresh_exposes_rejected_text": true, "active_policy_trusted_reader_excludes_page_1": true, "active_policy_stored_document_exposes_rejected_text": true}
```

The committed `v13-legacy-cache-repro-20261113.py` is a **review reproduction**, not a passing security regression: its assertions deliberately confirm the vulnerable behavior. Run it in the existing CPU image with the worktree mounted read-only, `PYTHONPATH=/work/backend:/work/backend/tests:/work` and `DENTRO_DOWNLOAD_RESERVE_BYTES=0`, from `/work`. The reserve override applies only to this generated sandbox fixture. The initial invocation without that test-only override failed at fixture setup with `OSError: Archive disk reserve reached`; it did not test the bypass. The corrected invocation exited 0 and produced the output above. No inference or external fetch was performed; the existing fixture mocks the download boundary.

Reproduced on SQLite using the shared Python readers. This review did not reproduce it on PostgreSQL or prove an end-to-end browser disclosure. The confirmed direct reader/cache violation and reachable classification bridge are enough to block release; the repair must add PostgreSQL integration coverage.

## Acceptance matrix

| Phase | Evidence inspected / result |
| --- | --- |
| V01 | Frozen contract/specification distinguishes raw candidates, immutable decisions and current policy; the finding violates that contract. |
| V02 | Storage and PostgreSQL closure receipts; source recomputes candidate/policy/decision identities and enforces compound page bindings. No new storage defect confirmed. |
| V03 | Numeric-comparison closure receipt records SQLite and PostgreSQL runs; no numeric threshold changed by later V12 work. No new numeric finding in this review. |
| V04 | Worker/transaction/permission closure receipts and current role provisioning inspected. Restricted validator writes remain separate from application writes in the tested path. Live credentials are not certified by this review. |
| V05 | Shared cache/planner adoption is present, but `stored_document()` is an uncovered reader. Reopen consumer acceptance for R13-01. |
| V06 | Current unit/fact paths have decision-bound readers; legacy fact seeding still accepts the bypassed stored result. Reopen bridge acceptance for R13-01. |
| V07 | New workspace readers correctly exclude rejected pages in the fresh reproduction; legacy PDF refresh remains outside that protection. Reopen legacy bridge acceptance. |
| V08 | Invalidation/publication fences and receipts inspected. They do not authorize skipping reader checks; no browser exploit is claimed from the sandbox. |
| V09 | Bounded archival migration and explicit never-enrolled compatibility are documented. Compatibility must remain restricted to genuine legacy mode, not PDFs already enrolled or actively rejected. |
| V10 / R01–R05 | Official source/69-page backend evidence and ownership repairs inspected. R05 recorded 339 distinct checks with its PostgreSQL skip closed separately. Its older base differs from the current release; it is historical scoped evidence, not a newly executed full-suite result. The legacy bridge was not closed by that proof. |
| V11 | All recorded V11 source/test hashes match the reviewed tree exactly. Evidence includes 74 backend tests, 87 frontend tests, typecheck/build and actual isolated Chrome behavior; the chat model boundary was stubbed. No new browser run was performed. |
| V12 | Current receipt is complete; all recorded runtime source hashes match. Actual schema 36→56 twice, interrupted/resumed backfill, original-PDF CPU fallback, scoped rollback, reference/cache preservation and before/after checksums passed. Earlier schema-44 and timed-out receipts are historical, not substitutes for this result. R13-01 does not invalidate those database measurements. |

These are reviewed evidence boundaries, not a claim that every historical test was rerun on this tree. No new PostgreSQL or full-suite pass is asserted. The clean pinned tree and exact V11/V12 hash matches were checked directly before adding review artifacts.

## Small repair card — R13-01

Owner: reader/invalidation engineer. Limit: **45 minutes**, in an isolated worktree. Do not change numeric acceptance rules, source readers, ownership algorithms, GPU services or unrelated drafts.

1. Route `stored_document()` through the existing required-policy and selected-page resolver. Use current selected payloads and recompute exposed progress/status; an old document-level status cannot grant acceptance. Preserve explicitly identified never-enrolled legacy compatibility.
2. Make repository-backed PDF refresh apply the same checks whether the disk cache exists or is rebuilt. An existing gzip/JSON cache cannot bypass a changed decision or missing requirement. No extraction, OCR or Qwen work belongs in this read.
3. Audit the existing repo-less refresh calls and classification/indexing call sites. Pass the authoritative repository where required, or retain explicitly untrusted candidate behavior; do not silently present enrolled data as legacy. Keep enqueue/commit fencing consistent with the existing reader snapshot.
4. Add regressions for active rejection, lost requirement/enrollment, policy rotation with no current selection, pre-existing disk cache, and current accepted text differing from stale cache. Assert that untrusted page 1 cannot seed facts or indexing, while permitted neighbouring pages remain usable. Assert genuine never-enrolled compatibility and no repeated extraction. Run SQLite and isolated PostgreSQL cases.
5. Recheck the affected original-PDF/backend and API reader paths on the repaired pinned release. Repeat V13 review before V14. Do not repeat the large backup/index investigation unless its underlying database evidence changed.

Acceptance: all production document/cache reads of enrolled PDFs use current authoritative decisions; missing requirements fail closed; stale acceptance flags authorize nothing; current accepted text still works; failure history remains retained. If closing repo-less callers requires a wider ownership redesign, stop with the smallest failing case instead of introducing exceptions.

Strongest alternative considered: deploy after the successful V12 rehearsal and rely on API publication fences. Rejected because reachable reader/classification paths already return text contradicted by current validation, and fences are not a replacement for the consumer contract.

## Other rollout conditions and limits

V14 still must verify live database health and recovery, restricted application/validator credentials, selected source scope and old static/CDN snapshot invalidation. These are rollout preconditions, not newly demonstrated code defects. Nationwide coverage remains uncertified, and an initial validated source cohort must not be described as national completion.

Only additive review documents/reproduction evidence were written. Existing code, other drafts and running services were not changed. Private execution logs are in `/Users/bruno/.local/state/dentro/v13-review-20261113`.
