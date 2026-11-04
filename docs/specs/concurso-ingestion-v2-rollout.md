# Concurso ingestion v2 — implementation and rollout

Status: **proposed implementation plan**. This document authorizes no claim that a release is running. It accompanies the [design contract](concurso-ingestion-v2.md) and [acceptance tests](concurso-ingestion-v2-acceptance.md).

## 1. Working rules for the implementer

Implement in the existing monorepo, following `AGENTS.md`. Keep parsing, authority, identity, job coordination and presentation separate. Prefer existing public module boundaries; do not turn this into a whole-repository rewrite. New functions/contracts must be established from code, not inferred from this plan's conceptual names.

One logical change per Conventional Commit, with tests in the same commit as behavior changes. No new packages, GPU configuration changes, database exposure, or extra service architecture is required. Preserve shared GPU consumers and their intentional running/stopped state. Use actual runtime measurements rather than increasing CPU/GPU concurrency by assumption.

The specification is normative where explicit; SQL names can be adapted to existing storage if constraints remain enforceable. Document a deviation before implementation and retain its acceptance assertion. Do not silently relax a gate because the current code cannot pass it.

## 2. Existing code boundaries to change

Paths below are verified existing files relative to the repository root. They are a change map, not a requirement to edit every file.

| Responsibility | Existing boundaries | Required change |
| --- | --- | --- |
| Source registry and activation | `backend/app/source_registry.py`, `source_validation.py`, `source_agent.py`, `institution_inventory.py`, `research_workflow.py` | Independent authority/reader/coverage state; deterministic proven discovery; stable channel identity |
| Listing contract | `backend/collectors/protocols.py`, `source_config.py`, `sources.py`, `spreadsheet.py` | Typed contextual records, explicit exhaustion evidence, resumable unknowns and gazette indexing |
| Authority and traversal | `backend/collectors/authority.py`, `documents.py`, `association.py`; `backend/app/document_links.py`, `document_navigation.py` | Namespace/query grants, exact storage-file grants, positive per-concurso ownership |
| Identity and persistence handoff | `backend/app/repository.py`, `workspace_identity.py`, `contest_workspaces.py`, `platform_schema.py`, `postgres.py` | Mandatory admission boundary, stable editions/units, aliases and additive schema |
| Queue and shared bytes | `backend/app/linked_resources.py`, `job_queue.py`, `document_facts.py`, `worker.py`, `dispatcher.py` | Immutable pinned inputs, coalesced desired/applied generations, atomic acknowledgements, route fencing |
| Processing | `backend/app/workspace_processing.py`, `document_pipeline.py`, `workspace_triage.py` | Finite native/layout/OCR batches, durable slots and fair non-workspace lanes |
| Catalog and visibility | `backend/app/catalog_eligibility.py`, `catalog_projection.py`, `workspace_views.py`, `source_review.py`, `source_inventory.py`; `frontend/src/api.ts`, `collection-coverage.tsx`, `source-review.tsx` | Evidence-based inclusion, separate preliminary state, clear coverage/processing causes and API/UI compatibility |

Inspect callers before moving behavior. Existing public snapshots, catalog dirty generations, transport checks, extraction validation, authority receipts, account isolation and historical-request APIs are assets to preserve.

## 3. Bounded implementation releases

All releases begin in local tests or an isolated database/archive copy. A merge or image build does not imply production activation. R2–R4 may execute shadow fixtures; production cutover is R5.

### R1 — Contracts, schema and migration safety

Deliver:

- Additive schema for typed records, stable identity/unit associations, immutable resource/semantic inputs, execution turns and route ownership.
- Validated enums and transitions, uniqueness/check constraints, supporting indexes and schema versioning for SQLite test storage and PostgreSQL.
- Stable institution/channel aliases for existing configuration-derived IDs; recipe changes do not reset subscriptions or coverage.
- Migration preview, bounded backfill checkpoints and idempotence. Classify legacy roots as evidenced, ambiguous or navigation; do not manufacture missing ownership.
- A compatibility route fence checked by producers and result commits, including shared-resource ownership and catalog projection/publisher epochs, without activating v2 acquisition yet.
- Crash-safe reconciliation primitive with atomic result/ack and a distinct worker outcome that prevents a second generic acknowledgement.

Gate: QUEUE-04–07, QUEUE-12, MIG-01–03 and fixture contracts pass on PostgreSQL where marked. Backfill copy retains account ownership, aliases, immutable archives and catalog IDs. Capture SQL/index plans for pending subject lookup and migration cursor queries; no query may load every full observation body just to find one pending subject.

Do not deploy a partially fenced producer. The old pre-fence binary cannot be a safe ingestion rollback target after cutover.

### R2 — Official registry and precise enumeration

Deliver:

- Deterministic evidence-based authority and independent reader readiness; optional bounded model assessment only for ambiguity.
- Origin/path-segment/query grants and exact storage-document access.
- HTML/JSON/spreadsheet typed records retaining metadata and positive pagination proof.
- Bounded unresolved-record inspection and a separate resumable gazette-edition indexing path.
- Separate listing, edition-index and candidate-processing coverage; failed readers/partitions remain visible.

Gate: SRC-01–07 and ENUM-01–08 pass, plus existing transport/security tests. Replay archived pages in shadow storage, then test bounded live readers without publishing or feeding the production document queue. Any direct source-name dispatch fails review.

### R3 — Edition identity, ownership and lifecycle

Deliver:

- Stable edition and provisional identity rules, evidence-based merging, authorization-to-edition relationships and unit locators.
- Mandatory admission at persistence handoff; generic roots can only create discovery work.
- Positive document ownership and separately retained unknown relationships.
- Direct workspace lifecycle assessment, role/block-scoped terminal events, IT evidence completeness and employment/workplace decisions.
- Preliminary records and projection decisions independent of supplementary extraction.

Gate: ID-01–09 and CAT-01–04 pass in service/API fixtures; browser work may complete in R5. End-to-end fixture input is user scope only. Every expected record has a disposition; unknown is allowed only where the fixture declares insufficient evidence. Preserve existing saved/history access tests.

### R4 — Bounded shared processing

Deliver:

- One shared fetch state and one reconciliation job per valid association; provenance paths cannot create extra processing identities.
- Correct immutable version pinning, semantic normalization and content-reversion behavior.
- One scan per semantic/context/policy input, incremental child registration and no full-snapshot rescans.
- Page-bounded native extraction and durable execution turns shared by contest processing, edition indexing and unresolved inspection.
- Fair scheduling, bounded timeout/retry behavior and existing CPU resource limits. Shared extraction has one sponsoring subject.
- Repair sweeps for missing runnable jobs; suppression and exhausted retries cannot be revived indefinitely.

Gate: all QUEUE and PROC cases pass, including PostgreSQL interleavings and actual existing-tool CPU smoke tests. The 10,000-path/100-revision fixture must meet exact bounded-task assertions. Compare the same archived input before/after: fetch count, bytes, extractions, reconciliations, candidate recall and CPU time. No improvement is accepted if it loses an expected candidate or evidence association. Report measured time, without promising a universal speedup.

### R5 — Browser, controlled cutover and operational acceptance

Deliver:

- Account coverage/status UI, separate confirmed/preliminary counts, ordered document details and clear engineering/admin recovery causes.
- Refresh generations, retained preferences, stored-text chatbot behavior and current/retained visibility.
- Source-family canary receipts, migration/cutover journal, rollback rehearsal and final release checklist.
- Updated operational docs describing what is deployed and what remains incomplete.

Gate: every acceptance ID passes in its required environment; all UI-marked cases have browser evidence; the integrated chain passes; official canaries account for their independently enumerated expected set. MIG-04–06 and rollback rehearsal are mandatory. A blocked publisher cannot be declared covered or silently omitted from the denominator.

## 4. Production migration procedure

This is the procedure to implement and rehearse, not a list of commands already available. The implementation must supply concrete validated preview/apply/rollback commands before requesting any final deployment approval.

### 4.1 Capture and restore-test the baseline

Record actual deployed commits/images separately from local HEAD. Inventory Dentro producer/consumer services, intentional stopped services, database/schema version, source revisions, job counts by kind/state, active leases, catalog revision, users/preferences/saved IDs, private-upload ownership and archive digests. Do not print credentials or private document text.

Take a database backup and a compatible archive manifest/snapshot. Restore into an isolated environment and verify representative files and ownership. A backup on the same NVMe permits software rollback but does not protect against disk loss; no new physical backup hardware is assumed.

Save the receipt with capture time, checksums, counts, release IDs and restore result. Count both legacy timestamp jobs and newer content-key jobs; neither is intrinsically safe to replay.

### 4.2 Prepare additive data

Create new tables/columns/indexes without dropping old data. Preview mapping before writes. Backfill in bounded, resumable transactions using immutable evidence clocks, not simply the highest observation ID. Distinguish later processing of old evidence from new publisher evidence.

Preserve legacy `seeded`/approved provenance and catalog history; a seed or old `/` recipe is not automatically a verified v2 authority/reader contract. Revalidate only the capabilities needed for v2 activation. Missing proof becomes a visible unresolved source, not a destructive rejection of old evidence.

For mixed legacy workspaces, map individually proven publication units to canonical editions. Unproven generic inventories remain retained and quarantined from automatic deep processing. Do not bulk-merge by host/title/year, delete unrelated bytes, or migrate an old `listing_complete` boolean into an independently verified coverage claim.

Private study uploads are outside this migration. Catalog IDs and account references require explicit preserved aliases if a canonical identity changes.

### 4.3 Shadow comparison

Replay archived inputs in isolated storage first. Shadow mode may write only its own namespace/database and use an isolated queue; it cannot publish or enqueue ordinary production tasks. Bounded live reads must obey the same host limits and cannot reset production checkpoints.

Compare expected candidate sets, ownership, metadata, exclusions, source/edition coverage and current catalog decisions. Count discovery and necessary gazette-index work separately from avoidable unrelated attachments. Compare distinct resources and semantic changes, not only raw job totals.

### 4.4 Fence shared work, then switch source cohorts

1. Deploy the compatibility release everywhere that can produce or apply affected work, with new activation disabled. Prove its route checks reject stale epochs.
2. Pause only affected Dentro production queues and wait for executing work/CPU children to drain. If a child cannot finish, use its bounded termination mechanism and record the incomplete result. Do not stop Cisca/BH Maps or change host GPU/Docker settings.
3. Atomically change the **shared-resource protocol owner** to v2 with a new epoch. All old attachment/fetch producers must now use the compatibility bridge or remain paused. Legacy listing runs may retain evidence but cannot bypass typed admission into the new document queue.
4. Cancel/retire only manifest-listed superseded legacy tasks after their leases are fenced/drained. Preserve the original payload/state and migration reason in the journal. Do not blanket-delete the queue. Reconstruct one desired state per proved association and pending shared fetch request.
5. Change one validated source-family cohort from `shadow`/`paused` to `v2` in a transaction, recording source-route epoch, reader/authority revisions and expected coverage. An in-flight old run cannot commit after this boundary.
6. Verify that cohort's bounded canaries, current catalog, queue multiplicity, fairness and missing-request reconciliation before advancing another cohort.

Shared URL ownership cannot be split between legacy and v2 producers merely because their sources differ. Do not start a v2 fetch worker while an unfenced legacy worker can mutate that same resource.

A cohort can remain paused with its last valid catalog and an explicit collection-stale indicator. This is preferable to reactivating the known unbounded path to make a queue look active. Preserve source checks/retries whose ownership and bounds are already verified.

### 4.5 Observe measurable cutover gates

Before widening the cutover, require two complete scheduled source refresh cycles and one forced refresh for the cohort. During initial validation, trigger the scheduled cycles through the real scheduler using controlled due times in staging; production observations must identify their actual elapsed time. Do not label a short staging run as two days of production stability.

The receipt must show:

- No duplicate outstanding reconciliation job for any canonical association; no path/revision-driven queue growth on unchanged input.
- Every selected canary's expected record accounted for, with no unsupported claim of being open or IT-specific.
- Current eligibility facts reach the public projection without waiting for supplementary documents; report measured latency and publication revision.
- Ready small workspaces and gazette-index subjects receive their specified turns while large documents continue.
- Failures retain precise retry/dependency states; unchanged failed generations do not resurrect themselves.
- Counts distinguish incomplete source inventory, incomplete enumeration, incomplete edition indexing and candidate processing.
- User preferences, private uploads, retained records and unrelated service states match the baseline.

Do not issue a total nationwide ETA while the discovery denominator is unknown. Report rates and a completion estimate only for a frozen, enumerated batch, with retries and blocked subjects stated separately.

## 5. Rollback contract

Rollback means restoring a safe, usable state, not replaying the old unbounded backlog.

1. Revoke v2 cohort/shared route epochs and stop new scheduling. Fence or drain current workers and affected catalog projection/publisher jobs before replacing binaries or restoring a projection.
2. Keep database additions, raw evidence, completed page caches, aliases and migration receipts. Avoid destructive down-migrations.
3. Restore the affected cohort's last known compatible catalog content and API/UI version, retaining unaffected cohorts. Publish that restoration under a new monotonic publication epoch/revision; never rewind counters. Preserve later valid evidence for reapplication; never restore an entire old database over newer user settings/uploads as a routine rollback.
4. Use the compatibility release with ingestion paused for affected cohorts. A pre-fence legacy binary may serve only proven compatible read paths; it cannot resume ingestion against migrated shared resources.
5. If ingestion must resume, enable only validated bounded readers under an explicit new owner epoch. Restore tasks from the migration journal selectively after proving their input/ownership, not by resetting every cancelled job to queued.
6. Rehearse re-enabling v2 from the retained desired/applied state. Explicitly dirty/rebuild affected catalog projections from retained canonical facts even where desired equals applied; do not reset association generations or repeat extraction merely to restore publication. Verify the integrated gate and record which catalog revision and cohorts are active, paused or rolled back.

Rollback triggers include lost/merged canary identities, unauthorized attachments, private data exposure, concurrent producer ownership, stale writes, repeated job amplification, or failure to give other ready subjects their bounded turns. An individual publisher outage is a source failure, not automatically a reason to revert the whole application.

## 6. Verification and handoff receipt

For each release, record commit, image digest if built, schema version, commands, actual output/counts/skips, acceptance-ID mapping, fixture/receipt paths, strongest alternative considered and why rejected. Distinguish **implemented**, **tested**, **built**, **deployed** and **activated**. No one word such as “done” substitutes for these states.

Run the documented backend/collector suites and, when UI changes, frontend tests/build/typecheck. PostgreSQL concurrency gates must execute rather than skip. Known unrelated failures require a baseline reproduction and explicit explanation; a new failure is a release blocker. Use the existing prepared runtime for dependencies and do not modify packages merely to run documentation checks.

The implementation review must check these specific old behaviors are gone:

- Navigation accepted through a fallback document root after workspace admission failed.
- Broad host authority substituted for an institution namespace.
- Origin-path identity multiplied by historical raw revisions.
- An old attachment task reading mutable current bytes.
- A whole PDF/concurso holding a slot indefinitely, including waiting for layout.
- Preferred resume jobs bypassing fairness.
- Successful listing fetch equated with searched historical/national coverage.

## 7. Sol High implementation handoff

The following is the bounded implementation brief; no model-specific runtime behavior is required:

> Read `AGENTS.md` and the three `docs/specs/concurso-ingestion-v2*.md` documents. Implement R1 first, with its tests and migration preview, using the existing PostgreSQL queue and monorepo. Do not activate the redesign on the bare metal or modify shared GPU services during R1. Preserve current public catalog and all private account data. Map every applicable acceptance ID to executable tests; run real PostgreSQL concurrency tests. Commit each logical change with Conventional Commits. Report the exact gates passed, blockers, files and migration preview results. Continue subsequent releases only in dependency order, preserving their separate production activation gate. If code evidence contradicts a contract, explain the conflict and revise the specification explicitly rather than silently weakening it.

The strongest alternative is one large crawler rewrite followed by a full production recrawl. It is rejected because failure attribution, old/new producer ownership and rollback would be much harder to verify, while the current catalog and stored evidence already provide useful continuity.
