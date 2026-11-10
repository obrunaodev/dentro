# V00 — Page validation baseline and contract map

Date: 2026-11-10. Scope: read-only contract investigation; this document is the only change. No runtime, production data, GPU service or other draft was changed.

## Baseline and draft inventory

- Isolated baseline: commit `6d1f6f925a8cf066c09fbbfadef7b6b83da2c82f` on a clean `codex/a03-integrated-20261110` worktree. This receipt is on the separate `codex/page-validation-v00` worktree.
- Main worktree: `codex/concurso-ingestion-v2`, commit `7a7fffc071a1ab1af895fdb7e70f5b23244a5dd2`; it contains pre-existing modifications to `backend/app/{dispatcher,ingestion_facts,ingestion_hierarchy_invalidation,ingestion_schema,main}.py` and untracked files listed below. They were not copied, cleaned or edited.
- Untracked backend drafts: `backend/app/ingestion_{linked_act_policy,native_cache,native_cache_inputs,projection_event_phase,projection_frameworks,projection_reduction_schema,projection_values}.py`; `backend/tests/test_ingestion_{native_cache,projection_event_phase,projection_outbox,projection_values}.py`.
- Untracked specifications: `docs/specs/concurso-ingestion-v2-completion-plan.md`, `docs/specs/page-validation-architecture.md`. This mapping applies to the isolated baseline, not those uncommitted backend drafts.

## Existing contract

`backend/app/platform_schema.py` defines `document_page_versions` with primary key `(digest, page, stage, policy_version)` and JSON text `payload` and `validation`. `digest` identifies document bytes; the key does **not** contain the candidate text hash, extractor configuration or a decision identifier. `backend/app/document_quality.py` currently sets `POLICY_VERSION = 1` and stages `native`, `layout`, `ocr`, `vision`. `page_quality` checks readable text, certain native extraction problems, OCR confidence, independent vision flag and numeric token preservation. Numeric comparison uses a set, so it does not distinguish duplicate occurrences. It returns a decision dictionary; the schema stores that dictionary beside mutable candidate content.

There is no equivalent immutable page-decision receipt in the inspected schema and write paths. `ingestion_executions` records association generation, input and lease, and `ingestion_unit_page_refs` stores a text hash for owned act ranges; neither is an immutable policy decision identifying its exact candidate and dependencies. The existing row is insufficient: `document_pipeline._record_pages(replace=True)`, `_record_vision_recovery`, and `ingestion_gazette_repair` can update payload or validation under the same primary key.

## Producers and consumers

The identity below is the existing database key, not the proposed new candidate identity. Page-quality decisions normally come from `page_quality` during native, layout, OCR and vision processing; some readers trust the saved `validation.accepted`, while `validation_state` recomputes it.

| Producer / work | Identity and acceptance source | Consumers and invalidation / tests |
| --- | --- | --- |
| `document_stages.py`, `ingestion_pdf.py`, `document_pipeline.py`: extract native/layout/OCR/vision; pipeline `_record_pages` inserts or replaces. | Document digest, physical page, stage, policy; `page_quality` saved in row. Vision uses independent OCR verification from `document_stages.py`. | `document_pipeline._page_versions`, `next_page_stage`, `validation_state`; last recomputes `page_quality`. Lease checked on writes. Tests: `test_document_pipeline.py`, `test_vision_regions.py`, `test_layout_text.py`. |
| `ingestion_page_cache.py`: `obtain_native_batch`, `retain_native_batch`. | Same key; cache selects a saved candidate, preferring accepted, and persists new native results. | `ingestion_extraction.py` and gazette paths; reads saved Boolean. Tests: `test_ingestion_extraction.py`, `test_ingestion_gazette.py`. |
| `ingestion_page_plan.py`: `retain_page_batch`, `page_plan`. | Same key; stores batch validation, chooses stages by saved Boolean, and returns waiting or complete. | `ingestion_extraction.reconcile_pdf`; generation/route/lease checks around checkpoint. Tests: `test_ingestion_extraction.py`. |
| `ingestion_gazette_repair.py` and CPU helpers: page repair, cached-vision recheck and URL proof. | Same key; may update vision row. `ingestion_vision_reverify_cpu.py` attaches URL proof but returns a fresh ordinary `page_quality` result; `ingestion_url_proof_cpu.py` separately regenerates proof. | Gazette scheduling/indexing and follow-on unit/fact paths; edition generation, document/raw revision, lease and CPU-process controls are checked at particular work boundaries. Tests: `test_ingestion_gazette_repair.py`, `test_ingestion_gazette_reverify.py`, `test_positional_url_evidence.py`. |
| `ingestion_units.py`: isolated-act page references. | Reads stage and saved acceptance; pins text hash and boundaries in `ingestion_unit_page_refs`, scoped to association generation. | `isolated_act_pages`, facts and workspace text; changed text/boundaries fail checks, ownership grant checked separately. Tests: `test_ingestion_units.py`, `test_ingestion_table_continuation.py`. |
| `ingestion_facts.py` and `ingestion_continuation_context.py`: extract page facts and predecessor context. | Accepted saved rows, association generation, policy and continuation/fact context fingerprints; owned acts additionally use page references. | Fact projections and continuation; generation/context changes are checked on commit; does not yet pin immutable page-decision IDs. Tests: `test_ingestion_facts.py`, `test_ingestion_table_continuation.py`, `test_ingestion_role_tables.py`. |
| `ingestion_authorization_projection.py`: reads dependencies and fact records. | Reads the saved Boolean for each referenced page and separately applies source/route/ownership fences. | Authorization allocation; projection generation and grants independently govern eligibility. Tests: `test_catalog_projection.py`, `test_ingestion_projection.py`. |
| `ingestion_workspace_text.py`: `workspace_text` and `_pdf_pages`. | Whole-document text selects saved accepted rows; isolated-act text goes through pinned act references. | Workspace/chat retrieval, subject to current association and permissions. Test: `test_ingestion_workspace_text.py`. |
| Gazette indexing and linked-act workflows. | `ingestion_gazette_repair.py`, `ingestion_linked_act_{grant,layout,preview}.py` consume page rows and evidence for repair, indexing, ownership and layout. | Index completeness and source-to-act association are separate from text readability. Tests: `test_ingestion_gazette.py`, `test_ingestion_linked_act_preview.py`, `test_ingestion_gazette_replay.py`. |

The direct table-reference search also found `document_status.py`, `ingestion_semantic_layout.py`, `ingestion_workspace_status.py` and `processing_recovery.py`; these status, semantic-layout and recovery paths must be reviewed when consumers migrate. `workspace_triage.py` uses quality-related functionality without a direct page-table reference. Direct text search locates these references, but dynamic SQL, indirect callers and paths in the uncommitted main-worktree drafts are not proven exhaustive.

## Fencing, invalidation and page 65

`ingestion_work.begin_association` pins immutable resource input and route fence into an execution, checks job lease and tracks association generation. `execution_context` rechecks execution lease, route and resource permission. `complete_association` distinguishes current from superseded generations. `ingestion_hierarchy_invalidation.py` has bounded source/hierarchy invalidation and projection requests. These protections are useful but are not a demonstrated universal invalidation event for every change of page candidate, validation policy or decision; V01 must define that relationship rather than assume it.

`positional_url_evidence.quality_with_url_proof` provides a narrow proof for a URL continuation, binding the operation to PDF digest and page and requiring OCR-related evidence. The CPU reverify path retains the proof but prints the ordinary `page_quality` result, while `document_pipeline.validation_state` also independently reruns that ordinary rule. Thus proof presence is not equivalent to accepted storage or successful publication. The recorded isolated recheck in `ingestion-v2-a03-page65-pending-proof-20261110.md` returned `accepted: false`, `reason: numeric_evidence_missing`; the assembled replay in `ingestion-v2-a03-assembled-replay-20261110.md` recorded 68/69 accepted and a partial index. These are prior fixture results, not new production validation.

## Open questions for V01

1. Which exact content, extraction settings and dependencies define candidate identity and policy identity, including native and independent OCR inputs?
2. What database and worker boundary prevents imported or stale payloads from asserting acceptance, and which existing SQL roles actually exist in deployment? Deployment privileges were not inspected in V00.
3. How are a selected decision, legacy rows, superseded decisions and absent/revoked evidence represented and migrated without treating `accepted` as trusted proof?
4. Which specific dependent artifacts need bounded invalidation and re-evaluation on text, proof, policy, source or ownership change? Trace indirect and draft-only callers before claiming completeness.
5. What current production image, schema, queue and page state are deployed? This isolated code map does not establish them.

Strongest alternative considered: treat the current page row and its `accepted` Boolean as the final decision. Rejected because row contents can be replaced under the same key and readers independently recompute or trust the Boolean, producing divergent outcomes.

## Verification

- `git status --short` on the chosen source baseline returned no output; `git rev-parse HEAD` returned `6d1f6f925a8cf066c09fbbfadef7b6b83da2c82f`.
- Searched actual source and tests for page-table reads/writes, quality rules, proof, leases, generations and invalidation; reviewed the V00 task and the two prior replay reports.
- No tests, live replay, deployment or PostgreSQL privilege checks were run for this documentation-only task. Listed tests are located coverage, not claims that they passed in this run.
